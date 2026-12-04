"""REQUIRED property-based tests for retention and the SGT-midnight reset.

Feature: hub. These property-based tests sweep the whole input space around the
retention boundaries and the daily-flag reset, guarding the privacy retention
rules in ``privacy.md`` ("What we keep": check-ins 30 days; family voice notes
and talk-backs 7 days after their clock starts) and the SGT-day reset in
``safety.md``/Requirement 26.4.

Each test drives the real code:

- Properties 27 and 28 call ``scheduler.cleanup(conn, settings, now)``.
- Property 33 calls ``scheduler._midnight_reset(conn, settings)`` — the exact
  function the registered 00:00-SGT job runs — and asserts its effect on the
  two daily flags via ``db.get_flags``.

Properties covered (see hub/design.md "Correctness Properties"):

- Property 27 — Check-in 30-day retention (Requirement 24.1).
- Property 28 — Voice-note retention from playback or delivery
  (Requirements 7.4, 24.2, 24.3).
- Property 33 — SGT-midnight reset clears both daily flags (Requirement 26.4).

Everything is hermetic: a temporary SQLite database, a temporary MEDIA_DIR,
real tiny audio files on disk, and a fixed UTC ``now``. No network, no real
audio, no secrets. Each Hypothesis example builds a brand-new in-memory-style
temp database so no row, file, or flag state leaks between examples.
"""

from __future__ import annotations

import tempfile
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from hypothesis import given, settings as hyp_settings
from hypothesis import strategies as st

from hub import db, scheduler
from hub.config import Settings

# A fixed UTC "now" that the cleanup sweep reasons from. Every age below is
# expressed relative to this instant.
NOW = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)

# The two retention windows under test, mirroring scheduler.CHECKIN_RETENTION
# and scheduler.VOICE_RETENTION (privacy.md "What we keep").
CHECKIN_DAYS = 30
VOICE_DAYS = 7


# ---------------------------------------------------------------------------
# Hermetic Settings + temp DB/media helpers
# ---------------------------------------------------------------------------


def _settings(media_dir: Path, db_path: Path) -> Settings:
    """A fully populated, hermetic Settings pointing at the temp dirs.

    ``cleanup`` and ``_midnight_reset`` only read ``now`` and the connection,
    but both take a Settings for signature uniformity, so a complete value is
    supplied with no real secrets.
    """
    return Settings(
        radio_token=None,
        station_token=None,
        telegram_bot_token="unused",
        public_base_url="http://localhost",
        language="cantonese",
        programme_time=time(8, 0),
        news_rss_url=None,
        invite_family="x",
        invite_neighbour="y",
        invite_care="z",
        aws_region="ap-southeast-1",
        media_dir=media_dir,
        db_path=db_path,
        scam_alerts_path=Path("/tmp/alerts.json"),
        family_default_time=time(8, 0),
    )


def _fresh_db() -> tuple[object, Settings, Path]:
    """Build an isolated DB + MEDIA_DIR for one Hypothesis example.

    Hypothesis runs many examples per test and does not reset function-scoped
    pytest fixtures between them, so a fixture-provided ``tmp_path`` would leak
    rows and files across examples. Allocating a brand-new temp directory per
    example keeps each one fully isolated with no shared state.
    """
    root = Path(tempfile.mkdtemp(prefix="hub-retention-"))
    media_dir = root / "media"
    (media_dir / "programmes").mkdir(parents=True)
    (media_dir / "talkback").mkdir(parents=True)
    db_path = root / "hub.db"
    conn = db.init(db_path)
    return conn, _settings(media_dir, db_path), media_dir


def _touch(path: Path) -> str:
    """Create a tiny real on-disk audio file and return its path string."""
    path.write_bytes(b"audio-bytes")
    return str(path)


# A generator of day-offsets that clusters around the retention boundaries so
# each example lands just inside or just outside a window, not only far away.
def _ages_around(boundary: int) -> st.SearchStrategy[int]:
    """Day-ages spanning both sides of ``boundary`` (strict "older than")."""
    return st.integers(min_value=0, max_value=boundary * 2 + 10)


# ---------------------------------------------------------------------------
# Property 27: Check-in 30-day retention
# Validates: Requirements 24.1
# ---------------------------------------------------------------------------


@hyp_settings(max_examples=120, deadline=None)
@given(age_days=_ages_around(CHECKIN_DAYS))
def test_property_27_checkin_30_day_retention(age_days: int) -> None:
    """Feature: hub, Property 27.

    A check-in strictly older than 30 days is deleted; one within 30 days is
    kept. "Older than" is strict, so a check-in exactly at the cutoff survives.
    """
    conn, cfg, _media = _fresh_db()
    ts = NOW - timedelta(days=age_days)
    cid = db.insert_checkin(conn, ts, "radio")

    deleted = scheduler.cleanup(conn, cfg, NOW)

    remaining = {r["id"] for r in conn.execute("SELECT id FROM checkins").fetchall()}
    should_delete = age_days > CHECKIN_DAYS
    if should_delete:
        assert cid not in remaining
        assert deleted == 1
    else:
        assert cid in remaining
        assert deleted == 0


