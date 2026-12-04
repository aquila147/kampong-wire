# Design Document

## Overview

The watcher-escalation module lives in `core/watcher_escalation.py`. It provides two pure functions that implement all check-in and escalation logic described in `safety.md`. Every function is free of I/O, database calls, and network access; callers supply the full state as plain Python values and receive a single Action value back.

## Architecture

```
core/
  watcher_escalation.py   ← learn_window + evaluate + all data types
  __init__.py

tests/
  test_watcher_escalation.py  ← Hypothesis property tests for all 5 safety rules
```

No external dependencies beyond the Python standard library and Hypothesis for tests.

## Data Models

```python
from dataclasses import dataclass
from datetime import date, datetime, time
from enum import Enum, auto
from typing import List, Optional


class Action(Enum):
    NOTHING              = auto()
    RADIO_OFFLINE        = auto()   # sent to family only
    START_LADDER         = auto()   # alert family (level 1)
    ESCALATE             = auto()   # advance one level
    RESOLVE              = auto()   # stop all active alerts


@dataclass(frozen=True)
class CheckInWindow:
    """UTC datetimes for a specific calendar day.
    Corresponds to a clamped 05:00–12:00 SGT range."""
    start: datetime   # UTC
    end:   datetime   # UTC


@dataclass(frozen=True)
class LadderState:
    """
    level: 0 = not started, 1 = family, 2 = neighbour, 3 = care contact
    entered_at: UTC time the current level was entered (None when level == 0)
    acknowledged: True once any contact on the ladder has acknowledged
    resolved: True once RESOLVE has been returned for the current episode
    """
    level:        int
    entered_at:   Optional[datetime]
    acknowledged: bool
    resolved:     bool


@dataclass(frozen=True)
class SystemState:
    """Complete snapshot passed to evaluate()."""
    checkins:              List[datetime]   # UTC; each is one confirmed check-in
    ladder:                LadderState
    last_heartbeat:        Optional[datetime]   # UTC; None = never received
    paused:                bool
    family_default_time:   time             # SGT time-of-day
    today_checked_in:      bool             # True if Ah Ma has checked in today
    ladder_done_today:     bool             # True once RESOLVE has been returned this SGT day; caller resets at SGT midnight
    offline_notified:      bool             # True after RADIO_OFFLINE has been returned for the current offline episode; caller resets when a heartbeat arrives
```

## Components and Interfaces

The module exposes two public functions and a set of data types. All types are immutable dataclasses or enums. Callers own all state; these functions are pure.

```python
def learn_window(
    checkins: List[datetime],
    family_default_time: time,
    day: date,
) -> CheckInWindow: ...

def evaluate(
    state: SystemState,
    now: datetime,
) -> Action: ...
```

Callers (the Station scheduler job) are responsible for:
- Persisting `SystemState` between calls.
- Acting on the returned `Action` (sending Telegram messages, updating `LadderState`, etc.).
- Passing `now` as a UTC-aware `datetime`.
- Resetting `ladder_done_today` to False at the start of each new SGT day.
- Resetting `offline_notified` to False when a heartbeat is received.
- Calling `evaluate` on a **5-minute cadence**.

## Component Design

### `learn_window(checkins, family_default_time, day) -> CheckInWindow`

**Inputs**
- `checkins`: list of UTC datetimes, one per historical check-in (any length)
- `family_default_time`: `datetime.time` in SGT
- `day`: `datetime.date` representing the SGT calendar date for which the window is being computed

**Algorithm**

1. Convert each check-in UTC datetime to SGT (add 8 hours).
2. For each SGT calendar day, keep only the **first** (earliest) check-in of that day. This is the `First_Daily_Checkin` for that day.
3. Count the number of distinct SGT calendar days with a `First_Daily_Checkin` (call it N).
4. If N < 3, centre the window on `family_default_time`.
5. If N ≥ 3, sort the most recent days (up to 7) in descending order, extract the SGT time-of-day of each day's `First_Daily_Checkin`, compute the **median** of those times, and use that median as the centre.
6. Apply the ±90-minute half-width to the centre to get a raw start and end.
7. Clamp: if raw start is before 05:00 SGT, set start to 05:00 SGT. If raw end is after 12:00 SGT, set end to 12:00 SGT. If clamping makes start ≥ end, set both to their respective bound (a zero-width window at the boundary is an edge case the caller handles by treating it as "window already passed").
8. Combine the clamped SGT time-of-day bounds with `day` to form full SGT datetimes, then convert to UTC (subtract 8 hours) and return a `CheckInWindow`.

The `day` parameter is used as the reference SGT calendar date when grouping and when constructing the final window datetimes. `evaluate` derives `day` by converting `now` to SGT and taking `.date()`.

**SGT offset**: UTC+8 is added when converting UTC → SGT for grouping and display. UTC is obtained by subtracting 8 hours when converting SGT bounds → UTC for storage.

### `evaluate(state: SystemState, now: datetime) -> Action`

`now` must be UTC-aware. The Watcher calls `evaluate` every **5 minutes**. The function evaluates rules in this exact priority order and returns the first matching action:

