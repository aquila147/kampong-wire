"""Unit tests for the Hub scheduler wiring (task 12.1).

**Feature: hub, task 12.1** — light unit coverage for the scheduler.

These assert the plain, reviewable facts about ``hub/scheduler.py``:

- the SGT -> UTC cron conversion (SGT is a fixed UTC+08:00),
- the producer runs 20 minutes before ``PROGRAMME_TIME`` in UTC,
- the four jobs register with the expected triggers, and
- the SGT-midnight reset clears both daily flags.

Everything is hermetic: a temp SQLite db, a minimal frozen ``Settings``, and an
``AsyncIOScheduler`` that is never started (we only inspect registered jobs).
The REQUIRED property tests for the midnight reset and Telegram-failure
containment live in tasks 12.4 / 12.5.
"""

from __future__ import annotations

from datetime import time, timezone
from pathlib import Path

import pytest

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from hub import db, scheduler
from hub.config import Settings


def _make_settings(programme_time: time = time(8, 0)) -> Settings:
    """A minimal frozen Settings; only ``programme_time`` matters to scheduling."""
    return Settings(
        radio_token=None,
        station_token=None,
        telegram_bot_token="unused",
        public_base_url="http://localhost",
        language="cantonese",
        programme_time=programme_time,
        news_rss_url=None,
        invite_family="x",
        invite_neighbour="y",
        invite_care="z",
        aws_region="ap-southeast-1",
        media_dir=Path("/tmp/media"),
        db_path=Path("/tmp/hub.db"),
        scam_alerts_path=Path("/tmp/alerts.json"),
        family_default_time=time(8, 0),
    )


# ---------------------------------------------------------------------------
# SGT -> UTC conversion
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "sgt, expected",
    [
        (time(0, 0), (16, 0)),    # 00:00 SGT -> 16:00 UTC (midnight reset)
        (time(8, 0), (0, 0)),     # 08:00 SGT -> 00:00 UTC
        (time(7, 40), (23, 40)),  # 07:40 SGT -> 23:40 UTC (wraps a day back)
        (time(12, 30), (4, 30)),  # 12:30 SGT -> 04:30 UTC
        (time(23, 59), (15, 59)),  # 23:59 SGT -> 15:59 UTC
    ],
)
def test_sgt_to_utc_cron(sgt: time, expected: tuple[int, int]) -> None:
    assert scheduler.sgt_to_utc_cron(sgt) == expected


def test_producer_fields_are_20_min_before_programme_in_utc() -> None:
    # 08:00 SGT programme -> build at 07:40 SGT -> 23:40 UTC.
    assert scheduler._producer_cron_fields(time(8, 0)) == (23, 40)


def test_producer_lead_crossing_the_hour() -> None:
    # 08:10 SGT -> build at 07:50 SGT -> 23:50 UTC.
    assert scheduler._producer_cron_fields(time(8, 10)) == (23, 50)


# ---------------------------------------------------------------------------
# Job registration
# ---------------------------------------------------------------------------

def test_registers_four_jobs_with_expected_triggers() -> None:
    sched = AsyncIOScheduler(timezone=timezone.utc)
    scheduler.register_jobs(sched, conn=None, settings=_make_settings())

    jobs = {job.id: job for job in sched.get_jobs()}
    assert set(jobs) == {
        scheduler.WATCHER_TICK_ID,
        scheduler.PRODUCER_ID,
        scheduler.MIDNIGHT_RESET_ID,
        scheduler.RETENTION_ID,
    }

    tick = jobs[scheduler.WATCHER_TICK_ID]
    assert isinstance(tick.trigger, IntervalTrigger)
    assert tick.trigger.interval.total_seconds() == 5 * 60

    producer_job = jobs[scheduler.PRODUCER_ID]
    assert isinstance(producer_job.trigger, CronTrigger)

    reset = jobs[scheduler.MIDNIGHT_RESET_ID]
    assert isinstance(reset.trigger, CronTrigger)

    retention = jobs[scheduler.RETENTION_ID]
    assert isinstance(retention.trigger, CronTrigger)


def _cron_field(trigger: CronTrigger, name: str) -> str:
    """Return the string form of a named cron field (e.g. 'hour', 'minute')."""
    for field in trigger.fields:
        if field.name == name:
            return str(field)
    raise AssertionError(f"no {name} field on trigger")


def test_producer_cron_fires_at_computed_utc_time() -> None:
    sched = AsyncIOScheduler(timezone=timezone.utc)
    scheduler.register_jobs(sched, conn=None, settings=_make_settings(time(8, 0)))
    trigger = sched.get_job(scheduler.PRODUCER_ID).trigger
    assert _cron_field(trigger, "hour") == "23"
    assert _cron_field(trigger, "minute") == "40"


def test_midnight_reset_cron_fires_at_1600_utc() -> None:
    sched = AsyncIOScheduler(timezone=timezone.utc)
    scheduler.register_jobs(sched, conn=None, settings=_make_settings())
    trigger = sched.get_job(scheduler.MIDNIGHT_RESET_ID).trigger
    assert _cron_field(trigger, "hour") == "16"
    assert _cron_field(trigger, "minute") == "0"


def test_build_scheduler_runs_in_utc_and_registers_jobs() -> None:
    sched = scheduler.build_scheduler(conn=None, settings=_make_settings())
    assert str(sched.timezone) == "UTC"
    assert len(sched.get_jobs()) == 4


# ---------------------------------------------------------------------------
# Midnight reset clears both daily flags
# ---------------------------------------------------------------------------

def test_midnight_reset_clears_both_daily_flags(db_path: Path) -> None:
    conn = db.init(db_path)
    db.set_flag(conn, "today_checked_in", True)
    db.set_flag(conn, "ladder_done_today", True)

    scheduler._midnight_reset(conn, _make_settings())

    flags = db.get_flags(conn)
    assert flags["today_checked_in"] is False
    assert flags["ladder_done_today"] is False


def test_cleanup_on_empty_db_deletes_nothing(db_path: Path) -> None:
    conn = db.init(db_path)
    from datetime import datetime

    assert scheduler.cleanup(conn, _make_settings(), datetime.now(timezone.utc)) == 0
