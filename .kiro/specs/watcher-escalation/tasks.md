# Implementation Plan

## Overview

Twelve tasks build the watcher-escalation module bottom-up: data types first, then `learn_window`, then `evaluate` in priority order, interleaved with Hypothesis property tests for each of the five safety rules. The final task does a full test run to confirm all properties hold.

## Tasks

- [ ] 1. Scaffold the core package and data types
  - Create `core/__init__.py` (empty).
  - Create `core/watcher_escalation.py` with the `Action` enum, `CheckInWindow`, `LadderState`, and `SystemState` dataclasses exactly as specified in the design.
  - `LadderState` must include the `resolved: bool` field (True once RESOLVE has been returned for the current episode; the ladder is considered **active** only when `level > 0 AND resolved is False`).
  - `SystemState` must include the `ladder_done_today: bool` field (True once RESOLVE has been returned for the current SGT day; caller resets at SGT midnight) and the `offline_notified: bool` field (True after RADIO_OFFLINE has been returned for the current offline episode; caller resets when a heartbeat arrives).
  - Add input-validation helpers that raise `ValueError` for naive datetimes and invalid ladder levels.
  - **Acceptance**: `python -c "from core.watcher_escalation import Action, CheckInWindow, LadderState, SystemState"` exits without error.
  - _Requirements: 1.5, 2.1_

- [ ] 2. Implement `learn_window`
  - Add `learn_window(checkins: List[datetime], family_default_time: time, day: date) -> CheckInWindow` to `core/watcher_escalation.py`.
  - Implement the algorithm exactly as follows:
    1. Convert each check-in UTC datetime to SGT (add 8 hours).
    2. Keep only the **first** (earliest) check-in per SGT calendar day — this is the `First_Daily_Checkin` for that day.
    3. Count the number of distinct SGT calendar days with a `First_Daily_Checkin` (call it N).
    4. If N < 3: centre the window on `family_default_time`.
    5. If N ≥ 3: sort the most recent days (up to 7) in descending order, extract the SGT time-of-day of each day's `First_Daily_Checkin`, compute the **median** of those times, and use that median as the centre.
    6. Apply ±90-minute half-width to the centre. Clamp: if raw start is before 05:00 SGT, set start to 05:00 SGT; if raw end is after 12:00 SGT, set end to 12:00 SGT.
    7. Combine the clamped SGT time-of-day bounds with the `day` parameter to form full SGT datetimes, then convert to UTC (subtract 8 hours) and return a `CheckInWindow`.
  - The `day` parameter is used as the reference SGT calendar date when constructing the final window datetimes.
  - _Requirements: 1.1, 1.2, 1.4, 1.5_

- [ ]* 3. Write property test: Window Bounds (Property 4)
  - In `tests/test_watcher_escalation.py`, add `test_window_bounds_always_in_range`.
  - Use `@given` with arbitrary lists of UTC-aware timestamps, arbitrary `time` values across 00:00–23:59, and arbitrary `date` values; pass the generated `date` as the `day` argument to `learn_window`.
  - Assert the returned window's start (converted to SGT) is ≥ 05:00 and end (converted to SGT) is ≤ 12:00.
  - **Property 4: Window Bounds**
  - **Validates: Requirements 1.4**
  - _Requirements: 1.4_

- [ ] 4. Implement `evaluate` — pause and resolve rules (priority 1 and 2)
  - Add `evaluate(state: SystemState, now: datetime) -> Action` skeleton to `core/watcher_escalation.py`.
  - Implement priority-1 rule: if `state.paused`, return `NOTHING`.
  - Implement priority-2 rule: if the ladder is active (`ladder.level > 0 AND not ladder.resolved`) AND (`state.today_checked_in` OR `state.ladder.acknowledged`), return `RESOLVE`.
  - Note on `ladder_done_today`: this flag is enforced in the START_LADDER rules (priorities 7 and 8) to prevent re-starting the ladder after a resolution on the same SGT day. Priorities 1 and 2 have no dependency on it, but its presence in `SystemState` and its interaction with the full priority table should be kept in mind when wiring the function together in later tasks.
  - _Requirements: 5.1, 5.2, 5.3, 6.1_

