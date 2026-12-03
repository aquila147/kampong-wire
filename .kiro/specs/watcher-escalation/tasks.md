# Implementation Plan

## Overview

Twelve tasks build the watcher-escalation module bottom-up: data types first, then `learn_window`, then `evaluate` in priority order, interleaved with Hypothesis property tests for each of the five safety rules. The final task does a full test run to confirm all properties hold.

## Task Dependency Graph

```
1 (scaffold)
├── 2 (learn_window)
│   └── 3 (PBT: Window Bounds)
└── 4 (evaluate: pause + resolve)
    ├── 5 (PBT: Paused Means No Alerts)
    └── 6 (evaluate: escalation)
        ├── 7 (PBT: Ladder Integrity)
        └── 8 (evaluate: offline + start)
            ├── 9 (PBT: Offline Is Not Missing)
            ├── 10 (PBT: Never Forgotten)  ← depends on 2, 6, 8
            └── 11 (example-based tests)   ← depends on 2, 8
                └── 12 (full test run)
```

```json
{
  "waves": [
    { "id": 1, "tasks": ["1"] },
    { "id": 2, "tasks": ["2", "4"] },
    { "id": 3, "tasks": ["3", "5", "6"] },
    { "id": 4, "tasks": ["7", "8"] },
    { "id": 5, "tasks": ["9", "10", "11"] },
    { "id": 6, "tasks": ["12"] }
  ]
}
```

## Tasks

- [ ] 1. Scaffold the core package and data types
  - Create `core/__init__.py` (empty).
  - Create `core/watcher_escalation.py` with the `Action` enum, `CheckInWindow`, `LadderState`, and `SystemState` dataclasses exactly as specified in the design.
  - Add input-validation helpers that raise `ValueError` for naive datetimes and invalid ladder levels.
  - **Acceptance**: `python -c "from core.watcher_escalation import Action, CheckInWindow, LadderState, SystemState"` exits without error.
  - _Requirements: 1.5, 2.1_

- [ ] 2. Implement `learn_window`
  - Add `learn_window(checkins, family_default_time) -> CheckInWindow` to `core/watcher_escalation.py`.
  - Implement the three branching cases: <3 days → `family_default_time`; 3–6 days → `family_default_time`; 7+ days → median of last 7 times-of-day.
  - Apply ±90-minute half-width and clamp to 05:00–12:00 SGT.
  - Convert final SGT bounds to UTC before returning.
  - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5_

- [ ] 3. Write property test: Window Bounds (Property 4)
  - In `tests/test_watcher_escalation.py`, add `test_window_bounds_always_in_range`.
  - Use `@given` with arbitrary lists of UTC-aware timestamps and arbitrary `time` values across 00:00–23:59.
  - Assert the returned window's start (converted to SGT) is ≥ 05:00 and end (converted to SGT) is ≤ 12:00.
  - **PBT task** — run with `pytest tests/test_watcher_escalation.py::test_window_bounds_always_in_range`.
  - _Requirements: 1.4_

- [ ] 4. Implement `evaluate` — pause and resolve rules (priority 1 and 2)
  - Add `evaluate(state, now) -> Action` skeleton to `core/watcher_escalation.py`.
  - Implement priority-1 rule: if `state.paused`, return `NOTHING`.
  - Implement priority-2 rule: if ladder is active and (`today_checked_in` or `acknowledged`), return `RESOLVE`.
  - _Requirements: 5.1, 5.2, 5.3, 6.1_

- [ ] 5. Write property test: Paused Means No Alerts (Property 5)
  - Add `test_paused_never_starts_or_escalates` to `tests/test_watcher_escalation.py`.
  - Use `@given` with fully arbitrary `SystemState` values, force `paused=True`.
  - Assert the returned action is not `START_LADDER` and not `ESCALATE`.
  - **PBT task** — run with `pytest tests/test_watcher_escalation.py::test_paused_never_starts_or_escalates`.
  - _Requirements: 6.1_

