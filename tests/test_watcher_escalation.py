"""
tests/test_watcher_escalation.py

Hypothesis property-based tests for core/watcher_escalation.py.
"""

from datetime import date, datetime, time, timedelta, timezone

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from core.watcher_escalation import CheckInWindow, learn_window

# SGT is UTC+8; no pytz or zoneinfo required.
_SGT = timezone(timedelta(hours=8))


# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------

# UTC-aware timestamps: generate datetimes with tzinfo=timezone.utc.
# Use a wide but realistic range so the SGT conversion stays on valid dates.
_utc_timestamps = st.datetimes(
    min_value=datetime(2000, 1, 1),
    max_value=datetime(2099, 12, 31),
    timezones=st.just(timezone.utc),
)

# Arbitrary SGT family_default_time values across the full 00:00–23:59 range.
_family_default_times = st.times()

# Arbitrary date values for the `day` parameter.
_days = st.dates(
    min_value=date(2000, 1, 1),
    max_value=date(2099, 12, 31),
)


# ---------------------------------------------------------------------------
# Property 4: Window Bounds
# Feature: watcher-escalation, Property 4: Window Bounds
# ---------------------------------------------------------------------------

@settings(max_examples=100)
@given(
    checkins=st.lists(_utc_timestamps),
    family_default_time=_family_default_times,
    day=_days,
)
def test_window_bounds_always_in_range(
    checkins: list,
    family_default_time: time,
    day: date,
) -> None:
    # Feature: watcher-escalation, Property 4: Window Bounds
    # Validates: Requirements 1.4

    window = learn_window(checkins, family_default_time, day)

    # Convert UTC window boundaries back to SGT for assertion.
    start_sgt = window.start.astimezone(_SGT).time()
    end_sgt = window.end.astimezone(_SGT).time()

    assert start_sgt >= time(5, 0), (
        f"Window start {start_sgt} is before 05:00 SGT "
        f"(family_default_time={family_default_time}, day={day})"
    )
    assert end_sgt <= time(12, 0), (
        f"Window end {end_sgt} is after 12:00 SGT "
        f"(family_default_time={family_default_time}, day={day})"
    )


# ---------------------------------------------------------------------------
# Strategies for SystemState / evaluate()
# ---------------------------------------------------------------------------

from core.watcher_escalation import Action, LadderState, SystemState, evaluate

# Valid LadderState: level 0 has no entered_at; levels 1–3 require entered_at.
_ladder_level_0 = st.builds(
    LadderState,
    level=st.just(0),
    entered_at=st.just(None),
    acknowledged=st.booleans(),
    resolved=st.booleans(),
)

_ladder_level_nonzero = st.integers(min_value=1, max_value=3).flatmap(
    lambda lvl: st.builds(
        LadderState,
        level=st.just(lvl),
        entered_at=_utc_timestamps.map(lambda dt: dt),
        acknowledged=st.booleans(),
        resolved=st.booleans(),
    )
)

_valid_ladder = st.one_of(_ladder_level_0, _ladder_level_nonzero)

# Optional UTC-aware datetime (None or a timestamp).
_optional_utc = st.one_of(st.none(), _utc_timestamps)

# Full arbitrary SystemState, with paused forced to True afterwards.
_system_state_paused = st.builds(
    SystemState,
    checkins=st.lists(_utc_timestamps),
    ladder=_valid_ladder,
    last_heartbeat=_optional_utc,
    paused=st.just(True),          # always paused
    family_default_time=_family_default_times,
    today_checked_in=st.booleans(),
    ladder_done_today=st.booleans(),
    offline_notified=st.booleans(),
)


# ---------------------------------------------------------------------------
# Property 5: Paused Means No Alerts
# Feature: watcher-escalation, Property 5: Paused Means No Alerts
# ---------------------------------------------------------------------------

