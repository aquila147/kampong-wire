"""Unit tests for the retention cleanup job (task 12.2).

**Feature: hub, task 12.2** — light unit coverage for ``scheduler.cleanup``.

These assert the three retention rules from the design's "Retention cleanup
queries (daily)" plus the never-delete-unplayed rule, each with a concrete
example at either side of the boundary:

1. check-ins older than 30 days are deleted; younger ones kept,
2. played family voice notes older than 7 days are deleted (file + row);
   fresher ones kept,
3. delivered talk-backs older than 7 days are deleted (file + row); fresher
   ones kept, and
4. an unplayed family voice note is NEVER deleted by age.

The REQUIRED property tests (Property 27 / 28) that sweep the whole input space
live in task 12.4; these examples are the readable companions.

Everything is hermetic: a temp SQLite db, a temp MEDIA_DIR, and a fixed UTC
``now``. No network, no real audio.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from hub import db, scheduler
from hub.config import Settings


NOW = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)


def _settings(media_dir: Path, db_path: Path) -> Settings:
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


def _touch(path: Path) -> str:
    """Create a tiny on-disk file and return its path string."""
    path.write_bytes(b"audio")
    return str(path)


# ---------------------------------------------------------------------------
# Rule 1: check-in 30-day retention (Requirement 24.1)
# ---------------------------------------------------------------------------

def test_checkins_older_than_30_days_are_deleted_others_kept(
    db_path: Path, media_dir: Path
) -> None:
    conn = db.init(db_path)
    old = db.insert_checkin(conn, NOW - timedelta(days=31), "radio")
    recent = db.insert_checkin(conn, NOW - timedelta(days=29), "radio")

    deleted = scheduler.cleanup(conn, _settings(media_dir, db_path), NOW)

    remaining = {r["id"] for r in conn.execute("SELECT id FROM checkins").fetchall()}
    assert old not in remaining
    assert recent in remaining
    assert deleted == 1


def test_checkin_exactly_30_days_old_is_kept(db_path: Path, media_dir: Path) -> None:
    # "older than 30 days" is strict: a check-in exactly at the cutoff stays.
    conn = db.init(db_path)
    db.insert_checkin(conn, NOW - timedelta(days=30), "radio")

    deleted = scheduler.cleanup(conn, _settings(media_dir, db_path), NOW)

    assert deleted == 0
    assert len(conn.execute("SELECT id FROM checkins").fetchall()) == 1


# ---------------------------------------------------------------------------
# Rule 2: family voice-note retention from playback (Requirements 24.2, 7.4)
# ---------------------------------------------------------------------------

def test_played_family_voice_older_than_7_days_deleted_with_file(
    db_path: Path, media_dir: Path
) -> None:
    conn = db.init(db_path)
    audio = _touch(media_dir / "programmes" / "fam.m4a")
    mid = db.store_family_message(
        conn, "fam-1", "voice", NOW - timedelta(days=20), media_path=audio
    )
    db.mark_family_message_played(conn, mid, NOW - timedelta(days=8))

    deleted = scheduler.cleanup(conn, _settings(media_dir, db_path), NOW)

    assert deleted == 1
    assert conn.execute("SELECT id FROM family_messages").fetchall() == []
    assert not Path(audio).exists()


def test_played_family_voice_within_7_days_is_kept(
    db_path: Path, media_dir: Path
) -> None:
    conn = db.init(db_path)
    audio = _touch(media_dir / "programmes" / "fam.m4a")
    mid = db.store_family_message(
        conn, "fam-1", "voice", NOW - timedelta(days=10), media_path=audio
    )
    db.mark_family_message_played(conn, mid, NOW - timedelta(days=6))

    deleted = scheduler.cleanup(conn, _settings(media_dir, db_path), NOW)

    assert deleted == 0
    assert len(conn.execute("SELECT id FROM family_messages").fetchall()) == 1
    assert Path(audio).exists()


# ---------------------------------------------------------------------------
# Rule: unplayed family voice notes are NEVER deleted by age (Requirement 24.3)
# ---------------------------------------------------------------------------

def test_unplayed_family_voice_never_deleted_by_age(
    db_path: Path, media_dir: Path
) -> None:
    conn = db.init(db_path)
    audio = _touch(media_dir / "programmes" / "fam.m4a")
    # Created long ago but never played -> clock has not started.
    db.store_family_message(
        conn, "fam-1", "voice", NOW - timedelta(days=400), media_path=audio
    )

    deleted = scheduler.cleanup(conn, _settings(media_dir, db_path), NOW)

    assert deleted == 0
    assert len(conn.execute("SELECT id FROM family_messages").fetchall()) == 1
    assert Path(audio).exists()


# ---------------------------------------------------------------------------
# Rule 3: talk-back retention from delivery (Requirement 24.2)
# ---------------------------------------------------------------------------

def test_delivered_talkback_older_than_7_days_deleted_with_file(
    db_path: Path, media_dir: Path
) -> None:
    conn = db.init(db_path)
    audio = _touch(media_dir / "talkback" / "tb.m4a")
    tid = db.store_talkback(conn, audio, 1200, NOW - timedelta(days=20))
    db.mark_talkback_delivered(conn, tid, NOW - timedelta(days=8))

    deleted = scheduler.cleanup(conn, _settings(media_dir, db_path), NOW)

    assert deleted == 1
    assert conn.execute("SELECT id FROM talkbacks").fetchall() == []
    assert not Path(audio).exists()


def test_undelivered_talkback_is_kept(db_path: Path, media_dir: Path) -> None:
    conn = db.init(db_path)
    audio = _touch(media_dir / "talkback" / "tb.m4a")
    # Old but never delivered -> clock has not started.
    db.store_talkback(conn, audio, 1200, NOW - timedelta(days=400))

    deleted = scheduler.cleanup(conn, _settings(media_dir, db_path), NOW)

    assert deleted == 0
    assert len(conn.execute("SELECT id FROM talkbacks").fetchall()) == 1
    assert Path(audio).exists()


def test_delivered_talkback_within_7_days_is_kept(
    db_path: Path, media_dir: Path
) -> None:
    conn = db.init(db_path)
    audio = _touch(media_dir / "talkback" / "tb.m4a")
    tid = db.store_talkback(conn, audio, 1200, NOW - timedelta(days=5))
    db.mark_talkback_delivered(conn, tid, NOW - timedelta(days=5))

    deleted = scheduler.cleanup(conn, _settings(media_dir, db_path), NOW)

    assert deleted == 0
    assert len(conn.execute("SELECT id FROM talkbacks").fetchall()) == 1
    assert Path(audio).exists()


# ---------------------------------------------------------------------------
# Missing file on disk must not abort the sweep
# ---------------------------------------------------------------------------

def test_missing_audio_file_is_tolerated(db_path: Path, media_dir: Path) -> None:
    conn = db.init(db_path)
    # Row points at a path that was already removed from disk.
    ghost = str(media_dir / "talkback" / "gone.m4a")
    tid = db.store_talkback(conn, ghost, 1200, NOW - timedelta(days=20))
    db.mark_talkback_delivered(conn, tid, NOW - timedelta(days=8))

    deleted = scheduler.cleanup(conn, _settings(media_dir, db_path), NOW)

    assert deleted == 1
    assert conn.execute("SELECT id FROM talkbacks").fetchall() == []