- [ ]* 5. Write property test: Paused Means No Alerts (Property 5)
  - Add `test_paused_never_starts_or_escalates` to `tests/test_watcher_escalation.py`.
  - Use `@given` with fully arbitrary `SystemState` values, force `paused=True`.
  - Assert the returned action is not `START_LADDER` and not `ESCALATE`.
  - **Property 5: Paused Means No Alerts**
  - **Validates: Requirements 6.1**
  - _Requirements: 6.1_

- [ ] 6. Implement `evaluate` — escalation rules (priorities 3–5)
  - Add priority-3 rule: ladder level 1, `not ladder.acknowledged`, elapsed ≥ 30 min since `ladder.entered_at` → `ESCALATE`.
  - Add priority-4 rule: ladder level 2, `not ladder.acknowledged`, elapsed ≥ 30 min since `ladder.entered_at` → `ESCALATE`.
  - Add priority-5 rule: ladder level 3, `not ladder.acknowledged` → `NOTHING` (exhausted).
  - _Requirements: 4.1, 4.2, 4.3, 4.4_

- [ ]* 7. Write property test: Ladder Integrity (Property 3)
  - Add `test_ladder_never_skips_level` to `tests/test_watcher_escalation.py`:
    - Use `@given` with states where `ladder.level=0` and `paused=False`; apply `evaluate` once; assert action ≠ `ESCALATE`.
  - Add `test_ladder_stops_on_resolve`:
    - Use `@given` with states where `ladder.acknowledged=True` or `today_checked_in=True` and an active ladder (`level > 0 AND resolved=False`); assert `evaluate()` returns `RESOLVE`.
  - Add `test_ladder_advances_at_most_one_level`:
    - Use `@given` with states at each level L (0, 1, 2, 3); apply `evaluate` once; assert the returned action never represents an advance of more than 1 level. Specifically, assert that with `ladder.level=1` the action is never one that would result in reaching level 3 (i.e., `ESCALATE` can only be returned to advance from level 1 to level 2, not to skip to level 3).
  - **Property 3: Ladder Integrity**
  - **Validates: Requirements 4.3, 4.5, 5.1, 5.2, 5.3**
  - _Requirements: 4.3, 5.1, 5.2, 5.3_

- [ ] 8. Implement `evaluate` — offline and start-ladder rules (priorities 6–9)
  - Add priority-6 rule: `last_heartbeat` is None or stale (> 30 min) AND `NOT state.offline_notified` AND ladder not active → `RADIO_OFFLINE`.
  - Add priority-7 rule: radio offline AND `now > window.end + 30 min` AND NOT `state.today_checked_in` AND NOT `state.ladder_done_today` AND NOT `state.paused` AND ladder not started (`ladder.level == 0`) → `START_LADDER`.
  - Add priority-8 rule: `now > window.end` AND NOT `state.today_checked_in` AND radio online AND ladder not started AND NOT `state.ladder_done_today` → `START_LADDER`.
  - Add priority-9 default: return `NOTHING`.
  - _Requirements: 2.1, 2.2, 3.1, 3.4_

- [ ]* 9. Write property test: Offline Is Not Missing (Property 2)
  - Add `test_offline_never_starts_ladder` to `tests/test_watcher_escalation.py`.
  - Use `@given` with arbitrary states; force `last_heartbeat` to None or `now - timedelta(minutes=31)`; constrain `now` to be at or before `window.end + 30 minutes`.
  - Assert the returned action is not `START_LADDER` and not `ESCALATE`.
  - **Property 2: Offline Is Not Missing**
  - **Validates: Requirements 2.2, 2.4**
  - _Requirements: 2.2_