@settings(max_examples=100)
@given(
    state=_system_state_paused,
    now=_utc_timestamps,
)
def test_paused_never_starts_or_escalates(
    state: SystemState,
    now: datetime,
) -> None:
    # Feature: watcher-escalation, Property 5: Paused Means No Alerts
    # Validates: Requirements 6.1

    action = evaluate(state, now)

    assert action is not Action.START_LADDER, (
        f"evaluate() returned START_LADDER with paused=True; state={state!r}, now={now!r}"
    )
    assert action is not Action.ESCALATE, (
        f"evaluate() returned ESCALATE with paused=True; state={state!r}, now={now!r}"
    )


# ---------------------------------------------------------------------------
# Strategies for Property 3 sub-tests
# ---------------------------------------------------------------------------

# Active ladder: level > 0, resolved=False, entered_at set.
_active_ladder = st.integers(min_value=1, max_value=3).flatmap(
    lambda lvl: st.builds(
        LadderState,
        level=st.just(lvl),
        entered_at=_utc_timestamps.map(lambda dt: dt),
        acknowledged=st.booleans(),
        resolved=st.just(False),
    )
)

# Active ladder with acknowledgement or today_checked_in triggering resolve.
# paused must be False so Priority 2 fires before Priority 1.
_system_state_resolve = st.builds(
    SystemState,
    checkins=st.lists(_utc_timestamps),
    ladder=_active_ladder,
    last_heartbeat=_optional_utc,
    paused=st.just(False),
    family_default_time=_family_default_times,
    today_checked_in=st.booleans(),
    ladder_done_today=st.booleans(),
    offline_notified=st.booleans(),
).filter(
    # At least one of acknowledged or today_checked_in must be True so
    # Priority 2 (RESOLVE) fires.
    lambda s: s.ladder.acknowledged or s.today_checked_in
)

# State with level=0 ladder and paused=False.
_system_state_level0 = st.builds(
    SystemState,
    checkins=st.lists(_utc_timestamps),
    ladder=st.builds(
        LadderState,
        level=st.just(0),
        entered_at=st.just(None),
        acknowledged=st.booleans(),
        resolved=st.booleans(),
    ),
    last_heartbeat=_optional_utc,
    paused=st.just(False),
    family_default_time=_family_default_times,
    today_checked_in=st.booleans(),
    ladder_done_today=st.booleans(),
    offline_notified=st.booleans(),
)


# ---------------------------------------------------------------------------
# Property 3: Ladder Integrity
# Feature: watcher-escalation, Property 3: Ladder Integrity
# ---------------------------------------------------------------------------

@settings(max_examples=100)
@given(
    state=_system_state_level0,
    now=_utc_timestamps,
)
def test_ladder_never_skips_level(
    state: SystemState,
    now: datetime,
) -> None:
    # Feature: watcher-escalation, Property 3: Ladder Integrity
    # Validates: Requirements 4.3, 4.5, 5.1, 5.2, 5.3
    #
    # With level=0, a single evaluate() call must not return ESCALATE.
    # ESCALATE means "advance one level", but the ladder has not been
    # started yet (START_LADDER would be needed first), so jumping
    # straight to ESCALATE would skip level 1 entirely.

    action = evaluate(state, now)

    assert action is not Action.ESCALATE, (
        f"evaluate() returned ESCALATE from ladder level 0 (would skip level 1); "
        f"state={state!r}, now={now!r}"
    )


@settings(max_examples=100)
@given(
    state=_system_state_resolve,
    now=_utc_timestamps,
)
def test_ladder_stops_on_resolve(
    state: SystemState,
    now: datetime,
) -> None:
    # Feature: watcher-escalation, Property 3: Ladder Integrity
    # Validates: Requirements 4.3, 4.5, 5.1, 5.2, 5.3
    #
    # When the ladder is active AND (acknowledged OR today_checked_in) AND
    # paused=False, evaluate() must return RESOLVE — not ESCALATE or
    # START_LADDER.

    action = evaluate(state, now)

    assert action is Action.RESOLVE, (
        f"evaluate() should return RESOLVE when ladder is active and "
        f"acknowledged={state.ladder.acknowledged} / "
        f"today_checked_in={state.today_checked_in}; "
        f"got {action!r}; state={state!r}, now={now!r}"
    )