| Priority | Condition | Action |
|----------|-----------|--------|
| 1 | `state.paused` is True | `NOTHING` |
| 2 | Ladder is active AND (`state.today_checked_in` OR `state.ladder.acknowledged`) | `RESOLVE` |
| 3 | Ladder at level 1 AND no ack AND `now − ladder.entered_at ≥ 30 min` | `ESCALATE` (→ level 2) |
| 4 | Ladder at level 2 AND no ack AND `now − ladder.entered_at ≥ 30 min` | `ESCALATE` (→ level 3) |
| 5 | Ladder at level 3 AND no ack | `NOTHING` (exhausted) |
| 6 | Radio offline AND NOT `state.offline_notified` AND ladder not active | `RADIO_OFFLINE` |
| 7 | Radio offline AND `now > window.end + 30 min` AND NOT `state.today_checked_in` AND NOT `state.ladder_done_today` AND NOT `state.paused` AND ladder not started | `START_LADDER` |
| 8 | `now > window.end` AND NOT `state.today_checked_in` AND radio online AND ladder not started AND NOT `state.ladder_done_today` | `START_LADDER` |
| 9 | (default) | `NOTHING` |

**Definitions used in the table:**

- **Ladder is active**: `ladder.level > 0 AND not ladder.resolved`.
- **Ladder not active**: `ladder.level == 0 OR ladder.resolved`.
- **Ladder not started**: `ladder.level == 0`.
- **Radio online**: `last_heartbeat` is not None AND `now − last_heartbeat ≤ 30 min`.
- **Radio offline**: `last_heartbeat` is None OR `now − last_heartbeat > 30 min`.
- **Window has ended**: `now > window.end` where `window = learn_window(state.checkins, state.family_default_time, day)` and `day` is derived from `now` in SGT.

**Notes on specific rows:**

- **Row 6** — The family receives at most one `RADIO_OFFLINE` notification per offline episode. When a heartbeat arrives, the caller sets `offline_notified = False`, re-enabling the notification for a future episode.
- **Row 7** — This rule ensures the Never Forgotten guarantee applies even when the radio is offline. A missing heartbeat alone, *before* `window.end + 30 minutes`, never starts the ladder; the 30-minute grace window is the threshold.
- **Row 7 vs Row 6** — When the radio is offline and the grace period has elapsed, Row 7 fires rather than Row 6, because starting the ladder takes higher precedence than re-notifying offline status.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

These five properties correspond directly to the safety rules in `safety.md`. Each has a Hypothesis property-based test in `tests/test_watcher_escalation.py`.

### Property 1: Never Forgotten

**Validates: Requirements 7.1, 7.2**

**Informal statement**: No senior goes longer than the end of her check-in window plus 70 minutes without either a check-in or an alert reaching the care contact (Ladder_State level 3). This guarantee applies whether or not the radio is online, provided the system is not paused and no check-in has occurred today.

**Formal invariant**: For any valid `SystemState` where `paused=False`, `today_checked_in=False`, and `ladder_done_today=False`, if we simulate repeated calls to `evaluate()` advancing `now` in steps of **5 minutes** starting from `window.end`, then by `window.end + 70 minutes` the cumulative ladder level must be 3 (care contact alerted) or `today_checked_in` must be True.

**Test approach**: Generate random `SystemState` values with `paused=False`, a fresh ladder (level 0), `ladder_done_today=False`, and a valid window in the past. Simulate time advancing in 5-minute steps. Assert that by T+70 minutes the ladder has reached level 3. Run with both radio-online and radio-offline states to cover both paths.

### Property 2: Offline Is Not Missing

**Validates: Requirements 2.2, 2.4**

**Informal statement**: A missing heartbeat alone, before `window.end + 30 minutes`, never causes `evaluate()` to return `START_LADDER` or `ESCALATE`.

**Formal invariant**: For any `SystemState` where `last_heartbeat` is None or stale (older than 30 minutes), and `now ≤ window.end + 30 min`, `evaluate(state, now)` must not return `START_LADDER` or `ESCALATE`.

**Test approach**: Generate arbitrary states, force `last_heartbeat` to be None or `now − 31 minutes`, and constrain `now` to be at or before `window.end + 30 minutes`. Assert the returned action is not `START_LADDER` and not `ESCALATE`.

### Property 3: Ladder Integrity

**Validates: Requirements 4.3, 4.5, 5.1, 5.2, 5.3**

**Informal statement**: The ladder never skips a level, never advances by more than one level per call, and stops as soon as anyone acknowledges or Ah Ma checks in.

**Formal invariants:**

1. **(No skip)** `evaluate()` never transitions the ladder from level 0 to level 2, from level 0 to level 3, or from level 1 to level 3.
2. **(Stop on resolve)** Once `today_checked_in=True` or `ladder.acknowledged=True`, `evaluate()` returns `RESOLVE` and not `ESCALATE` or `START_LADDER`.
3. **(At most one level)** For any state where `ladder.level = L`, a single call to `evaluate()` never returns `ESCALATE` to a level beyond `L + 1`.

