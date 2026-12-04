"""Unit tests for hub/scam.py (Feature: hub, task 9.5).

These are light example tests over temp files covering the tolerant JSON
shapes, the text/message fallback, deterministic same-ISO-week selection, and
the None results for missing/empty/malformed/zero-alert files. The full
property test for deterministic selection is the optional task 10.4.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from hub import scam


@dataclass
class _Settings:
    """Minimal stand-in exposing just the one setting scam.py reads."""

    scam_alerts_path: Path


def _write(tmp_path: Path, payload) -> _Settings:
    """Write *payload* (JSON-serialisable or raw str) and return Settings."""
    path = tmp_path / "alerts.json"
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload), encoding="utf-8")
    return _Settings(scam_alerts_path=path)


def test_array_shape_returns_selected_text(tmp_path: Path) -> None:
    settings = _write(
        tmp_path,
        [{"text": "zero"}, {"text": "one"}, {"text": "two"}],
    )
    # 2026-W01 -> index 1 % 3 == 1.
    day = date(2026, 1, 1)
    assert day.isocalendar()[1] == 1
    assert scam.fetch_line(settings, day) == "one"


def test_alerts_object_shape(tmp_path: Path) -> None:
    settings = _write(
        tmp_path,
        {"helpline": "1799", "alerts": [{"text": "a"}, {"text": "b"}]},
    )
    day = date(2026, 1, 1)  # ISO week 1 -> 1 % 2 == 1 -> "b"
    assert scam.fetch_line(settings, day) == "b"


def test_text_preferred_over_message(tmp_path: Path) -> None:
    settings = _write(tmp_path, [{"text": "spoken", "message": "ignored"}])
    assert scam.fetch_line(settings, date(2026, 1, 1)) == "spoken"


def test_message_fallback_when_text_absent(tmp_path: Path) -> None:
    settings = _write(tmp_path, [{"message": "fallback"}])
    assert scam.fetch_line(settings, date(2026, 1, 1)) == "fallback"


def test_same_iso_week_selects_same_alert(tmp_path: Path) -> None:
    settings = _write(
        tmp_path,
        [{"text": f"alert-{i}"} for i in range(8)],
    )
    # Mon 2026-01-05 and Sun 2026-01-11 are both ISO week 2 of 2026.
    monday = date(2026, 1, 5)
    sunday = date(2026, 1, 11)
    assert monday.isocalendar()[1] == sunday.isocalendar()[1] == 2
    line = scam.fetch_line(settings, monday)
    assert line == scam.fetch_line(settings, sunday)
    assert line == "alert-2"  # 2 % 8 == 2


def test_missing_file_returns_none(tmp_path: Path) -> None:
    settings = _Settings(scam_alerts_path=tmp_path / "does-not-exist.json")
    assert scam.fetch_line(settings, date(2026, 1, 1)) is None


def test_empty_file_returns_none(tmp_path: Path) -> None:
    settings = _write(tmp_path, "   \n  ")
    assert scam.fetch_line(settings, date(2026, 1, 1)) is None


def test_malformed_json_returns_none(tmp_path: Path) -> None:
    settings = _write(tmp_path, "{not valid json,,,")
    assert scam.fetch_line(settings, date(2026, 1, 1)) is None


def test_zero_alerts_returns_none(tmp_path: Path) -> None:
    assert scam.fetch_line(_write(tmp_path, []), date(2026, 1, 1)) is None
    assert scam.fetch_line(_write(tmp_path, {"alerts": []}), date(2026, 1, 1)) is None


def test_wrong_top_level_shape_returns_none(tmp_path: Path) -> None:
    settings = _write(tmp_path, {"no_alerts_key": True})
    assert scam.fetch_line(settings, date(2026, 1, 1)) is None


def test_selected_alert_without_spoken_text_returns_none(tmp_path: Path) -> None:
    settings = _write(tmp_path, [{"id": "no-text-here"}])
    assert scam.fetch_line(settings, date(2026, 1, 1)) is None



def test_text_en_fallback_when_text_and_message_absent(tmp_path: Path) -> None:
    # The bundled mcp/scam-alerts/alerts.json uses text_en.
    settings = _write(tmp_path, [{"text_en": "english"}])
    assert scam.fetch_line(settings, date(2026, 1, 1)) == "english"


def test_text_and_message_win_over_text_en(tmp_path: Path) -> None:
    settings = _write(tmp_path, [{"text": "t", "message": "m", "text_en": "e"}])
    assert scam.fetch_line(settings, date(2026, 1, 1)) == "t"
    settings = _write(tmp_path, [{"message": "m", "text_en": "e"}])
    assert scam.fetch_line(settings, date(2026, 1, 1)) == "m"


def test_real_repo_alerts_file_voices_a_line() -> None:
    settings = _Settings(scam_alerts_path=Path("mcp/scam-alerts/alerts.json"))
    line = scam.fetch_line(settings, date(2026, 1, 12))
    assert isinstance(line, str) and line.strip()