@settings(max_examples=100)
@given(
    state=st.builds(
        SystemState,
        checkins=st.lists(_utc_timestamps),
        ladder=_active_ladder,
        last_heartbeat=_optional_utc,
        paused=st.just(False),
        family_default_time=_family_default_times,
        today_checked_in=st.just(False),   # prevent RESOLVE so ESCALATE can fire
        ladder_done_today=st.booleans(),
        offline_notified=st.booleans(),
    ).filter(
        # acknowledged=False so Priority 2 (RESOLVE) does not fire,
        # allowing us to observe whether ESCALATE is returned.
        lambda s: not s.ladder.acknowledged
    ),
    now=_utc_timestamps,
)
def test_ladder_advances_at_most_one_level(
    state: SystemState,
    now: datetime,
) -> None:
    # Feature: watcher-escalation, Property 3: Ladder Integrity
    # Validates: Requirements 4.3, 4.5, 5.1, 5.2, 5.3
    #
    # A single evaluate() call may return ESCALATE at most once, meaning the
    # level advances by exactly 1.  The only levels from which ESCALATE is
    # defined are 1 (→2) and 2 (→3).  Level 3 never returns ESCALATE
    # (Priority 5 returns NOTHING).  This confirms no call can skip a level
    # (e.g. level 1 → level 3 in one step is impossible because ESCALATE
    # from level 1 means "go to level 2", and there is no second ESCALATE
    # in the same call).

    action = evaluate(state, now)

    # Level 3: ladder is exhausted; ESCALATE must never be returned.
    if state.ladder.level == 3:
        assert action is not Action.ESCALATE, (
            f"evaluate() returned ESCALATE at level 3 (ladder exhausted); "
            f"state={state!r}, now={now!r}"
        )


# ---------------------------------------------------------------------------
# Strategies for Property 2 (Offline Is Not Missing)
# ---------------------------------------------------------------------------

# A "fully arbitrary but structurally valid" SystemState with paused=False.
# We deliberately do NOT fix last_heartbeat here — the test body will override it.
_base_system_state = st.builds(
    SystemState,
    checkins=st.lists(_utc_timestamps),
    ladder=_valid_ladder,
    last_heartbeat=_optional_utc,          # overridden in the test
    paused=st.just(False),
    family_default_time=_family_default_times,
    today_checked_in=st.booleans(),
    ladder_done_today=st.booleans(),
    offline_notified=st.booleans(),
)

# heartbeat is None or now − 31 minutes (stale).
# We use a flag to pick which variant; the test body computes the stale value.
_offline_flag = st.booleans()   # True → None, False → stale (now − 31 min)


# ---------------------------------------------------------------------------
# Property 2: Offline Is Not Missing
# Feature: watcher-escalation, Property 2: Offline Is Not Missing
# ---------------------------------------------------------------------------