- [ ] 6. Implement `evaluate` — escalation rules (priorities 3–5)
  - Add priority-3 rule: ladder level 1, no ack, elapsed ≥ 30 min → `ESCALATE`.
  - Add priority-4 rule: ladder level 2, no ack, elapsed ≥ 30 min → `ESCALATE`.
  - Add priority-5 rule: ladder level 3, no ack → `NOTHING` (exhausted).
  - _Requirements: 4.1, 4.2, 4.3, 4.4_

- [ ] 7. Write property test: Ladder Integrity (Property 3)
  - Add `test_ladder_never_skips_level` to `tests/test_watcher_escalation.py`.
  - Use `@given` with states where `ladder.level=0` and `paused=False`; apply `evaluate` once; assert action ≠ `ESCALATE`.
  - Add `test_ladder_stops_on_resolve` using states with `acknowledged=True` or `today_checked_in=True` and an active ladder; assert action is `RESOLVE`.
  - **PBT task** — run with `pytest tests/test_watcher_escalation.py::test_ladder_never_skips_level tests/test_watcher_escalation.py::test_ladder_stops_on_resolve`.
  - _Requirements: 4.3, 5.1, 5.2, 5.3_

- [ ] 8. Implement `evaluate` — offline and start-ladder rules (priorities 6–7)
  - Add priority-6 rule: `last_heartbeat` is None or stale → `RADIO_OFFLINE`.
  - Add priority-7 rule: window ended, radio online, not checked in, ladder not started → `START_LADDER`.
  - Add priority-8 default: return `NOTHING`.
  - _Requirements: 2.1, 2.2, 2.3, 3.1_

- [ ] 9. Write property test: Offline Is Not Missing (Property 2)
  - Add `test_offline_never_starts_ladder` to `tests/test_watcher_escalation.py`.
  - Use `@given` with arbitrary states; force `last_heartbeat` to None or `now - timedelta(minutes=31)`.
  - Assert the returned action is not `START_LADDER` and not `ESCALATE`.
  - **PBT task** — run with `pytest tests/test_watcher_escalation.py::test_offline_never_starts_ladder`.
  - _Requirements: 2.2_

- [ ] 10. Write property test: Never Forgotten (Property 1)
  - Add `test_never_forgotten` to `tests/test_watcher_escalation.py`.
  - Use `@given` with states where `paused=False`, radio is online, `today_checked_in=False`, ladder at level 0, and a window whose end is in the past.
  - Simulate time advancing in 1-minute steps from `window.end`, applying `evaluate` and updating `LadderState` after each step.
  - Assert that by `window.end + timedelta(minutes=60)`, the ladder level has reached 3 or `today_checked_in` is True.
  - **PBT task** — run with `pytest tests/test_watcher_escalation.py::test_never_forgotten`.
  - _Requirements: 7.1_

- [ ] 11. Add example-based edge-case tests
  - Add a test file section `# Example tests` in `tests/test_watcher_escalation.py`.
  - Test: empty check-in list → window uses `family_default_time`.
  - Test: `family_default_time` before 05:30 SGT → window start clamps to 05:00 SGT.
  - Test: `family_default_time` after 10:30 SGT → window end clamps to 12:00 SGT.
  - Test: radio comes back online with no missed check-in → `NOTHING`.
  - Test: ladder at level 3, no ack → `NOTHING`.
  - _Requirements: 1.1, 1.4, 2.3, 4.4_

- [ ] 12. Verify all tests pass
  - Run `pytest tests/test_watcher_escalation.py -v` and confirm all tests pass with no errors or warnings.
  - Confirm Hypothesis reports no counterexamples for all five property tests.

## Notes

- All timestamps passed to `learn_window` and `evaluate` must be UTC-aware `datetime` objects. The functions raise `ValueError` on naive datetimes.
- The SGT offset is +8 hours. Use `datetime.timezone(timedelta(hours=8))` — do not import `pytz` or `zoneinfo` unless it is already in the project's dependencies.
- Hypothesis settings: use the default profile for local runs. For CI, consider `@settings(max_examples=500)` on the Never Forgotten test to increase confidence.
- The five PBT tasks (3, 5, 7, 9, 10) map directly to the five correctness properties in `design.md` and the five safety rules in `.kiro/steering/safety.md`.
