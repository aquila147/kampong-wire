"""Tests for the typed settings loader (hub/config.py, task 2.1).

Covers Requirements 25.1 (read from env), 25.2 (no secrets in source), and
25.4 (MEDIA_DIR default with programmes/ and talkback/ subdirectories), plus
the validation rules from design.md: required TELEGRAM_BOT_TOKEN and
PUBLIC_BASE_URL (no trailing slash), SGT wall-time parsing, and the
repo-relative scam-alerts path.

Both example-based tests and a property-based test are included.
"""

from __future__ import annotations

from datetime import time
from pathlib import Path

import pytest
from hypothesis import given, strategies as st

from hub import config
from hub.config import ConfigError, Settings


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _set_valid_env(monkeypatch: pytest.MonkeyPatch, media_dir: Path, db_path: Path,
                   **overrides: str) -> None:
    """Populate os.environ with a complete, valid configuration."""
    env = {
        "TELEGRAM_BOT_TOKEN": "env-token-not-in-source",
        "PUBLIC_BASE_URL": "https://example.test",
        "LANGUAGE": "cantonese",
        "PROGRAMME_TIME": "08:30",
        "INVITE_FAMILY": "fam-code",
        "INVITE_NEIGHBOUR": "nbr-code",
        "INVITE_CARE": "care-code",
        "MEDIA_DIR": str(media_dir),
        "HUB_DB": str(db_path),
    }
    env.update(overrides)
    # Clear anything that could leak in from a real environment / .env.
    for key in [
        "RADIO_TOKEN", "STATION_TOKEN", "NEWS_RSS_URL", "AWS_REGION",
        "FAMILY_DEFAULT_TIME",
    ]:
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def no_dotenv(tmp_path: Path) -> Path:
    """A dotenv path that does not exist, so load() reads only os.environ."""
    return tmp_path / "nonexistent.env"


# ---------------------------------------------------------------------------
# Example-based tests
# ---------------------------------------------------------------------------

def test_load_valid_settings(monkeypatch, tmp_path, no_dotenv):
    media_dir = tmp_path / "media"
    db_path = tmp_path / "hub.db"
    _set_valid_env(monkeypatch, media_dir, db_path)

    settings = config.load(dotenv_path=no_dotenv)

    assert isinstance(settings, Settings)
    assert settings.telegram_bot_token == "env-token-not-in-source"
    assert settings.public_base_url == "https://example.test"
    assert settings.language == "cantonese"
    assert settings.programme_time == time(8, 30)
    assert settings.media_dir == media_dir.resolve()
    assert settings.db_path == db_path.resolve()


def test_media_subdirectories_created(monkeypatch, tmp_path, no_dotenv):
    media_dir = tmp_path / "fresh-media"
    _set_valid_env(monkeypatch, media_dir, tmp_path / "hub.db")
    assert not media_dir.exists()

    settings = config.load(dotenv_path=no_dotenv)

    assert (settings.media_dir / "programmes").is_dir()
    assert (settings.media_dir / "talkback").is_dir()


def test_media_dir_defaults_to_hub_media(monkeypatch, tmp_path, no_dotenv):
    # No MEDIA_DIR / HUB_DB set -> repo-relative defaults.
    _set_valid_env(monkeypatch, tmp_path / "media", tmp_path / "hub.db")
    monkeypatch.delenv("MEDIA_DIR", raising=False)
    monkeypatch.delenv("HUB_DB", raising=False)

    settings = config.load(dotenv_path=no_dotenv)

    assert settings.media_dir == config.REPO_ROOT / "hub" / "media"
    assert settings.db_path == config.REPO_ROOT / "hub" / "hub.db"


def test_missing_telegram_token_raises(monkeypatch, tmp_path, no_dotenv):
    _set_valid_env(monkeypatch, tmp_path / "media", tmp_path / "hub.db")
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    with pytest.raises(ConfigError, match="TELEGRAM_BOT_TOKEN"):
        config.load(dotenv_path=no_dotenv)


