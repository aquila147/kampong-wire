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
from datetime import datetime, time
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
    """
    level:        int
    entered_at:   Optional[datetime]
    acknowledged: bool


@dataclass(frozen=True)
class SystemState:
    """Complete snapshot passed to evaluate()."""
    checkins:              List[datetime]   # UTC; each is one confirmed check-in
    ladder:                LadderState
    last_heartbeat:        Optional[datetime]   # UTC; None = never received
    paused:                bool
    family_default_time:   time             # SGT time-of-day
    today_checked_in:      bool             # True if Ah Ma has checked in today
```

## Components and Interfaces

The module exposes two public functions and a set of data types. All types are immutable dataclasses or enums. Callers own all state; these functions are pure.

```python
def learn_window(
    checkins: List[datetime],
    family_default_time: time,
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

## Component Design

### `learn_window(checkins, family_default_time) -> CheckInWindow`

**Inputs**
- `checkins`: list of UTC datetimes, one per historical check-in (any length)
- `family_default_time`: `datetime.time` in SGT

**Algorithm**

1. Count distinct calendar days (SGT) represented in `checkins`.
2. If the count is fewer than 3, centre the window on `family_default_time`.
3. If the count is 7 or more, extract the time-of-day (SGT) from each of the 7 most recent check-ins and compute the median. Use that median as the centre.
4. If the count is 3–6, use `family_default_time` as the centre (same as step 2).
5. Apply the ±90-minute half-width to the centre to get a raw start and end.
6. Clamp: if raw start is before 05:00 SGT, set start to 05:00 SGT. If raw end is after 12:00 SGT, set end to 12:00 SGT. If clamping makes start ≥ end, set both to their respective bound (a zero-width window at the boundary is an edge case the caller handles by treating it as "window already passed").
7. Convert the SGT start and end to UTC and return a `CheckInWindow`.

**SGT offset**: UTC+8 is added when converting SGT → UTC for storage and subtracted when converting UTC → SGT for display.

### `evaluate(state: SystemState, now: datetime) -> Action`

`now` must be UTC. The function evaluates rules in this exact priority order and returns the first matching action:

| Priority | Condition | Action |
|----------|-----------|--------|
| 1 | `state.paused` is True | `NOTHING` |
| 2 | Ladder is active AND (`state.today_checked_in` OR `state.ladder.acknowledged`) | `RESOLVE` |
| 3 | Ladder at level 1 AND no ack AND `now − ladder.entered_at ≥ 30 min` | `ESCALATE` (→ level 2) |
| 4 | Ladder at level 2 AND no ack AND `now − ladder.entered_at ≥ 30 min` | `ESCALATE` (→ level 3) |
| 5 | Ladder at level 3 AND no ack | `NOTHING` (exhausted) |
| 6 | Radio offline: `last_heartbeat` is None OR `now − last_heartbeat > 30 min` | `RADIO_OFFLINE` |
| 7 | Window has ended AND NOT `today_checked_in` AND radio online AND ladder not started | `START_LADDER` |
| 8 | (default) | `NOTHING` |

"Ladder is active" means `ladder.level > 0` and `not ladder.acknowledged`.

"Window has ended" means `now > window.end` where `window = learn_window(state.checkins, state.family_default_time)`.

"Radio online" means `last_heartbeat` is not None AND `now − last_heartbeat ≤ 30 min`.

## Correctness Properties

These five properties correspond directly to the safety rules in `safety.md`. Each has a Hypothesis property-based test in `tests/test_watcher_escalation.py`.

### Property 1: Never Forgotten

**Validates: Requirements 7.1**

**Informal statement**: No senior goes longer than the end of her check-in window plus 60 minutes without either a check-in or an alert reaching the care contact (Ladder_State level 3).

**Formal invariant**: For any valid `SystemState` where `paused=False`, the radio is online, and no check-in has occurred, if we simulate repeated calls to `evaluate()` advancing `now` in steps of at most 1 minute starting from `window.end`, then by `window.end + 60 minutes` the cumulative ladder level must be 3 (care contact alerted) or `today_checked_in` must be True.

**Test approach**: Generate random `SystemState` values with `paused=False`, a fresh ladder (level 0), a valid window in the past. Simulate time advancing. Assert that by T+60 minutes the ladder has reached level 3.

### Property 2: Offline Is Not Missing

**Validates: Requirements 2.2**

**Informal statement**: A missing heartbeat alone never causes `evaluate()` to return `START_LADDER` or `ESCALATE`.

**Formal invariant**: For any `SystemState` where `last_heartbeat` is None or stale (older than 30 minutes), `evaluate(state, now)` must not return `START_LADDER` or `ESCALATE`.

**Test approach**: Generate arbitrary states, force `last_heartbeat` to be None or `now − 31 minutes`. Assert the returned action is not `START_LADDER` and not `ESCALATE`.

### Property 3: Ladder Integrity

**Validates: Requirements 4.3, 5.1, 5.2, 5.3**

**Informal statement**: The ladder never skips a level, and it stops as soon as anyone acknowledges or Ah Ma checks in.

**Formal invariant (no skip)**: `evaluate()` never transitions the ladder from level 0 to level 2, from level 0 to level 3, or from level 1 to level 3.

**Formal invariant (stop on resolve)**: Once `today_checked_in=True` or `ladder.acknowledged=True`, `evaluate()` returns `RESOLVE` and not `ESCALATE` or `START_LADDER`.

**Test approach**: Generate states with `ladder.level=0` and `paused=False`; apply `evaluate()` once; assert the action is not `ESCALATE`. Separately, generate states with `acknowledged=True` or `today_checked_in=True` and an active ladder; assert `evaluate()` returns `RESOLVE`.

### Property 4: Window Bounds

**Validates: Requirements 1.4, 1.5**

**Informal statement**: The window returned by `learn_window` always has its start at or after 05:00 SGT and its end at or before 12:00 SGT.

**Formal invariant**: For all inputs `(checkins, family_default_time)`, the `CheckInWindow` returned satisfies `05:00 SGT ≤ window.start_sgt` and `window.end_sgt ≤ 12:00 SGT`.

**Test approach**: Generate arbitrary lists of check-in timestamps and arbitrary `family_default_time` values across the full 00:00–23:59 SGT range. Convert the returned UTC window back to SGT and assert the bounds.

### Property 5: Paused Means No Alerts

**Validates: Requirements 6.1**

**Informal statement**: When the pause flag is True, `evaluate()` never returns `START_LADDER` or `ESCALATE`.

**Formal invariant**: For any `SystemState` with `paused=True`, `evaluate(state, now)` ∉ {`START_LADDER`, `ESCALATE`}.

**Test approach**: Generate fully arbitrary `SystemState` values, set `paused=True`, call `evaluate()`, assert action is not `START_LADDER` and not `ESCALATE`.

## Edge Cases

| Case | Handling |
|------|----------|
| `checkins` is empty | Treated as 0 days; use `family_default_time` |
| `family_default_time` before 05:30 SGT | Window start clamps to 05:00 SGT; end is `family_default_time + 90 min` |
| `family_default_time` after 10:30 SGT | Window end clamps to 12:00 SGT; start is `family_default_time - 90 min` |
| `last_heartbeat` is None | Treated as offline (> 30 min) |
| Ladder level 3, no ack, window still open | `NOTHING` — ladder exhausted, caller handles follow-up |
| `now` before window start | `NOTHING` — window has not ended yet |
| Ladder active but `paused` becomes True | Rule 1 fires first; returns `NOTHING` |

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

1. Defines a Hypothesis `@given` strategy that generates the full input space (arbitrary timestamps, ladder states, pause flags, heartbeat ages).
2. Calls the production function.
3. Asserts the invariant directly — no mocking, no I/O.

In addition, a small set of example-based tests cover deterministic edge cases (empty check-in list, clamped window boundaries, radio coming back online) that do not benefit from property generation.

Test command: `pytest tests/test_watcher_escalation.py`
