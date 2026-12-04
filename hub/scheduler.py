"""APScheduler jobs for the Hub.

One asyncio scheduler, started and stopped by the FastAPI lifespan (task 12.3),
sharing the single event loop FastAPI already runs on. It registers four jobs,
all reasoned about in UTC (times are stored in UTC and shown in SGT only at the
edges of the system, per ``tech.md``):

1. **Watcher tick** — every 5 minutes, run one ``watcher.run(conn, settings)``
   evaluation (the ladder/offline safety logic).
2. **Producer** — once a day, 20 minutes before ``PROGRAMME_TIME``. The
   programme time is an SGT wall-clock time; SGT is a fixed UTC+08:00, so the
   UTC cron fields are the SGT time minus 8 hours (see :func:`sgt_to_utc_cron`).
3. **SGT-midnight reset** — at 00:00 SGT (= 16:00 UTC), clear the two daily
   flags ``today_checked_in`` and ``ladder_done_today`` so a new SGT day starts
   fresh (Requirement 26.4).
4. **Retention cleanup** — once a day, delete data past its retention period.
   The real queries are filled in by task 12.2 inside :func:`cleanup`; this file
   only wires the job to call it.

Every schedule time is derived in UTC. SGT cron wall times are converted with
:func:`sgt_to_utc_cron` (subtract 8 hours, wrapping the hour mod 24). The jobs
themselves pass ``now`` as a UTC-aware datetime so the core never sees a naive
time.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, time, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from hub import db, producer, watcher
from hub.config import Settings
from hub.logging_setup import get_logger

_log = get_logger("scheduler")

# How many minutes before PROGRAMME_TIME the daily programme is built.
PRODUCER_LEAD_MINUTES = 20

# Job ids, used so a re-register replaces rather than duplicates a job.
WATCHER_TICK_ID = "watcher_tick"
PRODUCER_ID = "producer_daily"
MIDNIGHT_RESET_ID = "sgt_midnight_reset"
RETENTION_ID = "retention_cleanup"


# ---------------------------------------------------------------------------
# SGT -> UTC cron conversion
# ---------------------------------------------------------------------------

def sgt_to_utc_cron(sgt: time) -> tuple[int, int]:
    """Return the ``(hour, minute)`` UTC cron fields for an SGT wall time.

    SGT is a fixed offset of UTC+08:00 with no daylight saving, so the UTC hour
    is the SGT hour minus 8, wrapping around midnight (e.g. 00:00 SGT -> 16:00
    UTC, 08:00 SGT -> 00:00 UTC). The minute is unchanged.
    """
    utc_hour = (sgt.hour - 8) % 24
    return utc_hour, sgt.minute


def _producer_cron_fields(programme_time: time) -> tuple[int, int]:
    """UTC ``(hour, minute)`` for ``PRODUCER_LEAD_MINUTES`` before the programme.

    Subtract the lead time from the SGT programme wall time, then convert the
    resulting SGT time to UTC cron fields. Using a reference date keeps the
    "20 minutes earlier" arithmetic correct when it crosses an hour (or day)
    boundary; only the time-of-day is used.
    """
    reference = datetime(2000, 1, 1, programme_time.hour, programme_time.minute)
    lead = reference - timedelta(minutes=PRODUCER_LEAD_MINUTES)
    return sgt_to_utc_cron(lead.time())


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------

def _tick(conn: sqlite3.Connection, settings: Settings) -> None:
    """The 5-minute watcher tick: one evaluation at the current UTC time.

    ``watcher.run`` already contains every side-effect guard (a handler failure
    is logged and never crashes the tick), so this wrapper stays tiny.
    """
    watcher.run(conn, settings, datetime.now(timezone.utc))


def _produce(conn: sqlite3.Connection, settings: Settings) -> None:
    """Build the daily programme, logging and swallowing any failure.

    A content/synthesis failure must not take the scheduler down, so the job is
    defensive: the producer already skips optional segments, but if the whole
    build raises (nothing could be rendered) we log it and move on.
    """
    try:
        producer.build(conn, settings, now=datetime.now(timezone.utc))
    except Exception:  # noqa: BLE001 - a build failure must not kill the scheduler
        _log.warning("producer_failed", extra={"fields": {"status": "skipped"}})


def _midnight_reset(conn: sqlite3.Connection, settings: Settings) -> None:
    """Clear both daily flags at 00:00 SGT (Requirement 26.4).

    ``today_checked_in`` and ``ladder_done_today`` are per-SGT-day flags; a new
    day must start with both false so the first check-in notification fires and
    the ladder can run again if needed.
    """
    db.set_flag(conn, "today_checked_in", False)
    db.set_flag(conn, "ladder_done_today", False)
    _log.info("sgt_midnight_reset", extra={"fields": {"status": "ok"}})


# Retention periods (privacy.md "What we keep").
CHECKIN_RETENTION = timedelta(days=30)
VOICE_RETENTION = timedelta(days=7)


def _remove_file(path: str | None) -> None:
    """Delete an on-disk audio file if present; a missing file is fine.

    The row that references it is being deleted either way, so a vanished file
    (manual cleanup, a crash mid-delete) must not abort the retention sweep.
    """
    if not path:
        return
    try:
        os.remove(path)
    except OSError:
        # Missing or already-removed file: nothing left to delete.
        pass


def cleanup(conn: sqlite3.Connection, settings: Settings, now: datetime) -> int:
    """Delete data past its retention period (Requirements 24.1, 24.2, 24.3).

    Reasons entirely in UTC: ``now`` is a UTC-aware datetime and every stored
    timestamp is a UTC ISO-8601 string, so the string comparisons below are
    sound (ISO-8601 in a fixed offset sorts chronologically).

    The three retention rules, from the design's "Retention cleanup queries":

    1. **Check-ins** older than 30 days are deleted.
    2. **Family voice notes** are deleted (file + row) only once ``played_at``
       is set *and* more than 7 days old. An unplayed note (``played_at IS
       NULL``) is never deleted by age — its clock has not started.
    3. **Talk-backs** are deleted (file + row) only once ``delivered_at`` is set
       *and* more than 7 days old.

    The on-disk audio file is removed before its row (a missing file is
    tolerated), so no path is ever left pointing at deleted bytes. Returns the
    total number of rows deleted. Logs a count only — no personal data, no
    paths.
    """
    checkin_cutoff = (now - CHECKIN_RETENTION).astimezone(timezone.utc).isoformat()
    voice_cutoff = (now - VOICE_RETENTION).astimezone(timezone.utc).isoformat()

    deleted = 0

    # 1. Check-ins older than 30 days.
    cur = conn.execute("DELETE FROM checkins WHERE ts_utc < ?", (checkin_cutoff,))
    deleted += cur.rowcount

    # 2. Family voice notes: played and older than 7 days. Remove the file
    #    first, then the row. Only kind='voice' rows have a media file; a played
    #    text message carries no audio but is still past its keep window, so the
    #    row is removed too (privacy: keep family messages only 7 days after
    #    playing). Unplayed rows are untouched (played_at IS NULL filtered out).
    expired_family = conn.execute(
        """
        SELECT id, media_path FROM family_messages
        WHERE played_at IS NOT NULL AND played_at < ?
        """,
        (voice_cutoff,),
    ).fetchall()
    for row in expired_family:
        _remove_file(row["media_path"])
        conn.execute("DELETE FROM family_messages WHERE id = ?", (row["id"],))
        deleted += 1

    # 3. Talk-backs: delivered and older than 7 days. Undelivered talk-backs
    #    (delivered_at IS NULL) have not started their clock and are kept.
    expired_talkbacks = conn.execute(
        """
        SELECT id, media_path FROM talkbacks
        WHERE delivered_at IS NOT NULL AND delivered_at < ?
        """,
        (voice_cutoff,),
    ).fetchall()
    for row in expired_talkbacks:
        _remove_file(row["media_path"])
        conn.execute("DELETE FROM talkbacks WHERE id = ?", (row["id"],))
        deleted += 1

    conn.commit()
    return deleted


def _run_cleanup(conn: sqlite3.Connection, settings: Settings) -> None:
    """Daily retention job: call :func:`cleanup`, logging and swallowing errors."""
    try:
        deleted = cleanup(conn, settings, datetime.now(timezone.utc))
        _log.info("retention_cleanup", extra={"fields": {"deleted": deleted}})
    except Exception:  # noqa: BLE001 - cleanup failure must not kill the scheduler
        _log.warning("retention_failed", extra={"fields": {"status": "skipped"}})


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

def register_jobs(
    scheduler: AsyncIOScheduler, conn: sqlite3.Connection, settings: Settings
) -> AsyncIOScheduler:
    """Register the four Hub jobs on ``scheduler``; return it for chaining.

    All triggers are expressed in UTC. ``replace_existing`` keeps the call
    idempotent so a restart does not stack duplicate jobs.
    """
    producer_hour, producer_minute = _producer_cron_fields(settings.programme_time)
    reset_hour, reset_minute = sgt_to_utc_cron(time(0, 0))

    scheduler.add_job(
        _tick,
        trigger=IntervalTrigger(minutes=5),
        args=[conn, settings],
        id=WATCHER_TICK_ID,
        replace_existing=True,
    )
    scheduler.add_job(
        _produce,
        trigger=CronTrigger(hour=producer_hour, minute=producer_minute),
        args=[conn, settings],
        id=PRODUCER_ID,
        replace_existing=True,
    )
    scheduler.add_job(
        _midnight_reset,
        trigger=CronTrigger(hour=reset_hour, minute=reset_minute),
        args=[conn, settings],
        id=MIDNIGHT_RESET_ID,
        replace_existing=True,
    )
    scheduler.add_job(
        _run_cleanup,
        trigger=CronTrigger(hour=reset_hour, minute=reset_minute),
        args=[conn, settings],
        id=RETENTION_ID,
        replace_existing=True,
    )
    return scheduler


def build_scheduler(
    conn: sqlite3.Connection, settings: Settings
) -> AsyncIOScheduler:
    """Create an :class:`AsyncIOScheduler` with the four Hub jobs registered.

    Returned un-started so the FastAPI lifespan (task 12.3) can ``start()`` it
    on the shared asyncio loop and ``shutdown()`` it on exit. The scheduler runs
    in UTC so every stored/next-run time is UTC.
    """
    scheduler = AsyncIOScheduler(timezone=timezone.utc)
    register_jobs(scheduler, conn, settings)
    return scheduler