**Test approach**:
- Generate states with `ladder.level=0` and `paused=False`; apply `evaluate()` once; assert the action is not `ESCALATE`.
- Generate states with `acknowledged=True` or `today_checked_in=True` and an active ladder; assert `evaluate()` returns `RESOLVE`.
- Generate states at each level L (0, 1, 2, 3); assert the action never advances the ladder by more than one level in a single call.

### Property 4: Window Bounds

**Validates: Requirements 1.4, 1.5**

**Informal statement**: The window returned by `learn_window` always has its start at or after 05:00 SGT and its end at or before 12:00 SGT.

**Formal invariant**: For all inputs `(checkins, family_default_time, day)`, the `CheckInWindow` returned satisfies `05:00 SGT ≤ window.start_sgt` and `window.end_sgt ≤ 12:00 SGT`.

**Test approach**: Generate arbitrary lists of check-in timestamps, arbitrary `family_default_time` values across the full 00:00–23:59 SGT range, and arbitrary `day` values. Convert the returned UTC window back to SGT and assert the bounds.

### Property 5: Paused Means No Alerts

**Validates: Requirements 6.1**

**Informal statement**: When the pause flag is True, `evaluate()` never returns `START_LADDER` or `ESCALATE`.

**Formal invariant**: For any `SystemState` with `paused=True`, `evaluate(state, now)` ∉ {`START_LADDER`, `ESCALATE`}.

**Test approach**: Generate fully arbitrary `SystemState` values, set `paused=True`, call `evaluate()`, assert action is not `START_LADDER` and not `ESCALATE`.

## Edge Cases

| Case | Handling |
|------|----------|
| `checkins` is empty | Treated as 0 days (N < 3); use `family_default_time` |
| `family_default_time` before 05:30 SGT | Window start clamps to 05:00 SGT; end is `family_default_time + 90 min` |
| `family_default_time` after 10:30 SGT | Window end clamps to 12:00 SGT; start is `family_default_time − 90 min` |
| `last_heartbeat` is None | Treated as offline (> 30 min) |
| Ladder level 3, no ack, window still open | `NOTHING` — ladder exhausted, caller handles follow-up |
| `now` before window start | `NOTHING` — window has not ended yet |
| Ladder active but `paused` becomes True | Rule 1 fires first; returns `NOTHING` |
| `offline_notified` is True, radio still offline | Row 6 is skipped; subsequent calls return `NOTHING` for the offline condition until a heartbeat resets `offline_notified = False` |
| Radio offline, `now > window.end + 30 min`, `ladder_done_today=False` | Row 7 fires; `START_LADDER` is returned to ensure Never Forgotten guarantee |
| `ladder_done_today` is True | Rows 7 and 8 are both skipped; no new ladder is started for the remainder of that SGT day |
| Multiple check-ins on the same SGT day in `checkins` | Only the earliest (first) check-in of each SGT day is used by `learn_window` |
| `checkins` has 3–6 distinct SGT days | N ≥ 3, so median of up to 7 most-recent first daily check-ins is used as centre |

## File Locations

| File | Purpose |
|------|---------|
| `core/watcher_escalation.py` | Production code: data types, `learn_window`, `evaluate` |
| `core/__init__.py` | Package init (empty or re-exports) |
| `tests/test_watcher_escalation.py` | Hypothesis property tests for all 5 safety properties |

## Error Handling

Because both functions are pure with no I/O, they signal problems by raising standard Python exceptions rather than returning sentinel values:

| Condition | Exception |
|-----------|-----------|
| `checkins` contains a naive (non-UTC-aware) `datetime` | `ValueError` with message describing the offending value |
| `now` is a naive `datetime` | `ValueError("now must be a UTC-aware datetime")` |
| `ladder.level` is outside 0–3 | `ValueError("ladder.level must be 0, 1, 2, or 3")` |
| `ladder.level > 0` but `ladder.entered_at` is None | `ValueError("entered_at required when ladder level > 0")` |

No exceptions are caught internally. Callers are responsible for providing valid inputs.

## Testing Strategy

All five correctness properties have Hypothesis property-based tests in `tests/test_watcher_escalation.py`. Each test:

1. Defines a Hypothesis `@given` strategy that generates the full input space (arbitrary timestamps, ladder states, pause flags, heartbeat ages, `offline_notified` flags, `ladder_done_today` flags).
2. Calls the production function.
3. Asserts the invariant directly — no mocking, no I/O.
4. Is tagged with a comment in the format: `Feature: watcher-escalation, Property {N}: {property_text}`.
5. Runs a minimum of 100 Hypothesis examples per test (via `@settings(max_examples=100)` or higher).

In addition, a small set of example-based tests cover deterministic edge cases (empty check-in list, clamped window boundaries, radio coming back online, `offline_notified` reset on heartbeat, `ladder_done_today` preventing re-start) that do not benefit from property generation.

Test command: `pytest tests/test_watcher_escalation.py`
