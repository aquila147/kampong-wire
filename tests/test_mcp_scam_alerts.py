"""Unit tests for the scam-alerts MCP server (network faked, file-backed).

Two tests: a normal week returns the warning plus a ``Source:`` line drawn from
the SAME alert, and a missing/malformed file returns the calm scam fallback
with no ``Source:`` line. The server folder has a hyphen, so we load it by file
path and call the tool function directly (no live stdio session).

Determinism: the server derives this week's alert index from
``ISO-week mod alert-count`` in two places (hub ``scam.fetch_line`` and the
server's own ``_source_url_for_week``). We use a single-alert file so the index
is always 0 regardless of the current week, which guarantees the warning and
the Source line come from the one and only alert.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib

import pytest

_SERVER_PATH = (
    pathlib.Path(__file__).resolve().parents[1]
    / "mcp" / "scam-alerts" / "server.py"
)


def _load_server():
    """Load mcp/scam-alerts/server.py as a module by file path."""
    spec = importlib.util.spec_from_file_location("scam_alerts_server", _SERVER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def server():
    return _load_server()


def _point_server_at(server, path: pathlib.Path) -> None:
    """Redirect every place the server resolves the alerts file to *path*.

    The server reads the file via its module-level ``_ALERTS_PATH`` (used by
    ``_source_url_for_week``) and via the settings shim ``_SETTINGS`` (used by
    ``hub.scam.fetch_line``). Both must point at the temp file.
    """
    server._ALERTS_PATH = path
    server._SETTINGS.scam_alerts_path = str(path)


def test_normal_returns_warning_and_matching_source(server, tmp_path, monkeypatch):
    """One alert with text_en and source_url yields warning + its Source line."""
    text_en = "Watch out for fake bank calls asking for your OTP."
    source_url = "https://www.scamalert.sg/example"
    alerts_file = tmp_path / "alerts.json"
    alerts_file.write_text(
        json.dumps({"alerts": [{"text_en": text_en, "source_url": source_url}]}),
        encoding="utf-8",
    )
    _point_server_at(server, alerts_file)

    result = server.get_weekly_scam_alert()

    assert isinstance(result, str) and result.strip()
    lines = result.split("\n")
    # First line is the warning (the alert's text_en); second is its Source.
    assert lines[0] == text_en
    assert f"Source: {source_url}" in lines
    # Both parts come from the same (only) alert in the file.
    assert result == f"{text_en}\nSource: {source_url}"


def test_malformed_file_returns_fallback_with_no_source(server, tmp_path):
    """A malformed file yields the calm fallback and no Source line."""
    bad_file = tmp_path / "alerts.json"
    bad_file.write_text("{ this is not valid json", encoding="utf-8")
    _point_server_at(server, bad_file)

    result = server.get_weekly_scam_alert()

    assert isinstance(result, str) and result.strip()
    assert result == server.SCAM_FALLBACK
    assert result == "There is no scam warning to share today."
    assert "Source:" not in result
