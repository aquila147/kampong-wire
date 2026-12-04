"""Example tests for the radio API: programme shape, 404, and the Bearer guard.

These are smoke-level example tests for task 6.1 (the shared router + auth guard
and ``GET /api/programme``). The numbered property tests for the programme shape,
one-notice-per-day, and the Bearer guard land in task 6.5; these simply confirm
the three behaviours this task introduces are wired correctly.

Each test builds a tiny FastAPI app that mounts the radio router and overrides
the ``get_settings`` / ``get_db`` dependencies with a temp-database connection
and a settings instance, so no real environment, network, or secret is touched.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from hub import db, watcher
from hub.config import Settings
from hub.radio_api import get_db, get_settings, router


def _settings(tmp_path: Path, *, radio_token: str | None = None) -> Settings:
    """A fully-populated Settings for the API, overriding only what we assert."""
    return Settings(
        radio_token=radio_token,
        station_token=None,
        telegram_bot_token="test-telegram-token",
        public_base_url="https://hub.example",
        language="cantonese",
        programme_time=datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc).timetz(),
        news_rss_url=None,
        invite_family="fam",
        invite_neighbour="nbr",
        invite_care="care",
        aws_region="ap-southeast-1",
        media_dir=tmp_path / "media",
        db_path=tmp_path / "hub.db",
        scam_alerts_path=tmp_path / "alerts.json",
        family_default_time=datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc).timetz(),
    )


def _open_conn(tmp_path: Path) -> sqlite3.Connection:
    """Open an initialised SQLite connection usable across threads.

    The FastAPI TestClient runs the endpoint on an anyio worker thread, so the
    connection the app uses must allow cross-thread access
    (``check_same_thread=False``). This is a test-harness concern only; the
    production connection strategy is decided during app wiring (task 12.3).
    """
    db.init(tmp_path / "hub.db")  # create schema + seed the flags row
    conn = sqlite3.connect(str(tmp_path / "hub.db"), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def _make_client(tmp_path: Path, settings: Settings) -> tuple[TestClient, sqlite3.Connection]:
    """Build a FastAPI app mounting the radio router with test dependencies.

    Returns the client and the shared connection so a test can seed rows on the
    same connection the endpoint reads.
    """
    conn = _open_conn(tmp_path)

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = lambda: conn
    return TestClient(app), conn


def _insert_programme(conn: sqlite3.Connection) -> None:
    """Seed one programme row (SGT 08:00 on 2026-01-18, 95s, cantonese)."""
    # 08:00 SGT == 00:00 UTC on the same date.
    scheduled = datetime(2026, 1, 18, 0, 0, tzinfo=timezone.utc)
    created = datetime(2026, 1, 18, 0, 0, tzinfo=timezone.utc)
    db.insert_programme(
        conn,
        programme_id="2026-01-18",
        path="whatever/2026-01-18.m4a",
        scheduled_time=scheduled,
        duration=95,
        language="cantonese",
        created_at=created,
    )


def test_programme_returns_expected_shape(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    client, conn = _make_client(tmp_path, settings)
    _insert_programme(conn)

    resp = client.get("/api/programme")

    assert resp.status_code == 200
    assert resp.json() == {
        "id": "2026-01-18",
        "scheduledTime": "08:00:00+08:00",
        "audioUrl": "https://hub.example/media/programmes/2026-01-18.m4a",
        "metadata": {"duration": 95, "language": "cantonese"},
    }


def test_programme_404_when_none_exists(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    client, _conn = _make_client(tmp_path, settings)

    resp = client.get("/api/programme")

    assert resp.status_code == 404


def test_bearer_guard_open_when_token_unset(tmp_path: Path) -> None:
    settings = _settings(tmp_path, radio_token=None)
    client, conn = _make_client(tmp_path, settings)
    _insert_programme(conn)

    # No Authorization header, yet the request is accepted (Requirement 5.3).
    resp = client.get("/api/programme")
    assert resp.status_code == 200


def test_bearer_guard_rejects_missing_token(tmp_path: Path) -> None:
    settings = _settings(tmp_path, radio_token="s3cret")
    client, conn = _make_client(tmp_path, settings)
    _insert_programme(conn)

    resp = client.get("/api/programme")
    assert resp.status_code == 401


def test_bearer_guard_rejects_wrong_token(tmp_path: Path) -> None:
    settings = _settings(tmp_path, radio_token="s3cret")
    client, conn = _make_client(tmp_path, settings)
    _insert_programme(conn)

    resp = client.get(
        "/api/programme", headers={"Authorization": "Bearer nope"}
    )
    assert resp.status_code == 401


def test_bearer_guard_accepts_matching_token(tmp_path: Path) -> None:
    settings = _settings(tmp_path, radio_token="s3cret")
    client, conn = _make_client(tmp_path, settings)
    _insert_programme(conn)

    resp = client.get(
        "/api/programme", headers={"Authorization": "Bearer s3cret"}
    )
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# POST /api/checkin and POST /api/heartbeat (task 6.2)
# ---------------------------------------------------------------------------
#
# These are TestClient sanity checks for the two new endpoints: they confirm a
# check-in is stored and triggers exactly one family notice on the first
# check-in of the SGT day (and none on a later one), that a bad timestamp is
# rejected with 400 before core, and that a heartbeat clears an outstanding
# offline notice with a single back-online notice. The numbered property tests
# (one-notice-per-day, Bearer guard) land in task 6.5.


class _SendSpy:
    """Records every ``(kind, [internal_id, ...])`` sent through the hook."""

    def __init__(self) -> None:
        self.sends: list[tuple[str, list[str]]] = []

    def hook(self, kind: str, recipients) -> None:
        self.sends.append((kind, [c.internal_id for c in recipients]))

    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.sends]


def _install_spy() -> _SendSpy:
    """Install a send spy on the watcher and return it (caller restores)."""
    spy = _SendSpy()
    watcher.set_send_hook(spy.hook)
    return spy


def _seed_family(conn: sqlite3.Connection) -> None:
    """Add two consented family members so notices have recipients."""
    consent_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for internal_id in ("fam-a", "fam-b"):
        db.upsert_contact(
            conn,
            internal_id=internal_id,
            role="family",
            telegram_chat_id=f"chat-{internal_id}",
            consent=True,
            consent_at=consent_at,
        )


def test_checkin_stores_and_notifies_family_once_per_day(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    client, conn = _make_client(tmp_path, settings)
    _seed_family(conn)
    # Radio online (fresh heartbeat) so the immediate evaluation is a clean
    # no-op and we observe only the check-in notice.
    db.insert_heartbeat(conn, datetime(2026, 1, 18, 0, 10, tzinfo=timezone.utc))
    spy = _install_spy()
    try:
        # First check-in of the SGT day -> one "checkin" notice to all family.
        resp = client.post(
            "/api/checkin",
            json={"timestamp": "2026-01-18T08:12:00+08:00", "deviceId": "radio-1"},
        )
        assert resp.status_code == 200
        assert resp.json()["firstOfDay"] is True
        assert spy.sends == [("checkin", ["fam-a", "fam-b"])]
        assert db.get_flag(conn, "today_checked_in") is True
        assert len(db.read_checkins(conn)) == 1

        # A later check-in the same SGT day sends no extra message. Keep the
        # radio online with a fresh heartbeat so the immediate evaluation stays
        # a no-op and we isolate the "no second notice" behaviour.
        db.insert_heartbeat(conn, datetime(2026, 1, 18, 0, 55, tzinfo=timezone.utc))
        spy.sends.clear()
        resp2 = client.post(
            "/api/checkin",
            json={"timestamp": "2026-01-18T09:00:00+08:00", "deviceId": "radio-1"},
        )
        assert resp2.status_code == 200
        assert resp2.json()["firstOfDay"] is False
        assert spy.sends == []
        assert len(db.read_checkins(conn)) == 2
    finally:
        watcher.set_send_hook(None)


def test_checkin_rejects_unparseable_timestamp(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    client, conn = _make_client(tmp_path, settings)
    _seed_family(conn)
    spy = _install_spy()
    try:
        # A naive timestamp (no offset) is rejected with 400 before core, and
        # nothing is stored or sent.
        resp = client.post(
            "/api/checkin",
            json={"timestamp": "not-a-time", "deviceId": "radio-1"},
        )
        assert resp.status_code == 400
        assert db.read_checkins(conn) == []
        assert spy.sends == []
    finally:
        watcher.set_send_hook(None)


def test_heartbeat_stored_and_back_online_notice_once(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    client, conn = _make_client(tmp_path, settings)
    _seed_family(conn)
    spy = _install_spy()
    try:
        # An offline notice is outstanding.
        db.set_flag(conn, "offline_notified", True)

        resp = client.post(
            "/api/heartbeat",
            json={"timestamp": "2026-01-18T08:30:00+08:00", "deviceId": "radio-1"},
        )
        assert resp.status_code == 200
        assert resp.json()["backOnline"] is True
        assert spy.kinds() == ["back_online"]
        assert db.get_flag(conn, "offline_notified") is False
        assert db.last_heartbeat(conn) is not None

        # A second heartbeat with the flag already clear sends nothing.
        spy.sends.clear()
        resp2 = client.post(
            "/api/heartbeat",
            json={"timestamp": "2026-01-18T08:35:00+08:00", "deviceId": "radio-1"},
        )
        assert resp2.status_code == 200
        assert resp2.json()["backOnline"] is False
        assert spy.sends == []
    finally:
        watcher.set_send_hook(None)


def test_heartbeat_rejects_unparseable_timestamp(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    client, conn = _make_client(tmp_path, settings)
    resp = client.post(
        "/api/heartbeat",
        json={"timestamp": "", "deviceId": "radio-1"},
    )
    assert resp.status_code == 400
    assert db.last_heartbeat(conn) is None


# ---------------------------------------------------------------------------
# POST /api/talkback (task 6.3)
# ---------------------------------------------------------------------------
#
# TestClient sanity checks for the talk-back endpoint. ``hub/media.py`` and the
# real Telegram voice send do not exist yet, so both go through the module-level
# hooks: the test installs a fake converter (so no ffmpeg runs) and a send spy
# (so nothing leaves the process). The numbered property test that talk-back
# counts as a check-in lands in task 6.4; these confirm the pipeline is wired.

from hub import radio_api  # noqa: E402  (grouped with the talk-back tests)


class _VoiceSendSpy:
    """Records every family voice send as ``(ogg_path, [internal_id, ...])``."""

    def __init__(self) -> None:
        self.sends: list[tuple[str, list[str]]] = []

    def hook(self, conn, ogg_path, recipients) -> None:
        self.sends.append((str(ogg_path), [c.internal_id for c in recipients]))


def _install_talkback_hooks(converted_name: str = "converted.ogg"):
    """Install a fake converter + voice send spy; return ``(convert_calls, spy)``.

    The fake converter records the input M4A path it was handed and returns a
    sibling ``.ogg`` path (without touching ffmpeg). The caller restores both
    hooks with ``radio_api.set_convert_hook(None)`` / ``set_send_voice_hook(None)``.
    """
    convert_calls: list[str] = []

    def fake_convert(m4a_path: Path) -> Path:
        convert_calls.append(str(m4a_path))
        return Path(m4a_path).with_name(converted_name)

    spy = _VoiceSendSpy()
    radio_api.set_convert_hook(fake_convert)
    radio_api.set_send_voice_hook(spy.hook)
    return convert_calls, spy


def _post_talkback(client: TestClient, *, timestamp: str, duration: int = 3200):
    """POST a tiny multipart talk-back upload and return the response."""
    return client.post(
        "/api/talkback",
        files={"audio": ("talkback.m4a", b"fake-m4a-bytes", "audio/mp4")},
        data={"timestamp": timestamp, "deviceId": "radio-1", "duration": str(duration)},
    )


def test_talkback_stores_path_counts_as_checkin_and_delivers(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    (settings.media_dir / "talkback").mkdir(parents=True, exist_ok=True)
    client, conn = _make_client(tmp_path, settings)
    _seed_family(conn)
    # Radio online so the immediate evaluation is a clean no-op.
    db.insert_heartbeat(conn, datetime(2026, 1, 18, 0, 10, tzinfo=timezone.utc))

    send_spy = _install_spy()  # the check-in notice path (watcher send hook)
    convert_calls, voice_spy = _install_talkback_hooks()
    try:
        resp = _post_talkback(
            client, timestamp="2026-01-18T08:12:00+08:00", duration=3200
        )

        assert resp.status_code == 200
        body = resp.json()
        assert body["firstOfDay"] is True
        assert body["delivered"] is True

        # Counts as exactly one check-in at the upload instant (Requirement 4.3).
        checkins = db.read_checkins(conn)
        assert len(checkins) == 1
        assert checkins[0] == datetime(2026, 1, 18, 0, 12, tzinfo=timezone.utc)
        assert db.get_flag(conn, "today_checked_in") is True

        # First talk-back of the day sends the same single family check-in notice.
        assert send_spy.sends == [("checkin", ["fam-a", "fam-b"])]

        # Stored as a path only, with duration in ms, and the file was written.
        row = conn.execute("SELECT * FROM talkbacks").fetchone()
        assert row["duration_ms"] == 3200
        stored_path = Path(row["media_path"])
        assert stored_path.parent == settings.media_dir / "talkback"
        assert stored_path.suffix == ".m4a"
        assert stored_path.read_bytes() == b"fake-m4a-bytes"
        assert row["delivered_at"] is not None  # set after the send

        # The M4A was converted and the OGG sent to all consented family.
        assert convert_calls == [str(stored_path)]
        assert voice_spy.sends == [
            (str(stored_path.with_name("converted.ogg")), ["fam-a", "fam-b"])
        ]
    finally:
        watcher.set_send_hook(None)
        radio_api.set_convert_hook(None)
        radio_api.set_send_voice_hook(None)


def test_talkback_rejects_unparseable_timestamp(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    (settings.media_dir / "talkback").mkdir(parents=True, exist_ok=True)
    client, conn = _make_client(tmp_path, settings)
    _seed_family(conn)
    convert_calls, voice_spy = _install_talkback_hooks()
    try:
        resp = _post_talkback(client, timestamp="not-a-time")
        assert resp.status_code == 400
        # Nothing stored, no conversion, no send.
        assert db.read_checkins(conn) == []
        assert conn.execute("SELECT COUNT(*) FROM talkbacks").fetchone()[0] == 0
        assert convert_calls == []
        assert voice_spy.sends == []
    finally:
        radio_api.set_convert_hook(None)
        radio_api.set_send_voice_hook(None)


def test_talkback_survives_delivery_failure(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    (settings.media_dir / "talkback").mkdir(parents=True, exist_ok=True)
    client, conn = _make_client(tmp_path, settings)
    _seed_family(conn)
    db.insert_heartbeat(conn, datetime(2026, 1, 18, 0, 10, tzinfo=timezone.utc))

    def boom(m4a_path: Path) -> Path:
        raise RuntimeError("ffmpeg not available")

    radio_api.set_convert_hook(boom)
    try:
        resp = _post_talkback(client, timestamp="2026-01-18T08:12:00+08:00")
        assert resp.status_code == 200
        assert resp.json()["delivered"] is False
        # The check-in and stored reply are durable; only delivered_at is unset.
        assert len(db.read_checkins(conn)) == 1
        row = conn.execute("SELECT * FROM talkbacks").fetchone()
        assert row is not None
        assert row["delivered_at"] is None
    finally:
        radio_api.set_convert_hook(None)