@settings(max_examples=100)
@given(
    base_state=_base_system_state.filter(lambda s: s.ladder.level == 0),
    now=_utc_timestamps,
    use_none=_offline_flag,
)
def test_offline_never_starts_ladder(
    base_state: SystemState,
    now: datetime,
    use_none: bool,
) -> None:
    # Feature: watcher-escalation, Property 2: Offline Is Not Missing
    # Validates: Requirements 2.2, 2.4

    # Determine an offline last_heartbeat: either None or 31 minutes stale.
    stale_heartbeat: datetime | None = (
        None if use_none else now - timedelta(minutes=31)
    )

    # Rebuild the state with the forced offline heartbeat.
    state = SystemState(
        checkins=base_state.checkins,
        ladder=base_state.ladder,
        last_heartbeat=stale_heartbeat,
        paused=False,                           # keep paused=False so we exercise the offline path
        family_default_time=base_state.family_default_time,
        today_checked_in=base_state.today_checked_in,
        ladder_done_today=base_state.ladder_done_today,
        offline_notified=base_state.offline_notified,
    )

    # Compute the window the same way evaluate() does internally.
    day_sgt = now.astimezone(_SGT).date()
    window = learn_window(state.checkins, state.family_default_time, day_sgt)

    # Only exercise states where now ≤ window.end (before the window closes).
    # If the window has already ended, START_LADDER is legitimately allowed
    # by priorities 7 and 8, so we skip those cases.
    if now > window.end:
        return

    action = evaluate(state, now)

    assert action is not Action.START_LADDER, (
        f"evaluate() returned START_LADDER with offline radio before window.end; "
        f"last_heartbeat={'None' if use_none else 'stale'}, "
        f"now={now!r}, window.end={window.end!r}, action={action!r}, state={state!r}"
    )
    assert action is not Action.ESCALATE, (
        f"evaluate() returned ESCALATE with offline radio before window.end; "
        f"last_heartbeat={'None' if use_none else 'stale'}, "
        f"now={now!r}, window.end={window.end!r}, action={action!r}, state={state!r}"
    )


# ---------------------------------------------------------------------------
# Strategies for Property 1 (Never Forgotten)
# ---------------------------------------------------------------------------

# A fixed fresh heartbeat offset: "last heartbeat was N minutes ago".
# 0 means just received (radio online).
_fresh_heartbeat_age_minutes = st.integers(min_value=0, max_value=29)

# We build states where:
#   - paused=False
#   - today_checked_in=False
#   - ladder_done_today=False
#   - ladder at level 0 (not yet started)
#   - window.end is in the past relative to a base `now`
#
# To guarantee window.end is in the past we set `now = window.end + δ` where
# δ ≥ 1 minute, computed after drawing the window.  We capture that by
# generating a family_default_time between 06:30 and 10:30 SGT so the window
# is well inside the 05:00–12:00 bounds and there is plenty of room to
# position `now` at window.end without clamping surprises.
_safe_family_default_times = st.times(
    min_value=__import__("datetime").time(6, 30),
    max_value=__import__("datetime").time(10, 30),
)

# Base UTC datetime from which we construct the scenario.
# We pick a narrow range so SGT day conversion is stable.
_base_utc = st.datetimes(
    min_value=datetime(2024, 1, 1, tzinfo=timezone.utc),
    max_value=datetime(2026, 12, 31, tzinfo=timezone.utc),
    timezones=st.just(timezone.utc),
)


# ---------------------------------------------------------------------------
# Property 1: Never Forgotten
# Feature: watcher-escalation, Property 1: Never Forgotten
# ---------------------------------------------------------------------------

