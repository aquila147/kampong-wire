"""Radio HTTP API: the endpoints the kiosk radio PWA calls.

This module owns the radio-facing router and the two pieces every radio
endpoint shares (design.md "Radio API Design"):

- **An optional Bearer guard.** When ``RADIO_TOKEN`` is configured, every
  request must carry ``Authorization: Bearer <RADIO_TOKEN>``; a missing or
  non-matching token is rejected with ``401``. When the token is unset, requests
  are accepted without an ``Authorization`` header (Requirement 5.1-5.3).
- **CORS**, so the radio web app can call the Hub from a browser. The
  ``CORSMiddleware`` is installed at the app level during app wiring (task 12.3);
  the requirement is noted here because it belongs to the radio surface
  (Requirement 5.4).

Tasks 6.2 and 6.3 extend this same router with ``/api/checkin``,
``/api/heartbeat``, and ``/api/talkback``. To keep that clean, the router reads
its collaborators (the :class:`~hub.config.Settings` and a SQLite connection)
through small FastAPI dependencies that resolve from ``app.state``. The app
wiring sets ``app.state.settings`` and ``app.state.db`` once at startup; tests
override the dependencies directly.

This task implements ``GET /api/programme`` (Requirement 1): the newest produced
programme rendered in the exact shape the radio expects, or ``404`` when none
exists.
"""

from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path
from typing import List, Optional

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Request,
    UploadFile,
    status,
)

from . import contacts, watcher
from .config import Settings
from .logging_setup import get_logger
from .models import (
    CheckInRequest,
    Contact,
    HeartbeatRequest,
    ProgrammeMetadata,
    ProgrammeResponse,
)
from .timeutil import format_sgt_clock, format_sgt_offset, parse_iso_to_utc, sgt_day

router = APIRouter(prefix="/api", tags=["radio"])

