# Requirements Document

## Introduction

The watcher-escalation module provides two pure Python functions — `learn_window` and `evaluate` — that implement the core safety logic for Kampong Wire. These functions have no I/O, no database access, and no network calls, making them fully testable in isolation with property-based tests.

`learn_window` determines the daily time window in which Ah Ma is expected to check in. `evaluate` examines the full system state at a point in time and returns exactly one action the caller should take: nothing, alert family the radio is offline, start the escalation ladder, escalate to the next ladder level, or resolve all active alerts.

## Glossary

- **Check_In_Window**: A pair of UTC datetimes representing the earliest and latest expected check-in time for a given day, always corresponding to 05:00–12:00 SGT bounds.
- **Ladder_State**: The current level of the escalation ladder (0 = not started, 1 = family alerted, 2 = neighbour alerted, 3 = care contact alerted), the UTC time at which the current level was entered, and a `resolved` boolean that is set True once RESOLVE has been returned. The ladder is considered **active** when `level > 0` AND `resolved` is False.
- **Heartbeat**: A signal the radio device sends every 5 minutes to indicate it is online.
- **Acknowledgement**: A confirmation from a family member, neighbour, or care contact that they will check on Ah Ma.
- **Pause_Flag**: A boolean set by the family indicating that check-in monitoring is suspended (e.g. during a holiday or hospital stay).
- **Evaluator**: The `evaluate` function defined in `core/watcher_escalation.py`.
- **Window_Learner**: The `learn_window` function defined in `core/watcher_escalation.py`.
- **SGT**: Singapore Time, UTC+8. All window bounds and display values use SGT; all stored timestamps use UTC.
- **Family_Default_Time**: The SGT time-of-day that the family configured as Ah Ma's expected check-in time before enough history exists.
- **Action**: One of the values `nothing`, `radio_offline_to_family`, `start_ladder`, `escalate`, or `resolve` returned by the Evaluator.
- **ladder_done_today**: A boolean in the system state, set to True once the Evaluator returns `resolve` for the current SGT day. It resets at the start of the next SGT day.
- **offline_notified**: A boolean in the system state, set to True after the Evaluator returns `radio_offline_to_family` for the current offline episode. It resets to False when a heartbeat is received.
- **First_Daily_Checkin**: The earliest check-in timestamp recorded for a given SGT calendar day. This is the unit of data used by the Window_Learner when computing a learned window centre.

## Requirements

### Requirement 1: Learn the check-in window from history

**User Story:** As a family member, I want the system to learn when Ah Ma usually checks in, so that alerts are timed around her actual habits rather than a fixed schedule.

#### Acceptance Criteria

1. WHEN `learn_window` is called with the first check-in of each SGT day for fewer than 3 distinct SGT days, THE Window_Learner SHALL return a window centred on `family_default_time` with a half-width of 90 minutes.
2. WHEN `learn_window` is called with the first check-in of each SGT day for 3 or more distinct SGT days, THE Window_Learner SHALL return a window centred on the median time-of-day of the First_Daily_Checkin records from the most recent days, using up to 7 days, with a half-width of 90 minutes.
3. THE Window_Learner SHALL accept check-in timestamps stored in UTC and interpret window bounds in SGT (UTC+8).
4. THE Window_Learner SHALL return a window whose start is no earlier than 05:00 SGT and whose end is no later than 12:00 SGT, regardless of the computed centre time.
5. THE Window_Learner SHALL accept a `day` parameter of type `datetime.date` representing the SGT calendar date for which the window is being computed, and SHALL use that date when converting UTC timestamps to SGT for grouping check-ins by day.

### Requirement 2: Detect a radio that is offline

**User Story:** As a family member, I want to know when the radio loses its connection, so that I can distinguish a missed check-in from a device problem.

#### Acceptance Criteria

1. WHEN the most recent heartbeat is more than 30 minutes before `now` AND `offline_notified` is False AND no active ladder is in progress, THE Evaluator SHALL return `radio_offline_to_family` and the caller SHALL set `offline_notified` to True.
2. WHEN the most recent heartbeat is more than 30 minutes before `now` AND `offline_notified` is True, THE Evaluator SHALL return `nothing` for the offline condition, so that the family is not notified more than once per offline episode.
3. WHEN a heartbeat is received, THE Evaluator SHALL treat `offline_notified` as reset to False for subsequent evaluations.
4. WHEN the radio has been offline for more than 30 minutes AND `now` is before the end of the check-in window plus 30 minutes, THE Evaluator SHALL NOT return `start_ladder` or `escalate` based on the missing heartbeat alone.
5. WHEN the radio comes back online and no check-in has been missed within her window, THE Evaluator SHALL return `nothing`.

