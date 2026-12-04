"""Station HTTP API: the endpoints the Kampong Wire Station (Crew App) calls.

The Station is the Crew App that drives one senior's Hub for the "Best Kiro
Crew App" prize. It reads the current safety state, asks the Hub to run a
watcher tick, and supplies the day's spoken content (weather/scam/news-style
lines) for a programme build. The Hub stays authoritative over safety and
family-first ordering; the Station only *supplies* content, it never bypasses
the watcher or the family-first rule.

This module mirrors the radio API surface (``hub/radio_api.py``, task 6.1):

- **An optional Bearer guard.** When ``STATION_TOKEN`` is configured, every
  request must carry ``Authorization: Bearer <STATION_TOKEN>``; a missing or
  non-matching token is rejected with ``401``. When the token is unset, requests
  are accepted without an ``Authorization`` header (Requirements 23.1, 23.2).
- **Dependencies resolved from ``app.state``.** ``get_settings`` and ``get_db``
  read the same ``app.state.settings`` / ``app.state.db`` the app wiring sets at
  startup, and tests override them directly.

Three endpoints (design.md "Station API Design"):

- ``GET /api/station/state`` — the current safety state the watcher reasons
  over, rendered for display (Requirements 23.3, 23.5).
- ``POST /api/station/evaluate`` — run one ``watcher.run`` tick and return the
  Action that was carried out (Requirement 23.4).
- ``POST /api/station/programme`` — build a programme from Station-supplied
  segments via ``producer.build``; the supplied segments replace the Hub's own
  weather/scam/news for that build and family-first is enforced by the producer
  (Requirements 22.1, 22.2, 22.3, 23.6).

The Hub never calls an MCP server. The only local-data read on the programme
path is the Producer reading ``mcp/scam-alerts/alerts.json`` from disk, and even
that is skipped on the Station path because the Station supplies the content.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Optional

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Request,
    status,
)

from . import db, watcher
from .config import Settings
from .logging_setup import get_logger
from .models import Segment, StationProgrammeRequest, StationStateResponse
from .timeutil import format_sgt_clock

router = APIRouter(prefix="/api/station", tags=["station"])

_log = get_logger("station_api")


# ---------------------------------------------------------------------------
# Dependencies: resolve the Settings and a DB connection from app.state
# ---------------------------------------------------------------------------

def get_settings(request: Request) -> Settings:
    """Return the :class:`Settings` the app stored on ``app.state`` at startup.

    Tests override this dependency (``app.dependency_overrides[get_settings]``)
    to inject a settings instance pointing at a temp token / base URL.
    """
    settings = getattr(request.app.state, "settings", None)
    if settings is None:  # pragma: no cover - guards a wiring mistake
        raise RuntimeError("Settings are not configured on app.state")
    return settings


def get_db(request: Request) -> sqlite3.Connection:
    """Return the shared SQLite connection stored on ``app.state`` at startup.

    Tests override this dependency to hand back their own temp-database
    connection (the same one they seed rows on).
    """
    conn = getattr(request.app.state, "db", None)
    if conn is None:  # pragma: no cover - guards a wiring mistake
        raise RuntimeError("Database connection is not configured on app.state")
    return conn


# ---------------------------------------------------------------------------
# Bearer guard (shared by every station endpoint)
# ---------------------------------------------------------------------------

def require_station_auth(
    settings: Settings = Depends(get_settings),
    authorization: Optional[str] = Header(default=None),
) -> None:
    """Enforce the optional ``STATION_TOKEN`` Bearer guard.

    - When ``settings.station_token`` is unset, accept the request as-is.
    - When it is set, require an exact ``Authorization: Bearer <token>`` match;
      otherwise reject with ``401`` (Requirements 23.1, 23.2).

    Declared as a FastAPI dependency so it attaches uniformly to every station
    route. Mirrors ``hub.radio_api.require_radio_auth`` exactly, reading the
    Station token instead of the radio token.
    """
    expected = settings.station_token
    if not expected:
        # No token configured: the station surface is open.
        return

    if authorization is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )

    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or token.strip() != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )


# ---------------------------------------------------------------------------
# Injectable producer hook (the real producer runs AWS + ffmpeg)
# ---------------------------------------------------------------------------
#
# ``producer.build`` synthesises audio with Amazon Polly/Translate and
# concatenates it with ffmpeg. To keep the programme endpoint testable offline,
# the build goes through a small module-level reference that defaults to the
# real producer and that tests swap for a fake build.


def _default_build(conn, settings, segments, now):
    """Default programme build: defer to :func:`hub.producer.build`.

    Imported lazily so this module loads even in environments where the
    producer's heavy optional dependencies are not importable; the Station path
    still passes the supplied segments straight through.
    """
    from . import producer

    return producer.build(conn, settings, segments=segments, now=now)


# Module-level reference so tests can swap in a fake producer build.
_build = _default_build


def set_build_hook(hook) -> None:
    """Install the programme-build hook (``None`` restores the default)."""
    global _build
    _build = hook if hook is not None else _default_build


# ---------------------------------------------------------------------------
# GET /api/station/state
# ---------------------------------------------------------------------------

@router.get(
    "/state",
    response_model=StationStateResponse,
    response_model_by_alias=True,
    dependencies=[Depends(require_station_auth)],
)
def get_state(
    settings: Settings = Depends(get_settings),
    conn: sqlite3.Connection = Depends(get_db),
) -> StationStateResponse:
    """Return the current safety state the watcher reasons over.

    A read-only snapshot (Requirements 23.3, 23.5): the daily flags, the active
    ladder level/acknowledgement/resolution, and the last check-in and
    heartbeat rendered in SGT. It carries no personal data, only internal state,
    so the Station can show the senior's status without ever seeing a name or
    chat id.
    """
    flags = db.get_flags(conn)

    episode = db.active_episode(conn)
    if episode is None:
        ladder_level = 0
        ladder_acknowledged = False
        ladder_resolved = False
    else:
        ladder_level = int(episode["level"])
        ladder_acknowledged = bool(episode["acknowledged"])
        ladder_resolved = bool(episode["resolved"])

    checkins = db.read_checkins(conn)
    last_checkin = format_sgt_clock(checkins[-1]) if checkins else None

    last_hb = db.last_heartbeat(conn)
    last_heartbeat = format_sgt_clock(last_hb) if last_hb else None

    return StationStateResponse(
        paused=flags["paused"],
        todayCheckedIn=flags["today_checked_in"],
        ladderDoneToday=flags["ladder_done_today"],
        offlineNotified=flags["offline_notified"],
        ladderLevel=ladder_level,
        ladderAcknowledged=ladder_acknowledged,
        ladderResolved=ladder_resolved,
        lastCheckin=last_checkin,
        lastHeartbeat=last_heartbeat,
    )


# ---------------------------------------------------------------------------
# POST /api/station/evaluate
# ---------------------------------------------------------------------------

@router.post(
    "/evaluate",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_station_auth)],
)
def post_evaluate(
    settings: Settings = Depends(get_settings),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Run one watcher tick and return the Action that was carried out.

    This is the same evaluation the 5-minute scheduler and the check-in path
    run (``watcher.run``): it builds the state, asks the reviewed core for the
    single Action, and dispatches it (Requirement 23.4). The Station uses it to
    force an immediate re-evaluation. The response names the Action so the
    Station can display what happened (e.g. ``"START_LADDER"``, ``"NOTHING"``).
    """
    action = watcher.run(conn, settings, datetime.now(timezone.utc))
    return {"action": action.name}