@settings(max_examples=500)
@given(
    base_now=_base_utc,
    family_default_time=_safe_family_default_times,
    fresh_hb_age=_fresh_heartbeat_age_minutes,
)
def test_never_forgotten(
    base_now: datetime,
    family_default_time,
    fresh_hb_age: int,
) -> None:
    # Feature: watcher-escalation, Property 1: Never Forgotten
    # Validates: Requirements 7.1, 7.2

    day_sgt = base_now.astimezone(_SGT).date()

    # Compute the window for this scenario.
    # We use an empty checkins list so learn_window uses family_default_time.
    window = learn_window([], family_default_time, day_sgt)

    # Set base_now to window.end so the simulation starts right at window
    # close.  This is the earliest point at which START_LADDER can fire.
    sim_start = window.end

    # -----------------------------------------------------------------------
    # Helper: run the simulation and return the final ladder level.
    # -----------------------------------------------------------------------
    def _simulate(last_heartbeat, offline_notified: bool) -> int:
        """Advance time in 5-minute steps from sim_start to sim_start+70 min.

        Returns the ladder level reached by the end of the simulation.
        """
        # Mutable simulation state
        ladder = LadderState(
            level=0,
            entered_at=None,
            acknowledged=False,
            resolved=False,
        )
        today_checked_in = False
        cur_offline_notified = offline_notified

        for step in range(0, 75, 5):   # 0, 5, 10, …, 70  (inclusive)
            now = sim_start + timedelta(minutes=step)

            state = SystemState(
                checkins=[],
                ladder=ladder,
                last_heartbeat=last_heartbeat,
                paused=False,
                family_default_time=family_default_time,
                today_checked_in=today_checked_in,
                ladder_done_today=False,
                offline_notified=cur_offline_notified,
            )

            action = evaluate(state, now)

            if action is Action.START_LADDER:
                ladder = LadderState(
                    level=1,
                    entered_at=now,
                    acknowledged=False,
                    resolved=False,
                )
            elif action is Action.ESCALATE:
                ladder = LadderState(
                    level=ladder.level + 1,
                    entered_at=now,
                    acknowledged=False,
                    resolved=False,
                )
            elif action is Action.RESOLVE:
                ladder = LadderState(
                    level=ladder.level,
                    entered_at=ladder.entered_at,
                    acknowledged=ladder.acknowledged,
                    resolved=True,
                )
                today_checked_in = True
            elif action is Action.RADIO_OFFLINE:
                cur_offline_notified = True

            if today_checked_in:
                break

        return ladder.level, today_checked_in

    # -----------------------------------------------------------------------
    # Path A: radio online (fresh heartbeat received just before sim_start).
    # -----------------------------------------------------------------------
    online_heartbeat = sim_start - timedelta(minutes=fresh_hb_age)
    level_online, checked_in_online = _simulate(
        last_heartbeat=online_heartbeat,
        offline_notified=False,
    )

    assert level_online >= 3 or checked_in_online, (
        f"[ONLINE] Never Forgotten violated: ladder level={level_online}, "
        f"today_checked_in={checked_in_online} at window.end+70min. "
        f"family_default_time={family_default_time}, window.end={window.end!r}, "
        f"fresh_hb_age={fresh_hb_age}"
    )

    # -----------------------------------------------------------------------
    # Path B: radio offline (last_heartbeat=None).
    # offline_notified starts False so RADIO_OFFLINE fires first, then
    # START_LADDER fires at window.end (Priority 7).
    # -----------------------------------------------------------------------
    level_offline, checked_in_offline = _simulate(
        last_heartbeat=None,
        offline_notified=False,
    )

    assert level_offline >= 3 or checked_in_offline, (
        f"[OFFLINE] Never Forgotten violated: ladder level={level_offline}, "
        f"today_checked_in={checked_in_offline} at window.end+70min. "
        f"family_default_time={family_default_time}, window.end={window.end!r}"
    )


# ---------------------------------------------------------------------------
# Example tests
# ---------------------------------------------------------------------------

def _make_window_past(family_default_time: time, day: date) -> CheckInWindow:
    """Helper: return a window for `day` based on `family_default_time`."""
    return learn_window([], family_default_time, day)


def _utc(year: int, month: int, day_: int, hour: int, minute: int = 0) -> datetime:
    """Shorthand for a UTC-aware datetime."""
    return datetime(year, month, day_, hour, minute, tzinfo=timezone.utc)


def _sgt_time_of(dt: datetime) -> time:
    """Return the SGT time-of-day for a UTC datetime."""
    return dt.astimezone(_SGT).time()


# -- learn_window examples --------------------------------------------------

