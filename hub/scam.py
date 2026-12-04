"""
hub/scam.py

Scam-alert-of-the-week source for the daily programme.

This reads the local ``mcp/scam-alerts/alerts.json`` file straight from disk
(the ``scam_alerts_path`` setting). It is NOT an MCP call: the Hub calls no MCP
server. One alert is chosen deterministically per ISO week, so every day in the
same ISO week voices the same warning.

The returned value is an English source line; the producer translates it with
Amazon Translate and synthesises it with Polly, exactly like the weather and
news lines. Like ``weather.py`` and ``news.py``, this returns ``None`` on any
failure (missing, unreadable, empty, or malformed file, or zero alerts) so the
producer skips only the scam segment and still builds the rest of the programme.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

from .timeutil import SGT


def _alerts_from(data: Any) -> list[dict] | None:
    """Pull the list of alert objects out of a tolerant JSON shape.

    Accepts either a top-level JSON array of alert objects, or a JSON object
    with an ``alerts`` array. Returns ``None`` when the shape is neither.
    """
    if isinstance(data, list):
        candidate = data
    elif isinstance(data, dict):
        candidate = data.get("alerts")
    else:
        return None

    if not isinstance(candidate, list):
        return None
    # Keep only dict entries; anything else is not a usable alert object.
    alerts = [item for item in candidate if isinstance(item, dict)]
    return alerts or None


def _spoken_text(alert: dict) -> str | None:
    """Read the spoken text from an alert, preferring ``text`` over ``message``.

    Returns ``None`` when neither field holds a non-empty string.
    """
    for field in ("text", "message", "text_en"):
        value = alert.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def fetch_line(settings, day: date | None = None) -> str | None:
    """Return the English scam-alert line for *day*'s ISO week, or ``None``.

    The alert is chosen deterministically: ``index = ISO-week mod alert-count``,
    where the ISO week comes from *day* (an SGT calendar date). When *day* is
    ``None``, today in SGT is used. Two dates in the same ISO week always select
    the same alert.

    Returns ``None`` if the file is missing, unreadable, empty, malformed, holds
    no usable alerts, or the selected alert has no spoken text, so the producer
    skips only the scam segment.
    """
    if day is None:
        from datetime import datetime

        day = datetime.now(SGT).date()

    try:
        raw = Path(settings.scam_alerts_path).read_text(encoding="utf-8")
    except OSError:
        # Missing or unreadable file.
        return None

    if not raw.strip():
        # Empty file.
        return None

    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        # Malformed JSON.
        return None

    alerts = _alerts_from(data)
    if not alerts:
        return None

    iso_week = day.isocalendar()[1]
    index = iso_week % len(alerts)
    return _spoken_text(alerts[index])
