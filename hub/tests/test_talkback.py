"""REQUIRED safety test — Feature: hub, Property 19: Talk-back counts as a check-in.

A talk-back upload is not just a voice note to family: it is *also* Ah Ma's
check-in for the day (safety.md "Check-in"). If that equivalence ever broke, a
senior who replied with her voice but never tapped the radio would be treated as
"missed" and the ladder would wrongly fire. This test guards that meaning.

**Property 19: Talk-back counts as a check-in** — _Validates: Requirements 4.3, 2.4_

The property asserted here is twofold, straight from task 6.4:

1. A talk-back records **exactly one** check-in, stored at the *upload instant*
   with ``source='talkback'`` (Requirement 4.3).
2. The **first** talk-back of an SGT day triggers the **same single** family
   check-in notification that ``POST /api/checkin`` sends, and a **later**
   talk-back the same SGT day triggers **none** (Requirement 2.4) — i.e. the
   talk-back path and the plain check-in path are the same one-notice-per-day
   notification.

Everything is driven through the real ``POST /api/talkback`` endpoint on
``hub/radio_api.py`` via a FastAPI ``TestClient``. ``hub/media.py`` and the real
Telegram voice send do not exist on this path yet, so the test installs:

- a fake M4A->OGG converter (``radio_api.set_convert_hook``) so no ffmpeg runs,
- a voice-send spy (``radio_api.set_send_voice_hook``) so no audio leaves, and
- a watcher send spy (``watcher.set_send_hook``) so the *check-in notification*
  (the thing Property 19 is about) is captured on the same channel ``/checkin``
  uses.

A fresh heartbeat is seeded just before each upload so the immediate
``watcher.run`` is a clean no-op (radio online, before window end): the only
send we observe is the check-in notice itself, never a stray ``RADIO_OFFLINE``
or ``START_LADDER``.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from hypothesis import given, settings as hyp_settings
from hypothesis import strategies as st

from hub import db, radio_api, watcher
from hub.config import Settings
from hub.radio_api import get_db, get_settings, router
from hub.timeutil import sgt_day

# Singapore time, for building offset-aware upload timestamps the radio sends.
_SGT = timezone(timedelta(hours=8))

# The family roster used throughout: two consented members. The check-in notice
# goes to exactly this set, so the expected notification is unambiguous.
_FAMILY_IDS = ["fam-a", "fam-b"]


# ---------------------------------------------------------------------------
# Harness (mirrors hub/tests/test_radio_api.py so conventions match)
# ---------------------------------------------------------------------------


def _settings(tmp_path: Path) -> Settings:
    """A fully-populated Settings pointing at temp paths; no token, no network."""
    programme_time = datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc).timetz()
    return Settings(
        radio_token=None,
        station_token=None,
        telegram_bot_token="test-telegram-token",
        public_base_url="https://hub.example",
        language="cantonese",
        programme_time=programme_time,
        news_rss_url=None,
        invite_family="fam",
        invite_neighbour="nbr",
        invite_care="care",
        aws_region="ap-southeast-1",
        media_dir=tmp_path / "media",
        db_path=tmp_path / "hub.db",
        scam_alerts_path=tmp_path / "alerts.json",
        # Default window centre 08:00 SGT -> window 06:30..09:30 SGT.
        family_default_time=programme_time,
    )


def _open_conn(tmp_path: Path) -> sqlite3.Connection:
    """Initialise the schema and return a cross-thread connection.

    The TestClient runs the endpoint on a worker thread, so the connection must
    allow cross-thread access (``check_same_thread=False``) — a test-harness
    concern only.
    """
    db.init(tmp_path / "hub.db")
    conn = sqlite3.connect(str(tmp_path / "hub.db"), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def _seed_family(conn: sqlite3.Connection) -> None:
    """Add the two consented family members (the check-in notice recipients)."""
    consent_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for internal_id in _FAMILY_IDS:
        db.upsert_contact(
            conn,
            internal_id=internal_id,
            role="family",
            telegram_chat_id=f"chat-{internal_id}",
            consent=True,
            consent_at=consent_at,
        )


def _make_client(tmp_path: Path) -> tuple[TestClient, sqlite3.Connection, Settings]:
    """Build an app mounting the radio router with a seeded family roster."""
    settings = _settings(tmp_path)
    (settings.media_dir / "talkback").mkdir(parents=True, exist_ok=True)
    conn = _open_conn(tmp_path)
    _seed_family(conn)

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = lambda: conn
    return TestClient(app), conn, settings


class _SendSpy:
    """Records every ``(kind, [internal_id, ...])`` sent on the watcher hook.

    This is the exact channel ``POST /api/checkin`` uses for the first-of-day
    notice, so a ``("checkin", family)`` entry here is proof the talk-back took
    the same notification path.
    """

    def __init__(self) -> None:
        self.sends: list[tuple[str, list[str]]] = []

    def hook(self, kind: str, recipients) -> None:
        self.sends.append((kind, [c.internal_id for c in recipients]))


def _install_fake_delivery():
    """Install a fake converter + voice-send spy so no ffmpeg/Telegram runs.

    Returns the voice spy; the caller restores the hooks in a ``finally``.
    """
    def fake_convert(m4a_path: Path) -> Path:
        return Path(m4a_path).with_suffix(".ogg")

    voice_calls: list[tuple[str, list[str]]] = []

    def fake_voice_send(conn, ogg_path, recipients) -> None:
        voice_calls.append((str(ogg_path), [c.internal_id for c in recipients]))

    radio_api.set_convert_hook(fake_convert)
    radio_api.set_send_voice_hook(fake_voice_send)
    return voice_calls


def _restore_hooks() -> None:
    watcher.set_send_hook(None)
    radio_api.set_convert_hook(None)
    radio_api.set_send_voice_hook(None)


def _fresh_heartbeat(conn: sqlite3.Connection, moment: datetime) -> None:
    """Seed a heartbeat a minute before ``moment`` so the radio reads online.

    Keeps the immediate ``watcher.run`` a no-op (not offline, before window
    end), so the only send the spy sees is the check-in notice under test.
    """
    db.insert_heartbeat(conn, moment - timedelta(minutes=1))


def _post_talkback(client: TestClient, *, timestamp: str, duration: int = 3200):
    """POST a tiny multipart talk-back upload and return the response."""
    return client.post(
        "/api/talkback",
        files={"audio": ("talkback.m4a", b"fake-m4a-bytes", "audio/mp4")},
        data={
            "timestamp": timestamp,
            "deviceId": "radio-1",
            "duration": str(duration),
        },
    )


# ---------------------------------------------------------------------------
# Example test: the two halves of Property 19, stated plainly
# ---------------------------------------------------------------------------


def test_first_talkback_is_one_checkin_and_one_notice(tmp_path: Path) -> None:
    """A single talk-back = exactly one check-in at the upload instant + one notice."""
    client, conn, _settings_obj = _make_client(tmp_path)
    spy = _SendSpy()
    watcher.set_send_hook(spy.hook)
    _install_fake_delivery()
    try:
        upload_sgt = datetime(2026, 1, 18, 8, 12, tzinfo=_SGT)
        _fresh_heartbeat(conn, upload_sgt.astimezone(timezone.utc))

        resp = _post_talkback(client, timestamp=upload_sgt.isoformat())
        assert resp.status_code == 200
        assert resp.json()["firstOfDay"] is True

        # Exactly one check-in, stored at the upload instant, source='talkback'.
        checkins = db.read_checkins(conn)
        assert len(checkins) == 1
        assert checkins[0] == upload_sgt.astimezone(timezone.utc)
        row = conn.execute("SELECT source FROM checkins").fetchone()
        assert row["source"] == "talkback"

        # Exactly one family check-in notification — the same one /checkin sends.
        assert spy.sends == [("checkin", _FAMILY_IDS)]
    finally:
        _restore_hooks()


def test_second_talkback_same_day_sends_no_further_notice(tmp_path: Path) -> None:
    """The talk-back path obeys one-notice-per-SGT-day, like /api/checkin."""
    client, conn, _settings_obj = _make_client(tmp_path)
    spy = _SendSpy()
    watcher.set_send_hook(spy.hook)
    _install_fake_delivery()
    try:
        first_sgt = datetime(2026, 1, 18, 8, 12, tzinfo=_SGT)
        _fresh_heartbeat(conn, first_sgt.astimezone(timezone.utc))
        assert _post_talkback(client, timestamp=first_sgt.isoformat()).json()[
            "firstOfDay"
        ] is True
        assert spy.sends == [("checkin", _FAMILY_IDS)]

        # A second talk-back later the same SGT day: still a check-in, no notice.
        spy.sends.clear()
        second_sgt = datetime(2026, 1, 18, 9, 5, tzinfo=_SGT)
        _fresh_heartbeat(conn, second_sgt.astimezone(timezone.utc))
        resp2 = _post_talkback(client, timestamp=second_sgt.isoformat())
        assert resp2.json()["firstOfDay"] is False
        assert spy.sends == []

        # Two check-ins stored; both are talk-back check-ins at their instants.
        checkins = db.read_checkins(conn)
        assert len(checkins) == 2
        assert all(sgt_day(ci) == first_sgt.date() for ci in checkins)
    finally:
        _restore_hooks()


# ---------------------------------------------------------------------------
# Property-based test: the equivalence holds across many upload instants
# ---------------------------------------------------------------------------
#
# Hypothesis adds value here by varying *when* the first talk-back of the day
# arrives and by how long the second one follows. The property must hold for
# every morning instant: the first upload is always one talk-back check-in at
# its own instant and exactly one "checkin" notice; the second the same SGT day
# is a check-in with no further notice. Instants are confined to the morning so
# a fresh heartbeat keeps the radio online and the immediate evaluation a no-op,
# isolating the check-in-meaning property from the ladder's timing rules.


# Minutes past SGT midnight for the first upload. Kept inside 05:00..11:59 so a
# fresh heartbeat leaves the radio online and the tick is a clean no-op.
_FIRST_MINUTE = st.integers(min_value=5 * 60, max_value=11 * 60 + 59)
# Gap (minutes) to the second upload, small enough to stay inside the same SGT day.
_GAP_MINUTES = st.integers(min_value=1, max_value=120)


@hyp_settings(max_examples=60, deadline=None)
@given(first_minute=_FIRST_MINUTE, gap=_GAP_MINUTES, duration=st.integers(1, 120_000))
def test_property_talkback_counts_as_checkin(
    tmp_path_factory: pytest.TempPathFactory,
    first_minute: int,
    gap: int,
    duration: int,
) -> None:
    """Feature: hub, Property 19 — Validates: Requirements 4.3, 2.4.

    For any morning upload instant, the first talk-back of the SGT day records
    exactly one ``source='talkback'`` check-in at that instant and triggers
    exactly one family check-in notification; a second talk-back the same SGT
    day (within the day) adds a check-in but sends no further notice.
    """
    tmp_path = tmp_path_factory.mktemp("talkback_pbt")
    client, conn, _settings_obj = _make_client(tmp_path)

    spy = _SendSpy()
    watcher.set_send_hook(spy.hook)
    _install_fake_delivery()
    try:
        day = datetime(2026, 1, 18, tzinfo=_SGT)
        first_sgt = day + timedelta(minutes=first_minute)
        first_utc = first_sgt.astimezone(timezone.utc)

        _fresh_heartbeat(conn, first_utc)
        resp = _post_talkback(
            client, timestamp=first_sgt.isoformat(), duration=duration
        )
        assert resp.status_code == 200
        assert resp.json()["firstOfDay"] is True

        # (1) Exactly one check-in, at the upload instant, with source='talkback'.
        checkins = db.read_checkins(conn)
        assert len(checkins) == 1
        assert checkins[0] == first_utc
        assert conn.execute("SELECT source FROM checkins").fetchone()["source"] == (
            "talkback"
        )

        # (2) Exactly one family check-in notification — same path as /checkin.
        assert spy.sends == [("checkin", _FAMILY_IDS)]

        # A second talk-back the same SGT day: a check-in, but no further notice.
        # Clamp the gap so the second instant stays within the same SGT day.
        max_gap = 23 * 60 + 59 - first_minute
        effective_gap = min(gap, max_gap) if max_gap >= 1 else 0
        if effective_gap >= 1:
            spy.sends.clear()
            second_sgt = first_sgt + timedelta(minutes=effective_gap)
            second_utc = second_sgt.astimezone(timezone.utc)
            assert sgt_day(second_utc) == first_sgt.date()

            _fresh_heartbeat(conn, second_utc)
            resp2 = _post_talkback(
                client, timestamp=second_sgt.isoformat(), duration=duration
            )
            assert resp2.status_code == 200
            assert resp2.json()["firstOfDay"] is False
            assert spy.sends == []

            checkins2 = db.read_checkins(conn)
            assert len(checkins2) == 2
            assert all(sgt_day(ci) == first_sgt.date() for ci in checkins2)
    finally:
        _restore_hooks()