def test_empty_checkins_uses_family_default_time() -> None:
    """Empty check-in list → window centre is family_default_time (Req 1.1)."""
    # family_default_time = 08:00 SGT; half-width = ±90 min
    # expected: start = 06:30 SGT, end = 09:30 SGT
    fdt = time(8, 0)
    day = date(2025, 6, 1)
    window = learn_window([], fdt, day)

    assert _sgt_time_of(window.start) == time(6, 30), (
        f"Expected start 06:30 SGT, got {_sgt_time_of(window.start)}"
    )
    assert _sgt_time_of(window.end) == time(9, 30), (
        f"Expected end 09:30 SGT, got {_sgt_time_of(window.end)}"
    )


def test_family_default_time_before_0530_clamps_start_to_0500() -> None:
    """family_default_time before 05:30 SGT → window start clamps to 05:00 SGT (Req 1.4)."""
    # family_default_time = 05:00 SGT; raw start = 03:30 SGT (clamped to 05:00)
    fdt = time(5, 0)
    day = date(2025, 6, 1)
    window = learn_window([], fdt, day)

    start_sgt = _sgt_time_of(window.start)
    assert start_sgt == time(5, 0), (
        f"Expected start 05:00 SGT after clamping, got {start_sgt}"
    )


def test_family_default_time_after_1030_clamps_end_to_1200() -> None:
    """family_default_time after 10:30 SGT → window end clamps to 12:00 SGT (Req 1.4)."""
    # family_default_time = 11:00 SGT; raw end = 12:30 SGT (clamped to 12:00)
    fdt = time(11, 0)
    day = date(2025, 6, 1)
    window = learn_window([], fdt, day)

    end_sgt = _sgt_time_of(window.end)
    assert end_sgt == time(12, 0), (
        f"Expected end 12:00 SGT after clamping, got {end_sgt}"
    )


def test_learn_window_uses_median_of_first_daily_checkins() -> None:
    """learn_window with ≥3 distinct SGT days uses median of first daily check-ins (Req 1.2).

    Scenario: 3 days of check-ins with known first daily SGT times:
      Day 1 (2025-06-01 SGT): first check-in at 07:00 SGT  → 23:00 UTC previous day
      Day 2 (2025-06-02 SGT): first check-in at 08:00 SGT  → 00:00 UTC same day
      Day 3 (2025-06-03 SGT): first check-in at 09:00 SGT  → 01:00 UTC same day
    Times in seconds: 25200, 28800, 32400 → sorted → median = 28800 → 08:00 SGT
    Expected window: start = 06:30 SGT, end = 09:30 SGT
    """
    # 07:00 SGT 2025-06-01 = 23:00 UTC 2025-05-31
    ci1 = _utc(2025, 5, 31, 23, 0)
    # 08:00 SGT 2025-06-02 = 00:00 UTC 2025-06-02
    ci2 = _utc(2025, 6, 2, 0, 0)
    # 09:00 SGT 2025-06-03 = 01:00 UTC 2025-06-03
    ci3 = _utc(2025, 6, 3, 1, 0)

    day = date(2025, 6, 4)
    window = learn_window([ci1, ci2, ci3], time(6, 0), day)

    start_sgt = _sgt_time_of(window.start)
    end_sgt = _sgt_time_of(window.end)

    assert start_sgt == time(6, 30), (
        f"Expected start 06:30 SGT (median 08:00 − 90 min), got {start_sgt}"
    )
    assert end_sgt == time(9, 30), (
        f"Expected end 09:30 SGT (median 08:00 + 90 min), got {end_sgt}"
    )