def test_missing_public_base_url_raises(monkeypatch, tmp_path, no_dotenv):
    _set_valid_env(monkeypatch, tmp_path / "media", tmp_path / "hub.db")
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    with pytest.raises(ConfigError, match="PUBLIC_BASE_URL"):
        config.load(dotenv_path=no_dotenv)


def test_trailing_slash_public_base_url_raises(monkeypatch, tmp_path, no_dotenv):
    _set_valid_env(monkeypatch, tmp_path / "media", tmp_path / "hub.db",
                   PUBLIC_BASE_URL="https://example.test/")
    with pytest.raises(ConfigError, match="trailing slash"):
        config.load(dotenv_path=no_dotenv)


def test_bad_programme_time_raises(monkeypatch, tmp_path, no_dotenv):
    _set_valid_env(monkeypatch, tmp_path / "media", tmp_path / "hub.db",
                   PROGRAMME_TIME="25:61")
    with pytest.raises(ConfigError, match="PROGRAMME_TIME"):
        config.load(dotenv_path=no_dotenv)


def test_scam_alerts_path_is_repo_relative(monkeypatch, tmp_path, no_dotenv):
    _set_valid_env(monkeypatch, tmp_path / "media", tmp_path / "hub.db")
    settings = config.load(dotenv_path=no_dotenv)
    assert settings.scam_alerts_path == config.REPO_ROOT / "mcp" / "scam-alerts" / "alerts.json"


def test_optional_values_default_to_none(monkeypatch, tmp_path, no_dotenv):
    _set_valid_env(monkeypatch, tmp_path / "media", tmp_path / "hub.db")
    settings = config.load(dotenv_path=no_dotenv)
    assert settings.radio_token is None
    assert settings.station_token is None
    assert settings.news_rss_url is None


def test_dotenv_does_not_override_real_env(monkeypatch, tmp_path):
    # A .env file supplies a value, but os.environ already has one: env wins.
    dotenv = tmp_path / ".env"
    dotenv.write_text("PUBLIC_BASE_URL=https://from-dotenv.test\n", encoding="utf-8")
    _set_valid_env(monkeypatch, tmp_path / "media", tmp_path / "hub.db",
                   PUBLIC_BASE_URL="https://from-env.test")
    settings = config.load(dotenv_path=dotenv)
    assert settings.public_base_url == "https://from-env.test"


def test_no_secret_values_in_source():
    """Requirement 25.2: the source must not embed any secret value."""
    source = Path(config.__file__).read_text(encoding="utf-8")
    # Env var names are expected; actual tokens/keys are not.
    assert "AKIA" not in source  # AWS access key id prefix
    assert "bot" + "123" not in source  # no telegram token literals


# ---------------------------------------------------------------------------
# Property-based test: any valid HH:MM round-trips to the right time
# ---------------------------------------------------------------------------

@given(
    hour=st.integers(min_value=0, max_value=23),
    minute=st.integers(min_value=0, max_value=59),
)
def test_programme_time_parses_any_valid_clock(hour, minute):
    import os
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        env = {
            "TELEGRAM_BOT_TOKEN": "env-token-not-in-source",
            "PUBLIC_BASE_URL": "https://example.test",
            "INVITE_FAMILY": "fam-code",
            "INVITE_NEIGHBOUR": "nbr-code",
            "INVITE_CARE": "care-code",
            "MEDIA_DIR": str(tmp_path / "media"),
            "HUB_DB": str(tmp_path / "hub.db"),
            "PROGRAMME_TIME": f"{hour:02d}:{minute:02d}",
        }
        saved = {k: os.environ.get(k) for k in env}
        try:
            os.environ.update(env)
            settings = config.load(dotenv_path=tmp_path / "nonexistent.env")
            assert settings.programme_time == time(hour, minute)
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
