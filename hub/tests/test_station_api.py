"""TestClient sanity checks for the Station API (task 11.1).

These confirm the three behaviours task 11.1 introduces are wired correctly:

- the optional ``STATION_TOKEN`` Bearer guard (open when unset, 401 on
  missing/mismatch when set, accepted with the matching token),
- ``GET /api/station/state`` returns the current safety-state shape,
- ``POST /api/station/evaluate`` runs one watcher tick and returns the Action,
- ``POST /api/station/programme`` passes the supplied segments through to the
  producer (a fake build here) and returns the new programme id/shape.

The numbered guard + family-first property tests are the optional task 11.2;
these are smoke-level example tests. Each builds a tiny FastAPI app mounting the
station router and overrides ``get_settings`` / ``get_db`` with a temp database
and a settings instance, so no real environment, network, or secret is touched.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from hub import db, station_api, watcher
from hub.config import Settings
from hub.models import Segment
from hub.station_api import get_db, get_settings, router


def _settings(tmp_path: Path, *, station_token: str | None = None) -> Settings:
    """A fully-populated Settings for the API, overriding only what we assert."""
    return Settings(
        radio_token=None,
        station_token=station_token,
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

    The TestClient runs the endpoint on an anyio worker thread, so the
    connection must allow cross-thread access (``check_same_thread=False``).
    """
    db.init(tmp_path / "hub.db")
    conn = sqlite3.connect(str(tmp_path / "hub.db"), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def _make_client(tmp_path: Path, settings: Settings) -> tuple[TestClient, sqlite3.Connection]:
    """Build a FastAPI app mounting the station router with test dependencies."""
    conn = _open_conn(tmp_path)
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = lambda: conn
    return TestClient(app), conn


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


# ---------------------------------------------------------------------------
# Bearer guard
# ---------------------------------------------------------------------------

def test_station_guard_open_when_token_unset(tmp_path: Path) -> None:
    client, _conn = _make_client(tmp_path, _settings(tmp_path, station_token=None))
    resp = client.get("/api/station/state")
    assert resp.status_code == 200


def test_station_guard_rejects_missing_token(tmp_path: Path) -> None:
    client, _conn = _make_client(tmp_path, _settings(tmp_path, station_token="s3cret"))
    resp = client.get("/api/station/state")
    assert resp.status_code == 401


def test_station_guard_rejects_wrong_token(tmp_path: Path) -> None:
    client, _conn = _make_client(tmp_path, _settings(tmp_path, station_token="s3cret"))
    resp = client.get(
        "/api/station/state", headers={"Authorization": "Bearer nope"}
    )
    assert resp.status_code == 401


def test_station_guard_accepts_matching_token(tmp_path: Path) -> None:
    client, _conn = _make_client(tmp_path, _settings(tmp_path, station_token="s3cret"))
    resp = client.get(
        "/api/station/state", headers={"Authorization": "Bearer s3cret"}
    )
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# GET /api/station/state
# ---------------------------------------------------------------------------

def test_state_default_shape(tmp_path: Path) -> None:
    client, _conn = _make_client(tmp_path, _settings(tmp_path))
    resp = client.get("/api/station/state")
    assert resp.status_code == 200
    assert resp.json() == {
        "paused": False,
        "todayCheckedIn": False,
        "ladderDoneToday": False,
        "offlineNotified": False,
        "ladderLevel": 0,
        "ladderAcknowledged": False,
        "ladderResolved": False,
        "lastCheckin": None,
        "lastHeartbeat": None,
    }


def test_state_reflects_checkin_heartbeat_and_flags(tmp_path: Path) -> None:
    client, conn = _make_client(tmp_path, _settings(tmp_path))
    db.insert_checkin(conn, datetime(2026, 1, 18, 0, 12, tzinfo=timezone.utc), source="radio")
    db.insert_heartbeat(conn, datetime(2026, 1, 18, 0, 10, tzinfo=timezone.utc))
    db.set_flag(conn, "today_checked_in", True)
    db.set_flag(conn, "paused", True)

    resp = client.get("/api/station/state")
    assert resp.status_code == 200
    body = resp.json()
    assert body["paused"] is True
    assert body["todayCheckedIn"] is True
    # 00:12 UTC == 08:12 SGT.
    assert body["lastCheckin"] == "8:12am"
    assert body["lastHeartbeat"] == "8:10am"


def test_state_reflects_active_ladder(tmp_path: Path) -> None:
    client, conn = _make_client(tmp_path, _settings(tmp_path))
    db.create_episode(
        conn,
        "ep-1",
        level=2,
        entered_at=datetime(2026, 1, 18, 4, 0, tzinfo=timezone.utc),
        sgt_day="2026-01-18",
    )
    resp = client.get("/api/station/state")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ladderLevel"] == 2
    assert body["ladderAcknowledged"] is False
    assert body["ladderResolved"] is False


# ---------------------------------------------------------------------------
# POST /api/station/evaluate
# ---------------------------------------------------------------------------

class _SendSpy:
    def __init__(self) -> None:
        self.sends: list[tuple[str, list[str]]] = []

    def hook(self, kind: str, recipients) -> None:
        self.sends.append((kind, [c.internal_id for c in recipients]))


def test_evaluate_returns_nothing_when_quiet(tmp_path: Path) -> None:
    client, conn = _make_client(tmp_path, _settings(tmp_path))
    _seed_family(conn)
    # Fresh heartbeat + a check-in today so there is nothing to do.
    db.insert_heartbeat(conn, datetime.now(timezone.utc))
    db.insert_checkin(conn, datetime.now(timezone.utc), source="radio")
    db.set_flag(conn, "today_checked_in", True)

    spy = _SendSpy()
    watcher.set_send_hook(spy.hook)
    try:
        resp = client.post("/api/station/evaluate")
        assert resp.status_code == 200
        assert resp.json() == {"action": "NOTHING"}
        assert spy.sends == []
    finally:
        watcher.set_send_hook(None)


def test_evaluate_runs_a_watcher_tick_and_reports_the_action(tmp_path: Path) -> None:
    client, conn = _make_client(tmp_path, _settings(tmp_path))
    _seed_family(conn)
    # No heartbeat ever -> the radio has been offline, so a tick should carry
    # out RADIO_OFFLINE (family-only notice) and report it.
    spy = _SendSpy()
    watcher.set_send_hook(spy.hook)
    try:
        resp = client.post("/api/station/evaluate")
        assert resp.status_code == 200
        action = resp.json()["action"]
        # The returned value is a real core Action name, and the tick carried
        # it out through the watcher send path.
        assert action == "RADIO_OFFLINE"
        assert spy.sends == [("radio_offline", ["fam-a", "fam-b"])]
        assert db.get_flag(conn, "offline_notified") is True
    finally:
        watcher.set_send_hook(None)


# ---------------------------------------------------------------------------
# POST /api/station/programme
# ---------------------------------------------------------------------------

def test_programme_passes_segments_to_producer_and_returns_shape(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    client, conn = _make_client(tmp_path, settings)

    captured: dict = {}

    def fake_build(conn_, settings_, segments, now):
        captured["segments"] = list(segments)
        # Mimic the real producer: insert a programme row and return its id.
        db.insert_programme(
            conn_,
            programme_id="2026-01-18",
            path="whatever/2026-01-18.m4a",
            scheduled_time=datetime(2026, 1, 18, 0, 0, tzinfo=timezone.utc),
            duration=42,
            language=settings_.language,
            created_at=now,
        )
        return "2026-01-18"

    station_api.set_build_hook(fake_build)
    try:
        resp = client.post(
            "/api/station/programme",
            json={
                "segments": [
                    {"kind": "weather", "text": "Sunny with afternoon showers."},
                    {"kind": "news", "text": "The library reopens on Monday."},
                ]
            },
        )
        assert resp.status_code == 200
        assert resp.json() == {
            "id": "2026-01-18",
            "audioUrl": "https://hub.example/media/programmes/2026-01-18.m4a",
            "metadata": {"duration": 42, "language": "cantonese"},
        }

        # The supplied segments were handed to the producer as Segment records.
        assert captured["segments"] == [
            Segment(kind="weather", text="Sunny with afternoon showers."),
            Segment(kind="news", text="The library reopens on Monday."),
        ]
    finally:
        station_api.set_build_hook(None)


def test_programme_empty_segments_still_builds(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    client, conn = _make_client(tmp_path, settings)

    def fake_build(conn_, settings_, segments, now):
        assert list(segments) == []
        db.insert_programme(
            conn_,
            programme_id="2026-01-18",
            path="whatever/2026-01-18.m4a",
            scheduled_time=datetime(2026, 1, 18, 0, 0, tzinfo=timezone.utc),
            duration=10,
            language=settings_.language,
            created_at=now,
        )
        return "2026-01-18"

    station_api.set_build_hook(fake_build)
    try:
        resp = client.post("/api/station/programme", json={"segments": []})
        assert resp.status_code == 200
        assert resp.json()["id"] == "2026-01-18"
    finally:
        station_api.set_build_hook(None)