_log = get_logger("radio_api")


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

    The Hub serves a single senior from one small SQLite database, so one
    connection is kept on ``app.state.db`` for the process. Tests override this
    dependency to hand back their own temp-database connection.
    """
    conn = getattr(request.app.state, "db", None)
    if conn is None:  # pragma: no cover - guards a wiring mistake
        raise RuntimeError("Database connection is not configured on app.state")
    return conn


# ---------------------------------------------------------------------------
# Bearer guard (shared by every radio endpoint)
# ---------------------------------------------------------------------------

def require_radio_auth(
    settings: Settings = Depends(get_settings),
    authorization: Optional[str] = Header(default=None),
) -> None:
    """Enforce the optional ``RADIO_TOKEN`` Bearer guard.

    - When ``settings.radio_token`` is unset, accept the request as-is.
    - When it is set, require an exact ``Authorization: Bearer <token>`` match;
      otherwise reject with ``401`` (Requirement 5.1-5.3).

    Declared as a FastAPI dependency so it attaches uniformly to every radio
    route (tasks 6.2 and 6.3 reuse it by listing ``Depends(require_radio_auth)``
    on their endpoints, or it is applied router-wide at wiring time).
    """
    expected = settings.radio_token
    if not expected:
        # No token configured: the radio surface is open (Requirement 5.3).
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
# Injectable hooks for the talk-back pipeline (task 6.3)
# ---------------------------------------------------------------------------
#
# Two collaborators the talk-back endpoint needs do not exist yet:
#
# - ``hub/media.py`` (the ffmpeg M4A->OGG/Opus converter) is built in task 9.1.
# - The real Telegram voice sender is wired in task 7.2.
#
# To keep this endpoint testable now and trivially wired later, both go through
# small module-level function references. The defaults attempt the real thing
# lazily (so importing this module never requires ``hub/media.py`` to exist),
# and tests override the references with a fake converter and a send spy.


def _default_convert_m4a_to_ogg(m4a_path: Path) -> Path:
    """Convert an M4A file to OGG/Opus and return the output path.

    The default defers to ``hub.media.m4a_to_ogg`` (task 9.1), imported lazily
    so this module loads even before ``hub/media.py`` exists. If the helper is
    absent or conversion fails, the error propagates to the caller, which logs
    it and still keeps the stored talk-back + check-in (the voice send is the
    only part that is skipped).
    """
    from hub import media  # imported lazily; built in task 9.1

    return Path(media.m4a_to_ogg(str(m4a_path)))


# Module-level reference so tests can swap in a fake converter.
_convert_m4a_to_ogg = _default_convert_m4a_to_ogg


def _default_send_voice_to_family(
    conn: sqlite3.Connection, ogg_path: Path, recipients: List[Contact]
) -> None:
    """Send a converted talk-back voice note to the family chat.

    The default routes through the watcher's injectable, failure-swallowing
    send abstraction (the same one used for check-in and ladder notices), so a
    test send spy installed with ``watcher.set_send_hook`` sees it, and the real
    Telegram voice send (task 7.2) replaces that one hook. Only the message
    *kind* and recipients travel this path; the audio path is not logged.
    """
    watcher._send("talkback_voice", recipients)  # noqa: SLF001 - shared send path


# Module-level reference so tests can swap in a send spy that also records audio.
_send_voice_to_family = _default_send_voice_to_family


def set_convert_hook(hook) -> None:
    """Install the M4A->OGG converter hook (``None`` restores the default)."""
    global _convert_m4a_to_ogg
    _convert_m4a_to_ogg = hook if hook is not None else _default_convert_m4a_to_ogg


def set_send_voice_hook(hook) -> None:
    """Install the family voice-send hook (``None`` restores the default)."""
    global _send_voice_to_family
    _send_voice_to_family = hook if hook is not None else _default_send_voice_to_family


# ---------------------------------------------------------------------------
# GET /api/programme
# ---------------------------------------------------------------------------

@router.get(
    "/programme",
    response_model=ProgrammeResponse,
    response_model_by_alias=True,
    dependencies=[Depends(require_radio_auth)],
)
def get_programme(
    settings: Settings = Depends(get_settings),
    conn: sqlite3.Connection = Depends(get_db),
) -> ProgrammeResponse:
    """Return the newest produced programme, or ``404`` when none exists.

    Shape (design.md "GET /api/programme", Requirement 1)::

        {
          "id": "2026-01-18",
          "scheduledTime": "08:00:00+08:00",
          "audioUrl": "https://hub.example/media/programmes/2026-01-18.m4a",
          "metadata": { "duration": 95, "language": "cantonese" }
        }

    - ``scheduledTime`` is the stored UTC programme time rendered in SGT as
      ``HH:MM:SS+08:00`` (Requirement 1.2).
    - ``audioUrl`` is ``PUBLIC_BASE_URL + /media/programmes/<id>.m4a``
      (Requirement 1.3).
    - ``metadata`` carries ``duration`` (seconds) and ``language``
      (Requirement 1.4).
    """
    # Local import avoids a circular import at module load (db imports timeutil,
    # and app wiring imports this module); importing here is cheap and clear.
    from . import db

    row = db.newest_programme(conn)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No programme has been produced yet",
        )

    programme_id = row["id"]
    scheduled_time = format_sgt_offset(parse_iso_to_utc(row["scheduled_time"]))
    audio_url = f"{settings.public_base_url}/media/programmes/{programme_id}.m4a"

    return ProgrammeResponse(
        id=programme_id,
        scheduledTime=scheduled_time,
        audioUrl=audio_url,
        metadata=ProgrammeMetadata(
            duration=int(row["duration"]),
            language=row["language"],
        ),
    )


# ---------------------------------------------------------------------------
# POST /api/checkin
# ---------------------------------------------------------------------------


def _parse_timestamp_or_400(timestamp: str):
    """Parse a radio ISO timestamp to UTC-aware, or raise ``400`` before core.

    The radio controls this value, so an unparseable or naive timestamp is a
    client error, not a server fault. Rejecting it here (Requirement 2.2/3.3)
    guarantees ``core.evaluate`` and the database only ever see UTC-aware
    datetimes, never a naive or malformed time.
    """
    try:
        return parse_iso_to_utc(timestamp)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid timestamp: {exc}",
        ) from exc


def _is_first_checkin_of_day(conn, moment) -> bool:
    """True when ``moment`` is the only check-in on its SGT calendar day.

    Called straight after the new row is inserted, so "the first check-in of the
    SGT day" means exactly one stored check-in shares this SGT day. Later
    check-ins the same day leave two or more, so this returns ``False`` and no
    extra family line is sent (Requirement 2.4, 2.5, 8.1).
    """
    from . import db

    day = sgt_day(moment)
    todays = [ts for ts in db.read_checkins(conn) if sgt_day(ts) == day]
    return len(todays) == 1


@router.post(
    "/checkin",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_radio_auth)],
)
def post_checkin(
    body: CheckInRequest,
    settings: Settings = Depends(get_settings),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Record a radio check-in and react to it (Requirement 2, 8.1).

    Steps (design.md "POST /api/checkin"):

    1. Parse ``timestamp`` to UTC-aware; reject an unparseable value with
       ``400`` *before* anything touches the database or core.
    2. Insert a ``source='radio'`` check-in and set ``today_checked_in``.
    3. Run one watcher evaluation immediately so a missed-check-in episode
       stops the moment Ah Ma taps the radio (Requirement 2.3).
    4. Only on the **first** check-in of the SGT day, send family one warm,
       SGT-time line (e.g. "Ah Ma checked in at 8:12am."). Later check-ins the
       same day send no extra message (Requirement 2.4, 2.5).
    """
    from . import db

    moment = _parse_timestamp_or_400(body.timestamp)

    db.insert_checkin(conn, moment, source="radio")
    db.set_flag(conn, "today_checked_in", True)

    first_of_day = _is_first_checkin_of_day(conn, moment)

    # Immediate evaluation: a check-in resolves an in-progress episode at once.
    watcher.run(conn, settings, moment)

    if first_of_day:
        # The SGT clock line family will see; the Telegram template builder
        # (task 7.2) renders it, so we compute it here to confirm the wording
        # and only notify on the first check-in of the day.
        _ = format_sgt_clock(moment)  # e.g. "8:12am"
        watcher.notify_family(conn, "checkin")

    return {"status": "ok", "firstOfDay": first_of_day}