@hyp_settings(max_examples=60, deadline=None)
@given(
    old_count=st.integers(min_value=0, max_value=5),
    recent_count=st.integers(min_value=0, max_value=5),
)
def test_property_27_mixed_ages_delete_only_the_old(
    old_count: int, recent_count: int
) -> None:
    """Feature: hub, Property 27.

    With a mix of old and recent check-ins, cleanup removes exactly the old set
    (>30 days) and leaves every recent one (<=30 days) intact.
    """
    conn, cfg, _media = _fresh_db()
    for _ in range(old_count):
        db.insert_checkin(conn, NOW - timedelta(days=CHECKIN_DAYS + 5), "radio")
    recent_ids = {
        db.insert_checkin(conn, NOW - timedelta(days=CHECKIN_DAYS - 1), "radio")
        for _ in range(recent_count)
    }

    deleted = scheduler.cleanup(conn, cfg, NOW)

    remaining = {r["id"] for r in conn.execute("SELECT id FROM checkins").fetchall()}
    assert deleted == old_count
    assert remaining == recent_ids


# ---------------------------------------------------------------------------
# Property 28: Voice-note retention from playback or delivery
# Validates: Requirements 7.4, 24.2, 24.3
# ---------------------------------------------------------------------------


@hyp_settings(max_examples=120, deadline=None)
@given(
    played=st.booleans(),
    age_days=_ages_around(VOICE_DAYS),
)
def test_property_28_family_voice_retention_from_playback(
    played: bool, age_days: int
) -> None:
    """Feature: hub, Property 28.

    A family voice note's 7-day clock starts at ``played_at``. When played and
    strictly older than 7 days, both the row and its on-disk file are deleted.
    When played within 7 days it survives. When never played (``played_at``
    NULL) it is never deleted by age — the clock has not started — regardless of
    how old the note itself is.
    """
    conn, cfg, media_dir = _fresh_db()
    audio = _touch(media_dir / "programmes" / "fam.m4a")
    mid = db.store_family_message(
        conn, "fam-1", "voice", NOW - timedelta(days=age_days + 10), media_path=audio
    )
    if played:
        db.mark_family_message_played(conn, mid, NOW - timedelta(days=age_days))

    deleted = scheduler.cleanup(conn, cfg, NOW)

    rows = conn.execute("SELECT id FROM family_messages").fetchall()
    file_exists = Path(audio).exists()
    should_delete = played and age_days > VOICE_DAYS
    if should_delete:
        assert deleted == 1
        assert rows == []
        assert not file_exists
    else:
        assert deleted == 0
        assert len(rows) == 1
        assert file_exists


@hyp_settings(max_examples=120, deadline=None)
@given(
    delivered=st.booleans(),
    age_days=_ages_around(VOICE_DAYS),
)
def test_property_28_talkback_retention_from_delivery(
    delivered: bool, age_days: int
) -> None:
    """Feature: hub, Property 28.

    A talk-back's 7-day clock starts at ``delivered_at``. When delivered and
    strictly older than 7 days, both the row and its on-disk file are deleted.
    When delivered within 7 days it survives. When never delivered
    (``delivered_at`` NULL) it is never deleted by age, however old the note is.
    """
    conn, cfg, media_dir = _fresh_db()
    audio = _touch(media_dir / "talkback" / "tb.m4a")
    tid = db.store_talkback(conn, audio, 1200, NOW - timedelta(days=age_days + 10))
    if delivered:
        db.mark_talkback_delivered(conn, tid, NOW - timedelta(days=age_days))

    deleted = scheduler.cleanup(conn, cfg, NOW)

    rows = conn.execute("SELECT id FROM talkbacks").fetchall()
    file_exists = Path(audio).exists()
    should_delete = delivered and age_days > VOICE_DAYS
    if should_delete:
        assert deleted == 1
        assert rows == []
        assert not file_exists
    else:
        assert deleted == 0
        assert len(rows) == 1
        assert file_exists


# ---------------------------------------------------------------------------
# Property 33: SGT-midnight reset clears both daily flags
# Validates: Requirements 26.4
# ---------------------------------------------------------------------------


@hyp_settings(max_examples=60, deadline=None)
@given(
    today_checked_in=st.booleans(),
    ladder_done_today=st.booleans(),
    paused=st.booleans(),
    offline_notified=st.booleans(),
)
def test_property_33_midnight_reset_clears_both_daily_flags(
    today_checked_in: bool,
    ladder_done_today: bool,
    paused: bool,
    offline_notified: bool,
) -> None:
    """Feature: hub, Property 33.

    From any prior flag state, the 00:00-SGT reset job sets both daily flags
    (``today_checked_in`` and ``ladder_done_today``) false so a new SGT day
    starts fresh. The non-daily flags ``paused`` and ``offline_notified`` carry
    across the day boundary and must be left untouched by the reset.
    """
    conn, cfg, _media = _fresh_db()
    db.set_flag(conn, "today_checked_in", today_checked_in)
    db.set_flag(conn, "ladder_done_today", ladder_done_today)
    db.set_flag(conn, "paused", paused)
    db.set_flag(conn, "offline_notified", offline_notified)

    # Invoke the exact function the registered midnight-reset job calls.
    scheduler._midnight_reset(conn, cfg)

    flags = db.get_flags(conn)
    assert flags["today_checked_in"] is False
    assert flags["ladder_done_today"] is False
    # The reset is scoped to the two daily flags; the others are preserved.
    assert flags["paused"] is paused
    assert flags["offline_notified"] is offline_notified
