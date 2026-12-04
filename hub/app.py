"""FastAPI application entry point for the Hub (task 12.3).

The Hub is one small FastAPI process serving a single senior: the radio HTTP
API, the Telegram bot, the daily Producer, and the APScheduler jobs all run in
one asyncio event loop, with durable state in local SQLite and audio on disk
served at ``/media``.

Wiring strategy
---------------

``create_app()`` builds the ``FastAPI`` instance and mounts everything that is
safe to mount without touching the environment or the network:

- the radio and station routers,
- CORS for the radio PWA (Requirement 5.4),
- ``StaticFiles`` at ``/media`` (Requirement 18.6).

The *stateful* start-up (load :class:`~hub.config.Settings`, open the SQLite
connection, start the Telegram ``Application`` and the APScheduler) happens in
the FastAPI **lifespan** so that merely importing ``hub.app`` never requires a
real token, a database, or a network connection. ``app = create_app()`` is
importable from the repo root, so ``uvicorn hub.app:app`` works.

Robustness (hermetic / dev)
---------------------------

Building and starting the Telegram ``Application`` needs ``TELEGRAM_BOT_TOKEN``
and network access, and the scheduler needs the event loop. Both are guarded:
if the token is unset/placeholder or start-up raises, the HTTP surface (routers,
``/media``, and ``app.state``) still comes up and the skip is logged by internal
reference only (no personal data). This keeps the app usable offline and lets a
``TestClient`` exercise ``/api/programme``, ``/api/station/state``, and ``/media``
without a live Telegram or scheduler (Requirement 28.1).

``config.load()`` is called at lifespan start-up, not at import: a configuration
error surfaces when the app actually starts, never at import time, so tests can
construct the app and inject their own settings/DB via dependency overrides.
"""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from . import config, logging_setup, radio_api, station_api

# Placeholder/example token values that must never be treated as a live token.
# When TELEGRAM_BOT_TOKEN is unset or one of these, the Telegram Application is
# skipped so the HTTP app still comes up offline (hermetic/dev + tests).
_PLACEHOLDER_TOKENS = frozenset(
    {"", "changeme", "placeholder", "test", "test-telegram-token", "dummy"}
)


def _media_mount_dir() -> Path:
    """Resolve the ``/media`` directory and ensure it exists at mount time.

    ``StaticFiles`` validates its directory when the app is constructed, before
    the lifespan runs ``config.load()``. To keep app construction env-free we
    resolve ``MEDIA_DIR`` the same way :mod:`hub.config` does (env override, else
    the repo-relative ``hub/media``) and create it if missing. ``config.load()``
    later creates the ``programmes/`` and ``talkback/`` subfolders.
    """
    raw = os.environ.get("MEDIA_DIR", "").strip()
    if raw:
        media_dir = Path(raw)
        if not media_dir.is_absolute():
            media_dir = (config.REPO_ROOT / media_dir).resolve()
    else:
        media_dir = config.REPO_ROOT / "hub" / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    return media_dir


def _is_placeholder_token(token: str | None) -> bool:
    """True when ``token`` is unset or a well-known placeholder/example value."""
    return (token or "").strip().lower() in _PLACEHOLDER_TOKENS


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start and stop the Hub's stateful components around the app's lifetime.

    Start-up: load Settings, install privacy-safe logging, open + init the
    SQLite DB and store ``conn``/``settings`` on ``app.state`` (so the router
    dependencies resolve), then best-effort start Telegram and the scheduler.
    Shutdown: stop the scheduler, stop Telegram, close the DB.
    """
    from . import db

    logging_setup.install()
    log = logging_setup.get_logger("app")

    settings = config.load()
    app.state.settings = settings

    # One SQLite connection for the process. check_same_thread=False because
    # FastAPI runs sync endpoints on a worker thread while the scheduler/bot run
    # on the event loop thread; all share this single small database.
    conn = db.init(settings.db_path, check_same_thread=False)
    app.state.db = conn

    # --- Telegram (guarded) ------------------------------------------------
    app.state.telegram = None
    if _is_placeholder_token(settings.telegram_bot_token):
        log.info(
            "telegram_skipped",
            extra={"fields": {"reason": "no_token", "status": "skipped"}},
        )
    else:
        try:
            from . import telegram_bot

            application = telegram_bot.build_application(conn, settings)
            # Capture the running event loop so sends fired from FastAPI worker
            # threads or the scheduler tick are marshalled back onto it.
            loop = asyncio.get_running_loop()
            telegram_bot.install_watcher_send_hook(conn, settings, application.bot, loop)
            telegram_bot.register_commands_and_callbacks(application, conn, settings)
            await application.initialize()
            await application.start()
            if application.updater is not None:
                await application.updater.start_polling()
            app.state.telegram = application
            log.info("telegram_started", extra={"fields": {"status": "ok"}})
        except Exception:  # noqa: BLE001 - Telegram must never block the HTTP app
            app.state.telegram = None
            log.warning(
                "telegram_start_failed", extra={"fields": {"status": "skipped"}}
            )

    # --- Scheduler (guarded) ----------------------------------------------
    app.state.scheduler = None
    try:
        from . import scheduler as scheduler_mod

        sched = scheduler_mod.build_scheduler(conn, settings)
        sched.start()
        app.state.scheduler = sched
        log.info("scheduler_started", extra={"fields": {"status": "ok"}})
    except Exception:  # noqa: BLE001 - scheduler must never block the HTTP app
        app.state.scheduler = None
        log.warning("scheduler_start_failed", extra={"fields": {"status": "skipped"}})

    try:
        yield
    finally:
        # Shutdown in reverse order; each step is guarded so one failure does
        # not prevent the others (and the DB close in particular).
        sched = getattr(app.state, "scheduler", None)
        if sched is not None:
            try:
                sched.shutdown(wait=False)
            except Exception:  # noqa: BLE001
                log.warning(
                    "scheduler_stop_failed", extra={"fields": {"status": "skipped"}}
                )

        application = getattr(app.state, "telegram", None)
        if application is not None:
            try:
                if application.updater is not None and application.updater.running:
                    await application.updater.stop()
                await application.stop()
                await application.shutdown()
            except Exception:  # noqa: BLE001
                log.warning(
                    "telegram_stop_failed", extra={"fields": {"status": "skipped"}}
                )

        conn = getattr(app.state, "db", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def create_app() -> FastAPI:
    """Build the Hub ``FastAPI`` app with routers, CORS, and ``/media`` mounted.

    Everything mounted here is env-free and network-free, so importing this
    module and constructing the app never needs a token, a database, or a
    network connection. The stateful start-up runs in :func:`lifespan`.
    """
    app = FastAPI(title="Kampong Wire Hub", lifespan=lifespan)

    # CORS for the radio PWA, which calls the Hub from a browser (Requirement
    # 5.4). The radio has no login and the API is guarded by the optional
    # bearer token, so a permissive browser policy is appropriate here.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(radio_api.router)
    app.include_router(station_api.router)

    # Serve produced programmes and delivered talk-back audio at /media
    # (Requirement 18.6). The directory must exist when StaticFiles is
    # constructed; config.load() later adds the programmes/ and talkback/
    # subfolders.
    app.mount("/media", StaticFiles(directory=str(_media_mount_dir())), name="media")

    @app.get("/health")
    def health() -> dict[str, str]:
        """Liveness probe. Returns a tiny JSON object and no personal data."""
        return {"status": "ok"}

    return app


# The importable application instance: ``uvicorn hub.app:app``.
app = create_app()
