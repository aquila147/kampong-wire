"""Smoke tests for the FastAPI app wiring (task 12.3).

These confirm the whole Hub app comes up offline through its real lifespan:

- ``create_app()`` mounts the radio router, the station router, and ``/media``;
- the lifespan loads Settings, opens + inits the SQLite DB, and stores
  ``conn``/``settings`` on ``app.state`` so the router dependencies resolve;
- Telegram and the APScheduler are guarded, so with a placeholder token and no
  network the HTTP surface still comes up (Requirement 28.1);
- ``GET /api/programme`` returns 404 when no programme exists, and the station
  state endpoint is reachable;
- ``/media`` is mounted and serves a file written under ``MEDIA_DIR``.

Everything runs hermetically: required env vars are set to safe test values, a
temp ``MEDIA_DIR``/``HUB_DB`` keep the filesystem isolated, and the placeholder
token makes the lifespan skip the live Telegram + scheduler start-up.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def hub_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Set the minimum env for ``config.load()`` with offline-safe values.

    The placeholder ``TELEGRAM_BOT_TOKEN`` makes the lifespan skip the live
    Telegram Application (and keeps the scheduler start tolerant), so the app
    comes up with no network. ``MEDIA_DIR`` / ``HUB_DB`` point into ``tmp_path``
    so nothing touches the repo tree. Returns the temp ``MEDIA_DIR``.
    """
    media_dir = tmp_path / "media"
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "placeholder")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://hub.example")
    monkeypatch.setenv("INVITE_FAMILY", "fam-code")
    monkeypatch.setenv("INVITE_NEIGHBOUR", "nbr-code")
    monkeypatch.setenv("INVITE_CARE", "care-code")
    monkeypatch.setenv("LANGUAGE", "cantonese")
    monkeypatch.setenv("MEDIA_DIR", str(media_dir))
    monkeypatch.setenv("HUB_DB", str(tmp_path / "hub.db"))
    return media_dir


def _make_app(hub_env: Path):
    """Build a fresh app via the real factory (picks up the patched env)."""
    from hub import app as app_module

    return app_module.create_app()


def test_app_comes_up_with_routers_and_media_mounted(hub_env: Path) -> None:
    """The app starts offline; routers + /media are mounted and state is set."""
    app = _make_app(hub_env)

    # Entering the TestClient context runs the lifespan (startup + shutdown).
    with TestClient(app) as client:
        # Stateful startup populated app.state so the router deps resolve.
        assert getattr(app.state, "settings", None) is not None
        assert getattr(app.state, "db", None) is not None
        # Placeholder token => Telegram was skipped, HTTP app still came up.
        assert app.state.telegram is None

        # Health probe works.
        assert client.get("/health").json() == {"status": "ok"}

    # The /media mount exists on the app.
    assert any(getattr(r, "name", None) == "media" for r in app.routes)


def test_programme_is_404_when_empty(hub_env: Path) -> None:
    """GET /api/programme returns 404 before any programme is produced."""
    app = _make_app(hub_env)
    with TestClient(app) as client:
        resp = client.get("/api/programme")
        assert resp.status_code == 404


def test_station_state_is_reachable(hub_env: Path) -> None:
    """GET /api/station/state returns the safety-state shape with defaults."""
    app = _make_app(hub_env)
    with TestClient(app) as client:
        resp = client.get("/api/station/state")
        assert resp.status_code == 200
        body = resp.json()
        # Fresh DB: nothing paused, nobody checked in, no ladder, no check-in.
        assert body["paused"] is False
        assert body["todayCheckedIn"] is False
        assert body["ladderLevel"] == 0
        assert body["lastCheckin"] is None


def test_media_static_mount_serves_a_file(hub_env: Path) -> None:
    """A file written under MEDIA_DIR is served at /media (Requirement 18.6)."""
    app = _make_app(hub_env)
    with TestClient(app) as client:
        # config.load() (run in the lifespan) created MEDIA_DIR/programmes.
        target = hub_env / "programmes" / "sample.txt"
        target.write_text("hello", encoding="utf-8")

        resp = client.get("/media/programmes/sample.txt")
        assert resp.status_code == 200
        assert resp.text == "hello"