### Requirement 3: Start the escalation ladder on a missed check-in

**User Story:** As a family member, I want to be alerted when Ah Ma has not checked in by the end of her window, so that someone can go and check on her.

#### Acceptance Criteria

1. WHEN `now` is after the end of the check-in window AND no check-in has occurred for that SGT day AND the radio is online AND the Pause_Flag is false AND the ladder has not yet started AND `ladder_done_today` is False, THE Evaluator SHALL return `start_ladder`.
2. WHEN `start_ladder` is returned, the implied alert text SHALL address the family at Ladder_State level 1.
3. WHEN `resolve` has been returned for the current SGT day, THE Evaluator SHALL NOT return `start_ladder` again on the same SGT day, regardless of subsequent system state.
4. WHEN `now` is more than 30 minutes after the end of the check-in window AND the radio is offline AND no check-in has occurred for that SGT day AND `ladder_done_today` is False AND the Pause_Flag is false AND the ladder has not yet started, THE Evaluator SHALL return `start_ladder`.

### Requirement 4: Escalate the ladder when no acknowledgement is received

**User Story:** As a family member, I want the system to contact the neighbour and then the care contact if no one responds, so that Ah Ma is never left unattended.

#### Acceptance Criteria

1. WHEN the ladder is at level 1 AND no acknowledgement has been received AND 30 minutes have elapsed since level 1 was entered, THE Evaluator SHALL return `escalate` to level 2 (neighbour).
2. WHEN the ladder is at level 2 AND no acknowledgement has been received AND 30 minutes have elapsed since level 2 was entered, THE Evaluator SHALL return `escalate` to level 3 (care contact).
3. THE Evaluator SHALL NOT return `escalate` from level 1 directly to level 3, skipping level 2.
4. WHEN the ladder is at level 3 AND no acknowledgement has been received, THE Evaluator SHALL return `nothing` (the ladder is fully exhausted).
5. FOR ANY state where the ladder is at level L, THE Evaluator SHALL NOT return `escalate` to any level beyond L + 1 in a single call.

### Requirement 5: Resolve all alerts on acknowledgement or check-in

**User Story:** As a family member, I want all active alerts to stop the moment someone acknowledges or Ah Ma checks in, so that the ladder does not continue unnecessarily.

#### Acceptance Criteria

1. WHEN an acknowledgement is recorded from any ladder contact AND the ladder is active (`level > 0` AND `resolved` is False), THE Evaluator SHALL return `resolve`.
2. WHEN Ah Ma performs a check-in AND the ladder is active (`level > 0` AND `resolved` is False), THE Evaluator SHALL return `resolve`.
3. WHEN `resolve` is returned, THE Evaluator SHALL do so regardless of which ladder level is currently active.

### Requirement 6: Respect the pause flag

**User Story:** As a family member, I want to pause check-in monitoring during planned absences, so that false alerts are not sent when Ah Ma is away with family.

#### Acceptance Criteria

1. WHILE the Pause_Flag is true, THE Evaluator SHALL return `nothing` and SHALL NOT return `start_ladder` or `escalate`.
2. WHEN the Pause_Flag transitions from true to false, THE Evaluator SHALL resume normal evaluation on the next call.

### Requirement 7: Guarantee Ah Ma is never forgotten

**User Story:** As a care contact, I want to be assured that someone always checks on Ah Ma within a bounded time, so that she is never left without contact for too long.

#### Acceptance Criteria

1. FOR ALL valid states where the Pause_Flag is false and no check-in has occurred for that SGT day, THE Evaluator SHALL guarantee that by the end of the check-in window plus 70 minutes, either a check-in has occurred or an alert has reached Ladder_State level 3 (care contact). This guarantee applies whether the radio is online or offline.
2. WHEN the Evaluator is called on a 5-minute cadence, THE Evaluator SHALL produce actions whose cumulative effect satisfies the Never Forgotten guarantee within the 70-minute bound.
