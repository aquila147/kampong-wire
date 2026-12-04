"""Typed settings loader for the Hub.

All secrets and configuration come from environment variables (Requirement 25);
no secret value ever appears in this source file. ``load()`` reads ``os.environ``
(optionally seeding it from a ``.env`` file), validates the required values,
creates the media subdirectories, and returns a frozen :class:`Settings`.

Paths and times:

- ``MEDIA_DIR`` defaults to ``hub/media`` and ``HUB_DB`` to ``hub/hub.db``,
  both resolved relative to the repository root.
- ``scam_alerts_path`` defaults to the repo-relative ``mcp/scam-alerts/alerts.json``.
  It is a plain local file, not a secret, so it has no environment variable.
- ``PROGRAMME_TIME`` and the family default check-in time are SGT wall-clock
  times parsed as ``HH:MM`` (seconds optional).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import time
from pathlib import Path

# Repository root: this file lives at <repo>/hub/config.py.
REPO_ROOT = Path(__file__).resolve().parent.parent

# Repo-relative default for the local scam-alert file (not a secret, no env var).
DEFAULT_SCAM_ALERTS_PATH = REPO_ROOT / "mcp" / "scam-alerts" / "alerts.json"

# Default SGT check-in time used before the family sets their own.
DEFAULT_FAMILY_TIME = time(8, 0)


class ConfigError(ValueError):
    """Raised when a required configuration value is missing or malformed."""


@dataclass(frozen=True)
class Settings:
    """Immutable, fully validated Hub configuration."""

    radio_token: str | None  # RADIO_TOKEN (optional)
    station_token: str | None  # STATION_TOKEN (optional)
    telegram_bot_token: str  # TELEGRAM_BOT_TOKEN (required)
    public_base_url: str  # PUBLIC_BASE_URL (required, no trailing slash)
    language: str  # LANGUAGE: "cantonese" | "mandarin"
    programme_time: time  # PROGRAMME_TIME, parsed "HH:MM" SGT wall time
    news_rss_url: str | None  # NEWS_RSS_URL
    invite_family: str  # INVITE_FAMILY
    invite_neighbour: str  # INVITE_NEIGHBOUR
    invite_care: str  # INVITE_CARE
    aws_region: str  # AWS_REGION (+ AWS creds read by boto3 from env)
    media_dir: Path  # MEDIA_DIR, default hub/media
    db_path: Path  # HUB_DB, default hub/hub.db
    scam_alerts_path: Path  # default mcp/scam-alerts/alerts.json (repo-relative)
    family_default_time: time  # family-set default check-in time, SGT


def _load_dotenv(path: Path) -> None:
    """Seed ``os.environ`` from a simple ``.env`` file if one exists.

    Only fills variables that are not already set, so real environment
    variables always win. Lines are ``KEY=value``; ``#`` comments and blank
    lines are ignored. Surrounding quotes on the value are stripped. This is a
    deliberately tiny parser to avoid an extra dependency.
    """
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _required(name: str) -> str:
    """Return a required environment value or raise :class:`ConfigError`."""
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"Missing required environment variable: {name}")
    return value


def _optional(name: str) -> str | None:
    """Return a trimmed optional value, or ``None`` when unset/empty."""
    value = os.environ.get(name, "").strip()
    return value or None


def _parse_sgt_time(value: str, *, field: str) -> time:
    """Parse an ``HH:MM`` (seconds optional) SGT wall-clock time.

    Raises :class:`ConfigError` on anything that is not a valid 24-hour time.
    """
    parts = value.strip().split(":")
    if len(parts) not in (2, 3):
        raise ConfigError(f"{field} must be HH:MM (24-hour), got: {value!r}")
    try:
        hour = int(parts[0])
        minute = int(parts[1])
        second = int(parts[2]) if len(parts) == 3 else 0
    except ValueError:
        raise ConfigError(f"{field} must be numeric HH:MM, got: {value!r}") from None
    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
        raise ConfigError(f"{field} is out of range, got: {value!r}")
    return time(hour, minute, second)


def load(*, dotenv_path: Path | None = None) -> Settings:
    """Read, validate, and return the Hub :class:`Settings`.

    Reads ``os.environ`` (optionally seeded from a ``.env`` file), validates the
    required values, defaults paths relative to the repository root, ensures the
    media subdirectories exist, and returns a frozen :class:`Settings`.
    """
    _load_dotenv(dotenv_path or (REPO_ROOT / ".env"))

    telegram_bot_token = _required("TELEGRAM_BOT_TOKEN")

    public_base_url = _required("PUBLIC_BASE_URL")
    if public_base_url.endswith("/"):
        raise ConfigError("PUBLIC_BASE_URL must not have a trailing slash")

    programme_time = _parse_sgt_time(
        os.environ.get("PROGRAMME_TIME", "").strip() or "08:00",
        field="PROGRAMME_TIME",
    )
    family_default_time = _parse_sgt_time(
        os.environ.get("FAMILY_DEFAULT_TIME", "").strip()
        or DEFAULT_FAMILY_TIME.strftime("%H:%M"),
        field="FAMILY_DEFAULT_TIME",
    )

    media_dir_raw = os.environ.get("MEDIA_DIR", "").strip()
    media_dir = Path(media_dir_raw) if media_dir_raw else REPO_ROOT / "hub" / "media"
    if not media_dir.is_absolute():
        media_dir = (REPO_ROOT / media_dir).resolve()

    db_raw = os.environ.get("HUB_DB", "").strip()
    db_path = Path(db_raw) if db_raw else REPO_ROOT / "hub" / "hub.db"
    if not db_path.is_absolute():
        db_path = (REPO_ROOT / db_path).resolve()

    # Create the media subdirectories if missing (Requirement 25.4).
    (media_dir / "programmes").mkdir(parents=True, exist_ok=True)
    (media_dir / "talkback").mkdir(parents=True, exist_ok=True)

    return Settings(
        radio_token=_optional("RADIO_TOKEN"),
        station_token=_optional("STATION_TOKEN"),
        telegram_bot_token=telegram_bot_token,
        public_base_url=public_base_url,
        language=(os.environ.get("LANGUAGE", "").strip() or "cantonese").lower(),
        programme_time=programme_time,
        news_rss_url=_optional("NEWS_RSS_URL"),
        invite_family=_required("INVITE_FAMILY"),
        invite_neighbour=_required("INVITE_NEIGHBOUR"),
        invite_care=_required("INVITE_CARE"),
        aws_region=os.environ.get("AWS_REGION", "").strip() or "ap-southeast-1",
        media_dir=media_dir,
        db_path=db_path,
        scam_alerts_path=DEFAULT_SCAM_ALERTS_PATH,
        family_default_time=family_default_time,
    )
