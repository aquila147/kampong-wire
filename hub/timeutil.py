"""
hub/timeutil.py

Small time helpers for the Hub.  All stored times are UTC; everything shown to
people is Singapore time (SGT, UTC+08:00).

The guiding rule: every datetime these helpers return is timezone-aware, so the
pure core in ``core/watcher_escalation.py`` never receives a naive datetime.
"""

from datetime import date, datetime, timezone, timedelta

# Singapore time is a fixed offset of UTC+08:00 (no daylight saving).
SGT = timezone(timedelta(hours=8))


def parse_iso_to_utc(value: str) -> datetime:
    """Parse a radio ISO-8601 timestamp into a UTC-aware ``datetime``.

    The radio may send any offset (``...Z``, ``...+08:00``, ``...+00:00``).  A
    value carrying an offset is converted to UTC; a value without an offset is
    rejected rather than guessed, because the core must never see an ambiguous
    or naive time.

    Raises ``ValueError`` on anything that is not a valid offset-carrying ISO
    timestamp.
    """
    if not isinstance(value, str):
        raise ValueError(f"timestamp must be a string, got {type(value).__name__}")

    text = value.strip()
    if not text:
        raise ValueError("timestamp must not be empty")

    # datetime.fromisoformat handles a trailing "Z" from Python 3.11 onward;
    # normalise it here so earlier versions parse it too.
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"

    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"invalid ISO-8601 timestamp: {value!r}") from exc

    if parsed.tzinfo is None or parsed.tzinfo.utcoffset(parsed) is None:
        raise ValueError(
            f"timestamp must include a timezone offset, got naive value: {value!r}"
        )

    return parsed.astimezone(timezone.utc)


def utc_to_sgt(dt: datetime) -> datetime:
    """Convert a UTC-aware ``datetime`` to an SGT-aware ``datetime``.

    Raises ``ValueError`` if *dt* is naive, so a mistake surfaces here rather
    than as a silently wrong local time.
    """
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        raise ValueError(f"expected a timezone-aware datetime, got {dt!r}")
    return dt.astimezone(SGT)


def format_sgt_clock(dt: datetime) -> str:
    """Format a datetime as a friendly SGT wall-clock time, e.g. ``"8:12am"``.

    Accepts any timezone-aware datetime and shows it in SGT.  The hour has no
    leading zero and the am/pm marker is lower case, matching the warm,
    one-line style family messages use.
    """
    sgt = utc_to_sgt(dt)
    hour_24 = sgt.hour
    suffix = "am" if hour_24 < 12 else "pm"
    hour_12 = hour_24 % 12
    if hour_12 == 0:
        hour_12 = 12
    return f"{hour_12}:{sgt.minute:02d}{suffix}"


def format_sgt_offset(dt: datetime) -> str:
    """Format a datetime as an SGT time string of the form ``"HH:MM:SS+08:00"``.

    This is the shape the radio programme's ``scheduledTime`` field expects.
    """
    sgt = utc_to_sgt(dt)
    return sgt.strftime("%H:%M:%S") + "+08:00"


def sgt_day(dt: datetime) -> date:
    """Return the SGT calendar day a UTC-aware datetime falls on.

    Used to decide which SGT day a check-in, episode, or flag reset belongs to.
    """
    return utc_to_sgt(dt).date()
