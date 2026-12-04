"""
core/watcher_escalation.py

Pure functions and data types for the Kampong Wire watcher/escalation logic.
No I/O, no database calls, no network access.  Callers supply full state and
receive a single Action value back.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from enum import Enum, auto
from typing import List, Optional


# ---------------------------------------------------------------------------
# Action enum
# ---------------------------------------------------------------------------

class Action(Enum):
    NOTHING       = auto()
    RADIO_OFFLINE = auto()   # sent to family only
    START_LADDER  = auto()   # alert family (level 1)
    ESCALATE      = auto()   # advance one level
    RESOLVE       = auto()   # stop all active alerts


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CheckInWindow:
    """UTC datetimes bounding the check-in window for a specific SGT calendar day.
    Corresponds to a clamped 05:00–12:00 SGT range.
    """
    start: datetime   # UTC
    end:   datetime   # UTC


@dataclass(frozen=True)
class LadderState:
    """
    level: 0 = not started, 1 = family, 2 = neighbour, 3 = care contact
    entered_at: UTC time the current level was entered (None when level == 0)
    acknowledged: True once any contact on the ladder has acknowledged
    resolved: True once RESOLVE has been returned for the current episode

    The ladder is considered **active** when level > 0 AND resolved is False.
    """
    level:        int
    entered_at:   Optional[datetime]
    acknowledged: bool
    resolved:     bool


@dataclass(frozen=True)
class SystemState:
    """Complete snapshot passed to evaluate()."""
    checkins:            List[datetime]        # UTC; each is one confirmed check-in
    ladder:              LadderState
    last_heartbeat:      Optional[datetime]    # UTC; None = never received
    paused:              bool
    family_default_time: time                  # SGT time-of-day
    today_checked_in:    bool                  # True if Ah Ma has checked in today
    ladder_done_today:   bool                  # True once RESOLVE returned this SGT day; caller resets at SGT midnight
    offline_notified:    bool                  # True after RADIO_OFFLINE returned for current offline episode; caller resets on heartbeat


# ---------------------------------------------------------------------------
# Internal validation helpers
# ---------------------------------------------------------------------------

def _require_aware(dt: datetime, label: str) -> None:
    """Raise ValueError if *dt* is a naive datetime."""
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        raise ValueError(
            f"{label} must be a UTC-aware datetime, got naive datetime: {dt!r}"
        )


def _validate_ladder(ladder: LadderState) -> None:
    """Raise ValueError for structurally invalid LadderState values."""
    if ladder.level not in (0, 1, 2, 3):
        raise ValueError(
            f"ladder.level must be 0, 1, 2, or 3; got {ladder.level!r}"
        )
    if ladder.level > 0 and ladder.entered_at is None:
        raise ValueError("entered_at required when ladder level > 0")


def _validate_system_state(state: SystemState, now: datetime) -> None:
    """Run all input validation for evaluate()."""
    # Validate 'now'
    if now.tzinfo is None or now.tzinfo.utcoffset(now) is None:
        raise ValueError("now must be a UTC-aware datetime")

    # Validate each check-in datetime
    for ci in state.checkins:
        _require_aware(ci, "checkins entry")

    # Validate ladder
    _validate_ladder(state.ladder)


# ---------------------------------------------------------------------------
# SGT timezone constant
# ---------------------------------------------------------------------------

_SGT = timezone(timedelta(hours=8))
_SGT_WINDOW_START = time(5, 0)   # 05:00 SGT
_SGT_WINDOW_END   = time(12, 0)  # 12:00 SGT
_HALF_WIDTH       = timedelta(minutes=90)


# ---------------------------------------------------------------------------
# learn_window
# ---------------------------------------------------------------------------

def learn_window(
    checkins: List[datetime],
    family_default_time: time,
    day: date,
) -> CheckInWindow:
    """Return the check-in window for *day* (an SGT calendar date).

    Algorithm:
    1. Convert each UTC check-in to SGT.
    2. For each SGT calendar day, keep only the earliest check-in
       (First_Daily_Checkin).
    3. Count distinct SGT days with a First_Daily_Checkin (N).
    4. If N < 3: centre on family_default_time.
    5. If N ≥ 3: take the most-recent ≤7 days, compute median SGT
       time-of-day of their First_Daily_Checkins, centre on that.
    6. Apply ±90-minute half-width; clamp start ≥ 05:00, end ≤ 12:00 SGT.
    7. Combine with *day* → full SGT datetimes → subtract 8h → UTC.
    """
    # Validate every check-in is timezone-aware
    for ci in checkins:
        _require_aware(ci, "checkins entry")

    # Step 1–3: build {sgt_date -> earliest_sgt_datetime} map
    first_daily: dict[date, datetime] = {}
    for ci in checkins:
        sgt_dt = ci.astimezone(_SGT)
        sgt_date = sgt_dt.date()
        if sgt_date not in first_daily or sgt_dt < first_daily[sgt_date]:
            first_daily[sgt_date] = sgt_dt

    n = len(first_daily)

    # Step 4–5: determine centre time
    if n < 3:
        centre = family_default_time
    else:
        # Sort by date descending, take at most 7
        recent_dates = sorted(first_daily.keys(), reverse=True)[:7]
        times_sgt = [first_daily[d].time() for d in recent_dates]

        # Compute median over seconds-since-midnight
        def _to_seconds(t: time) -> int:
            return t.hour * 3600 + t.minute * 60 + t.second

        seconds_list = sorted(_to_seconds(t) for t in times_sgt)
        m = len(seconds_list)
        if m % 2 == 1:
            median_seconds = seconds_list[m // 2]
        else:
            median_seconds = (seconds_list[m // 2 - 1] + seconds_list[m // 2]) // 2

        h, rem = divmod(median_seconds, 3600)
        minute, sec = divmod(rem, 60)
        centre = time(h, minute, sec)

    # Step 6: apply half-width, clamp
    # Work in seconds-since-midnight for arithmetic
    centre_secs = centre.hour * 3600 + centre.minute * 60 + centre.second
    half_secs = int(_HALF_WIDTH.total_seconds())   # 5400

    raw_start_secs = centre_secs - half_secs
    raw_end_secs   = centre_secs + half_secs

    min_start_secs = _SGT_WINDOW_START.hour * 3600  # 05:00 → 18000
    max_end_secs   = _SGT_WINDOW_END.hour * 3600    # 12:00 → 43200

    clamped_start_secs = max(raw_start_secs, min_start_secs)
    clamped_end_secs   = min(raw_end_secs,   max_end_secs)

    # Edge: clamping could make start ≥ end (e.g. centre beyond bounds).
    # In that case, pin both to their respective bound (zero-width window
    # at the boundary; caller treats it as "window already passed").
    if clamped_start_secs >= clamped_end_secs:
        if raw_start_secs >= max_end_secs:
            # Centre was beyond 12:00 — pin to 12:00/12:00
            clamped_start_secs = max_end_secs
            clamped_end_secs   = max_end_secs
        else:
            # Centre was before 05:00 — pin to 05:00/05:00
            clamped_start_secs = min_start_secs
            clamped_end_secs   = min_start_secs

    def _secs_to_time(s: int) -> time:
        h, rem = divmod(s, 3600)
        m, sec = divmod(rem, 60)
        return time(h, m, sec)

    start_sgt_time = _secs_to_time(clamped_start_secs)
    end_sgt_time   = _secs_to_time(clamped_end_secs)

    # Step 7: combine with day, convert SGT → UTC
    sgt_start = datetime(day.year, day.month, day.day,
                         start_sgt_time.hour, start_sgt_time.minute,
                         start_sgt_time.second, tzinfo=_SGT)
    sgt_end   = datetime(day.year, day.month, day.day,
                         end_sgt_time.hour, end_sgt_time.minute,
                         end_sgt_time.second, tzinfo=_SGT)

    utc_start = sgt_start.astimezone(timezone.utc)
    utc_end   = sgt_end.astimezone(timezone.utc)

    return CheckInWindow(start=utc_start, end=utc_end)


# ---------------------------------------------------------------------------
# evaluate
# ---------------------------------------------------------------------------

def evaluate(state: SystemState, now: datetime) -> Action:
    """Evaluate the system state at *now* and return the single action to take.

    Rules are checked in strict priority order (1–9); the first matching rule wins.

    *now* must be a UTC-aware datetime.
    """
    # Input validation
    if now.tzinfo is None or now.tzinfo.utcoffset(now) is None:
        raise ValueError("now must be a UTC-aware datetime")
    _validate_system_state(state, now)

    # Priority 1 — Paused: no alerts while monitoring is suspended.
    if state.paused:
        return Action.NOTHING

    # Priority 2 — Resolve: stop the ladder as soon as anyone acknowledges
    # or Ah Ma checks in.  Applies whenever the ladder is active
    # (level > 0 AND not yet resolved).
    ladder_active = state.ladder.level > 0 and not state.ladder.resolved

    if ladder_active and (state.today_checked_in or state.ladder.acknowledged):
        return Action.RESOLVE

    # Priority 3 — Escalate from level 1 to level 2 after 30 minutes with
    # no acknowledgement.
    if (
        ladder_active
        and state.ladder.level == 1
        and not state.ladder.acknowledged
        and now - state.ladder.entered_at >= timedelta(minutes=30)
    ):
        return Action.ESCALATE

    # Priority 4 — Escalate from level 2 to level 3 after 30 minutes with
    # no acknowledgement.
    if (
        ladder_active
        and state.ladder.level == 2
        and not state.ladder.acknowledged
        and now - state.ladder.entered_at >= timedelta(minutes=30)
    ):
        return Action.ESCALATE

    # Priority 5 — Ladder exhausted at level 3; no further escalation.
    if ladder_active and state.ladder.level == 3 and not state.ladder.acknowledged:
        return Action.NOTHING

    # Compute window once for priorities 7 and 8
    day_sgt = now.astimezone(_SGT).date()
    window = learn_window(state.checkins, state.family_default_time, day_sgt)

    # Helper: radio offline if last_heartbeat is None or stale (> 30 min)
    radio_offline = (
        state.last_heartbeat is None
        or (now - state.last_heartbeat) > timedelta(minutes=30)
    )

    # Helper: ladder not active = level 0 OR resolved
    ladder_not_active = state.ladder.level == 0 or state.ladder.resolved

    # Priority 6 — Radio offline notification (sent to family only, once per episode).
    if radio_offline and not state.offline_notified and ladder_not_active:
        return Action.RADIO_OFFLINE

    # Priority 7 — Start ladder when radio is offline AND window has ended.
    # This ensures Never Forgotten guarantee applies even when radio is offline.
    if (
        radio_offline
        and now > window.end
        and not state.today_checked_in
        and not state.ladder_done_today
        and not state.paused
        and state.ladder.level == 0
    ):
        return Action.START_LADDER

    # Priority 8 — Start ladder when radio is online AND window has ended.
    radio_online = (
        state.last_heartbeat is not None
        and (now - state.last_heartbeat) <= timedelta(minutes=30)
    )

    if (
        now > window.end
        and not state.today_checked_in
        and radio_online
        and state.ladder.level == 0
        and not state.ladder_done_today
    ):
        return Action.START_LADDER

    # Priority 9 — Default: no action needed.
    return Action.NOTHING