def test_learn_window_uses_only_first_checkin_per_day() -> None:
    """learn_window uses only the earliest check-in per SGT day for the median (Req 1.2).

    Scenario: 3 SGT days, each with two check-ins.
      Day 1: 07:00 SGT and 09:00 SGT → only 07:00 counts
      Day 2: 08:00 SGT and 10:00 SGT → only 08:00 counts
      Day 3: 07:30 SGT and 11:00 SGT → only 07:30 counts
    Times: 07:00, 08:00, 07:30 → sorted seconds: 25200, 27000, 28800
    Median = 27000 s = 07:30 SGT
    Expected window: start = 06:00 SGT, end = 09:00 SGT
    """
    # Day 1: 07:00 SGT = 23:00 UTC prior day; 09:00 SGT = 01:00 UTC same day
    day1_first = _utc(2025, 5, 31, 23, 0)   # 07:00 SGT 2025-06-01
    day1_late  = _utc(2025, 6, 1, 1, 0)     # 09:00 SGT 2025-06-01

    # Day 2: 08:00 SGT = 00:00 UTC same day; 10:00 SGT = 02:00 UTC
    day2_first = _utc(2025, 6, 2, 0, 0)     # 08:00 SGT 2025-06-02
    day2_late  = _utc(2025, 6, 2, 2, 0)     # 10:00 SGT 2025-06-02

    # Day 3: 07:30 SGT = 23:30 UTC prior day; 11:00 SGT = 03:00 UTC
    day3_first = _utc(2025, 6, 2, 23, 30)   # 07:30 SGT 2025-06-03
    day3_late  = _utc(2025, 6, 3, 3, 0)     # 11:00 SGT 2025-06-03

    day = date(2025, 6, 4)
    window = learn_window(
        [day1_first, day1_late, day2_first, day2_late, day3_first, day3_late],
        time(8, 0),
        day,
    )

    start_sgt = _sgt_time_of(window.start)
    end_sgt = _sgt_time_of(window.end)

    assert start_sgt == time(6, 0), (
        f"Expected start 06:00 SGT (median 07:30 − 90 min), got {start_sgt}"
    )
    assert end_sgt == time(9, 0), (
        f"Expected end 09:00 SGT (median 07:30 + 90 min), got {end_sgt}"
    )


# -- evaluate examples -------------------------------------------------------

# Reference date/time for evaluate() tests: 2025-06-01 10:00 SGT = 02:00 UTC
_REF_NOW = _utc(2025, 6, 1, 2, 0)   # 10:00 SGT — well past a 08:30 window end
_REF_DAY = date(2025, 6, 1)
_REF_FDT = time(8, 0)                # window: 06:30–09:30 SGT; end UTC = 01:30

# Precompute the reference window end so tests can be explicit.
# family_default_time=08:00 SGT → end = 09:30 SGT = 01:30 UTC
_REF_WINDOW_END = _utc(2025, 6, 1, 1, 30)  # 09:30 SGT

# A fresh heartbeat: 5 minutes before REF_NOW (radio online)
_FRESH_HB = _REF_NOW - timedelta(minutes=5)

# A stale heartbeat: 35 minutes before REF_NOW (radio offline)
_STALE_HB = _REF_NOW - timedelta(minutes=35)

_NO_LADDER = LadderState(level=0, entered_at=None, acknowledged=False, resolved=False)


def _state(**overrides) -> SystemState:
    """Build a SystemState with sensible defaults, allowing specific overrides."""
    defaults = dict(
        checkins=[],
        ladder=_NO_LADDER,
        last_heartbeat=_FRESH_HB,
        paused=False,
        family_default_time=_REF_FDT,
        today_checked_in=False,
        ladder_done_today=False,
        offline_notified=False,
    )
    defaults.update(overrides)
    return SystemState(**defaults)


def test_radio_back_online_no_missed_checkin_returns_nothing() -> None:
    """Radio comes back online before the window ends and no check-in was missed → NOTHING (Req 2.3).

    Use a 'now' that is BEFORE the window end so START_LADDER cannot fire.
    """
    # 09:00 SGT = 01:00 UTC — inside the window (end is 01:30 UTC)
    now_before_window_end = _utc(2025, 6, 1, 1, 0)
    hb_just_now = now_before_window_end - timedelta(minutes=2)

    state = _state(last_heartbeat=hb_just_now)
    action = evaluate(state, now_before_window_end)
    assert action is Action.NOTHING, (
        f"Expected NOTHING when radio is online and window not yet ended, got {action!r}"
    )


