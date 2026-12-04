"""Shared pytest fixtures for the Hub test suite.

These are deliberately small, hermetic stubs. Later tasks extend them (and add
new ones) as each component lands: the db layer (task 3), the watcher and its
Telegram spy (task 4), the media/AWS/HTTP boundaries (task 9), and so on.

Design goals (see design.md "tests/"):
- No network access and no real secrets.
- A temporary SQLite path, isolated per test.
- A fake UTC clock so time-dependent logic is deterministic.
- Spy placeholders for the external boundaries (AWS Polly/Translate, the
  ffmpeg binary, HTTP, and Telegram) so sends and calls can be asserted and
  never leave the process.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# Temporary SQLite path
# ---------------------------------------------------------------------------

@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """An isolated, non-existent SQLite file path inside a temp directory.

    The db layer (task 3) initialises the schema at this path; each test gets a
    fresh file so nothing leaks between tests.
    """
    return tmp_path / "hub.db"


@pytest.fixture
def media_dir(tmp_path: Path) -> Path:
    """An isolated MEDIA_DIR with the programmes/ and talkback/ subfolders.

    Mirrors what ``config.load()`` creates at runtime (task 2.1).
    """
    root = tmp_path / "media"
    (root / "programmes").mkdir(parents=True)
    (root / "talkback").mkdir(parents=True)
    return root


# ---------------------------------------------------------------------------
# Fake UTC clock
# ---------------------------------------------------------------------------

class FakeClock:
    """A controllable UTC clock for deterministic time-dependent tests.

    All datetimes it hands out are timezone-aware (UTC), so code under test
    never receives a naive datetime (design: "evaluate never sees a naive
    datetime").
    """

    def __init__(self, start: datetime | None = None) -> None:
        if start is None:
            start = datetime(2026, 1, 18, 0, 0, tzinfo=timezone.utc)
        if start.tzinfo is None:
            raise ValueError("FakeClock must be seeded with a timezone-aware datetime")
        self._now = start.astimezone(timezone.utc)

    def now(self) -> datetime:
        """Return the current fake time as a UTC-aware datetime."""
        return self._now

    def advance(self, **kwargs: float) -> datetime:
        """Move the clock forward (e.g. ``advance(minutes=5)``) and return now."""
        self._now = self._now + timedelta(**kwargs)
        return self._now

    def set(self, moment: datetime) -> datetime:
        """Jump the clock to an explicit UTC-aware moment and return now."""
        if moment.tzinfo is None:
            raise ValueError("FakeClock.set requires a timezone-aware datetime")
        self._now = moment.astimezone(timezone.utc)
        return self._now


@pytest.fixture
def clock() -> FakeClock:
    """A FakeClock seeded at a fixed UTC moment (SGT 08:00 on 2026-01-18)."""
    return FakeClock(datetime(2026, 1, 18, 0, 0, tzinfo=timezone.utc))


# ---------------------------------------------------------------------------
# External-boundary spy placeholders
# ---------------------------------------------------------------------------

class SpyRecorder:
    """A tiny call recorder shared by the boundary spies below.

    Each spy records ``(name, args, kwargs)`` tuples so a test can assert what
    was sent/called without any real I/O. Replace or extend these in the tasks
    that introduce the real boundaries.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []

    def record(self, name: str, *args: object, **kwargs: object) -> None:
        self.calls.append((name, args, kwargs))

    def names(self) -> list[str]:
        return [name for name, _, _ in self.calls]

    def reset(self) -> None:
        self.calls.clear()


@pytest.fixture
def telegram_spy() -> SpyRecorder:
    """Placeholder spy for outbound Telegram sends (task 4/7 flesh this out)."""
    return SpyRecorder()


@pytest.fixture
def aws_spy() -> SpyRecorder:
    """Placeholder spy for Amazon Polly/Translate calls (task 9.2)."""
    return SpyRecorder()


@pytest.fixture
def ffmpeg_spy() -> SpyRecorder:
    """Placeholder spy for ffmpeg media operations (task 9.1)."""
    return SpyRecorder()


@pytest.fixture
def http_spy() -> SpyRecorder:
    """Placeholder spy for outbound HTTP (weather/news sources, task 9.3/9.4)."""
    return SpyRecorder()