# ---------------------------------------------------------------------------
# POST /api/station/programme
# ---------------------------------------------------------------------------

@router.post(
    "/programme",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_station_auth)],
)
def post_programme(
    body: StationProgrammeRequest,
    settings: Settings = Depends(get_settings),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Build a programme from Station-supplied segments (Requirement 22, 23.6).

    The supplied segments replace the Hub's own weather/scam/news for this one
    build: the producer takes them in place of fetching any of its own sources
    (so the Hub fetches no weather/scam/news and calls no MCP server), and it
    keeps family-first ordering on the combined result (safety rule 9). The
    family messages still come from the roster and always precede the supplied
    spoken segments.

    Returns the new programme id and the response shape the radio expects for
    that programme, so the Station can confirm the build and point the radio at
    it.
    """
    # Translate the wire segments into the producer's internal Segment records.
    # Family-kind and hello/goodbye segments are ignored by the producer (it
    # owns the greeting/closing and takes family content only from the roster),
    # so passing them through is harmless, but we keep the mapping literal.
    segments = [Segment(kind=seg.kind, text=seg.text) for seg in body.segments]

    now = datetime.now(timezone.utc)
    programme_id = _build(conn, settings, segments, now)

    row = db.newest_programme(conn)
    if row is None or row["id"] != programme_id:
        # The build reported success but no matching row is readable. Surface it
        # rather than return a half-answer.
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Programme build did not produce a readable programme",
        )

    audio_url = f"{settings.public_base_url}/media/programmes/{programme_id}.m4a"
    _log.info("station_programme_built", extra={"fields": {"programme": programme_id}})

    return {
        "id": programme_id,
        "audioUrl": audio_url,
        "metadata": {
            "duration": int(row["duration"]),
            "language": row["language"],
        },
    }