def test_ladder_at_level3_no_ack_returns_nothing() -> None:
    """Ladder at level 3 with no acknowledgement → NOTHING (ladder exhausted, Req 4.4)."""
    ladder_l3 = LadderState(
        level=3,
        entered_at=_REF_NOW - timedelta(minutes=65),
        acknowledged=False,
        resolved=False,
    )
    state = _state(ladder=ladder_l3)
    action = evaluate(state, _REF_NOW)
    assert action is Action.NOTHING, (
        f"Expected NOTHING at ladder level 3 with no ack, got {action!r}"
    )


def test_ladder_done_today_prevents_new_ladder() -> None:
    """ladder_done_today=True → evaluate() returns NOTHING, not START_LADDER (Req 4.4).

    Window has ended, radio is online, and Ah Ma has not checked in today,
    but the ladder was already resolved earlier this SGT day.
    """
    state = _state(
        last_heartbeat=_FRESH_HB,
        today_checked_in=False,
        ladder_done_today=True,
    )
    action = evaluate(state, _REF_NOW)
    assert action is Action.NOTHING, (
        f"Expected NOTHING when ladder_done_today=True, got {action!r}"
    )


def test_offline_notified_true_prevents_repeat_radio_offline() -> None:
    """offline_notified=True → evaluate() returns NOTHING, not RADIO_OFFLINE (Req 2.3).

    Radio is still offline and the ladder has not been started.
    """
    state = _state(
        last_heartbeat=_STALE_HB,
        offline_notified=True,
        # Keep now BEFORE window end so START_LADDER (priority 7) doesn't fire
        # We'll use a fresh 'now' inside the window for this test.
    )
    # Use a time inside the window: 09:00 SGT = 01:00 UTC
    now_inside_window = _utc(2025, 6, 1, 1, 0)
    stale_hb = now_inside_window - timedelta(minutes=35)
    state2 = _state(
        last_heartbeat=stale_hb,
        offline_notified=True,
    )
    action = evaluate(state2, now_inside_window)
    assert action is Action.NOTHING, (
        f"Expected NOTHING when offline_notified=True (no repeat alert), got {action!r}"
    )


def test_offline_notified_reset_allows_new_radio_offline() -> None:
    """After offline_notified is reset to False, a new offline episode triggers RADIO_OFFLINE again (Req 2.3).

    Simulates: heartbeat arrives → caller resets offline_notified=False →
    radio goes offline again → evaluate() returns RADIO_OFFLINE.
    """
    # Step 1: radio is offline, offline_notified=False → first notification
    now_inside_window = _utc(2025, 6, 1, 1, 0)
    stale_hb_1 = now_inside_window - timedelta(minutes=35)
    state_first_offline = _state(
        last_heartbeat=stale_hb_1,
        offline_notified=False,
    )
    action1 = evaluate(state_first_offline, now_inside_window)
    assert action1 is Action.RADIO_OFFLINE, (
        f"Expected RADIO_OFFLINE on first offline episode, got {action1!r}"
    )

    # Step 2: heartbeat arrives — caller resets offline_notified=False.
    # (Caller responsibility; we just construct the reset state directly.)
    # Step 3: radio goes offline again — offline_notified is False after reset.
    now_later = now_inside_window + timedelta(minutes=10)
    stale_hb_2 = now_later - timedelta(minutes=35)
    state_second_offline = _state(
        last_heartbeat=stale_hb_2,
        offline_notified=False,   # reset by caller after heartbeat was received
    )
    action2 = evaluate(state_second_offline, now_later)
    assert action2 is Action.RADIO_OFFLINE, (
        f"Expected RADIO_OFFLINE again after offline_notified was reset, got {action2!r}"
    )
