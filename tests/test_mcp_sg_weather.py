"""Unit tests for the sg-weather MCP server (network faked).

Two tests: a normal line with a hot forecast high includes the stay-cool
sentence, and a missing Hub line returns the calm weather fallback. The server
folder has a hyphen in its name, so we load it by file path. We call the tool
function directly (no live stdio session) and fake the network by
monkeypatching the server module's bound ``weather.fetch_line`` and its local
high-reading helper, so no HTTP ever happens.
"""

from __future__ import annotations

import importlib.util
import pathlib

import pytest

_SERVER_PATH = (
    pathlib.Path(__file__).resolve().parents[1]
    / "mcp" / "sg-weather" / "server.py"
)


def _load_server():
    """Load mcp/sg-weather/server.py as a module by file path."""
    spec = importlib.util.spec_from_file_location("sg_weather_server", _SERVER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def server():
    return _load_server()


def test_normal_line_with_hot_high_includes_stay_cool(server, monkeypatch):
    """A real Hub line plus a high >= 33 appends the stay-cool reminder."""
    hub_line = "Today will be sunny, between 27 and 34 degrees."
    # Patch the name as bound in the SERVER module, not the hub module globally.
    monkeypatch.setattr(server.weather, "fetch_line", lambda: hub_line)
    monkeypatch.setattr(server, "_read_forecast_high", lambda: 34)

    result = server.get_today_weather()

    assert isinstance(result, str) and result.strip()
    assert result.startswith(hub_line)
    assert "Please stay cool and drink plenty of water." in result


def test_no_hub_line_returns_weather_fallback(server, monkeypatch):
    """fetch_line -> None yields the calm, non-empty weather fallback."""
    monkeypatch.setattr(server.weather, "fetch_line", lambda: None)
    # Guard: even if reached, the high read must not touch the network.
    monkeypatch.setattr(server, "_read_forecast_high", lambda: None)

    result = server.get_today_weather()

    assert isinstance(result, str) and result.strip()
    assert result == server.WEATHER_FALLBACK
    assert result == "The weather report is not ready today."