- [ ]* 10. Write property test: Never Forgotten (Property 1)
  - Add `test_never_forgotten` to `tests/test_watcher_escalation.py`.
  - Use `@given` with states where `paused=False`, radio is online (fresh heartbeat), `today_checked_in=False`, `ladder_done_today=False`, ladder at level 0, and a window whose end is in the past.
  - Simulate time advancing in **5-minute steps** from `window.end`, applying `evaluate` and updating `LadderState` after each step.
  - Assert that by `window.end + timedelta(minutes=70)`, the ladder level has reached 3 or `today_checked_in` is True.
  - Run the same simulation a second time with `last_heartbeat=None` (radio offline) to verify the guarantee holds via the offline START_LADDER path (priority-7 rule).
  - **Property 1: Never Forgotten**
  - **Validates: Requirements 7.1, 7.2**
  - _Requirements: 7.1_

- [ ] 11. Add example-based edge-case tests
  - Add a test file section `# Example tests` in `tests/test_watcher_escalation.py`.
  - Test: empty check-in list → window uses `family_default_time`.
  - Test: `family_default_time` before 05:30 SGT → window start clamps to 05:00 SGT.
  - Test: `family_default_time` after 10:30 SGT → window end clamps to 12:00 SGT.
  - Test: radio comes back online with no missed check-in → `NOTHING`.
  - Test: ladder at level 3, no ack → `NOTHING`.
  - Test: `ladder_done_today=True`, window has ended, radio online, not checked in → `evaluate()` returns `NOTHING` (not `START_LADDER`).
  - Test: `offline_notified=True`, radio still offline, ladder not active → `evaluate()` returns `NOTHING` (not `RADIO_OFFLINE`).
  - Test: heartbeat received (simulated by `offline_notified=False` after reset), radio offline again → `evaluate()` can return `RADIO_OFFLINE` again, confirming the reset works.
  - Test: `learn_window` with 3 or more distinct SGT days uses the median of their first daily check-in times as the window centre (at least one concrete example with a known expected median).
  - Test: `learn_window` with multiple check-ins on the same SGT day uses only the earliest (first) one when computing the median.
  - _Requirements: 1.1, 1.2, 1.4, 2.3, 4.4_

- [ ] 12. Verify all tests pass
  - Run `pytest tests/test_watcher_escalation.py -v` and confirm all tests pass with no errors or warnings.
  - Confirm Hypothesis reports no counterexamples for all five property tests.

## Notes

- All timestamps passed to `learn_window` and `evaluate` must be UTC-aware `datetime` objects. The functions raise `ValueError` on naive datetimes.
- The SGT offset is +8 hours. Use `datetime.timezone(timedelta(hours=8))` — do not import `pytz` or `zoneinfo` unless it is already in the project's dependencies.
- The `day` parameter to `learn_window` is a `datetime.date` representing the SGT calendar date for which the window is computed. `evaluate` derives this by converting `now` to SGT and taking `.date()`.
- **Active ladder** means `ladder.level > 0 AND not ladder.resolved`. Both conditions must hold.
- `ladder_done_today` is set True once RESOLVE has been returned for the current SGT day; it prevents re-starting the ladder for the remainder of that day. Callers reset it at SGT midnight.
- `offline_notified` is set True after RADIO_OFFLINE has been returned for the current offline episode; callers reset it to False when a heartbeat arrives.
- Hypothesis settings: use the default profile for local runs. For CI, consider `@settings(max_examples=500)` on the Never Forgotten test to increase confidence.
- The five PBT tasks (3, 5, 7, 9, 10) map directly to the five correctness properties in `design.md` and the five safety rules in `.kiro/steering/safety.md`.
- Tasks marked with `*` are optional and can be skipped for a faster MVP.
- Each task references specific requirements for traceability.
- Checkpoints ensure incremental validation.
- Property tests validate universal correctness properties; unit tests validate specific examples and edge cases.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1"] },
    { "id": 1, "tasks": ["2", "4"] },
    { "id": 2, "tasks": ["3", "5", "6"] },
    { "id": 3, "tasks": ["7", "8"] },
    { "id": 4, "tasks": ["9", "10", "11"] },
    { "id": 5, "tasks": ["12"] }
  ]
}
```