# ---------------------------------------------------------------------------
# POST /api/heartbeat
# ---------------------------------------------------------------------------


@router.post(
    "/heartbeat",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_radio_auth)],
)
def post_heartbeat(
    body: HeartbeatRequest,
    settings: Settings = Depends(get_settings),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Record a heartbeat and clear the offline state (Requirement 3).

    Steps (design.md "POST /api/heartbeat", "Heartbeat and offline coupling"):

    1. Parse ``timestamp`` to UTC-aware; reject an unparseable value with
       ``400`` before core (Requirement 3.3).
    2. Insert the heartbeat row (Requirement 3.1).
    3. If an offline notice was outstanding (``offline_notified`` was set),
       send family exactly one "back online" notice, then clear the flag so the
       notice is sent at most once per offline episode (Requirement 3.2).
    """
    from . import db

    moment = _parse_timestamp_or_400(body.timestamp)

    db.insert_heartbeat(conn, moment)

    was_notified = db.get_flag(conn, "offline_notified")
    if was_notified:
        watcher.notify_family(conn, "back_online")
    db.set_flag(conn, "offline_notified", False)

    return {"status": "ok", "backOnline": was_notified}


# ---------------------------------------------------------------------------
# POST /api/talkback
# ---------------------------------------------------------------------------


@router.post(
    "/talkback",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_radio_auth)],
)
async def post_talkback(
    audio: UploadFile = File(...),
    timestamp: str = Form(...),
    deviceId: str = Form(...),
    duration: int = Form(...),
    settings: Settings = Depends(get_settings),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Accept Ah Ma's recorded reply: deliver it to family and count it as a
    check-in (Requirement 4).

    Pipeline (design.md "POST /api/talkback"):

    1. Parse ``timestamp`` to UTC-aware; reject an unparseable value with
       ``400`` before anything touches the database (Requirement 4.1).
    2. Save the uploaded M4A bytes under ``MEDIA_DIR/talkback/<id>.m4a`` and
       store a ``talkbacks`` row holding *only* that path plus ``duration_ms``
       (``duration`` is milliseconds); never store audio bytes in SQLite
       (Requirements 4.2, 4.6).
    3. Record a ``source='talkback'`` check-in at the upload instant and react
       to it exactly like ``/api/checkin``: set ``today_checked_in``, run one
       immediate ``watcher.run``, and send family the first-of-day SGT line on
       the first check-in of the SGT day only (Requirement 4.3; talk-back
       counts as a check-in, safety rule check-in meaning).
    4. Convert the M4A to OGG/Opus via the ffmpeg media helper and send it to
       the family chat as a voice message, then set ``delivered_at`` to start
       the 7-day retention clock (Requirements 4.4, 4.5).

    Steps 2 and 3 are durable before the (external, failure-prone) convert/send
    in step 4, so a conversion or Telegram outage never loses the check-in or
    the stored reply. A failed send simply leaves ``delivered_at`` unset, which
    the retention job treats as "not yet delivered" (never deleted by age).
    """
    from . import db

    moment = _parse_timestamp_or_400(timestamp)

    # 2. Save the uploaded M4A under MEDIA_DIR/talkback/<id>.m4a (path only in DB).
    talkback_uid = uuid.uuid4().hex
    talkback_dir = Path(settings.media_dir) / "talkback"
    talkback_dir.mkdir(parents=True, exist_ok=True)
    m4a_path = talkback_dir / f"{talkback_uid}.m4a"

    audio_bytes = await audio.read()
    m4a_path.write_bytes(audio_bytes)

    duration_ms = int(duration)
    talkback_id = db.store_talkback(
        conn, media_path=str(m4a_path), duration_ms=duration_ms, created_at=moment
    )

    # 3. Talk-back counts as a check-in: same path as POST /api/checkin.
    db.insert_checkin(conn, moment, source="talkback")
    db.set_flag(conn, "today_checked_in", True)

    first_of_day = _is_first_checkin_of_day(conn, moment)

    watcher.run(conn, settings, moment)

    if first_of_day:
        _ = format_sgt_clock(moment)  # e.g. "8:12am" (template built in task 7.2)
        watcher.notify_family(conn, "checkin")

    # 4. Convert and deliver to family; set delivered_at only after a send.
    delivered = False
    try:
        ogg_path = _convert_m4a_to_ogg(m4a_path)
        family = contacts.family(conn)
        _send_voice_to_family(conn, ogg_path, family)
        db.mark_talkback_delivered(conn, talkback_id, moment)
        delivered = True
    except Exception:  # noqa: BLE001 - delivery is best-effort; check-in already stands
        # The check-in and stored reply are already durable; a convert/send
        # failure must not fail the request or lose Ah Ma's check-in. Logged by
        # internal reference only (no audio, no personal data).
        _log.warning(
            "talkback_delivery_failed",
            extra={"fields": {"talkback": talkback_uid, "channel": "telegram"}},
        )

    return {
        "status": "ok",
        "firstOfDay": first_of_day,
        "delivered": delivered,
    }
