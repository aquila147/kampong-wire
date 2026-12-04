"""scam-alerts MCP server: this week's scam warning plus an official source.

A thin FastMCP adapter over ``hub/scam.py``. The spoken warning always comes
from ``scam.fetch_line`` (the authoritative Hub line), so this server and the
Hub never diverge on which alert is this week's. To attach the official source
link, we re-select the SAME ISO-week alert from the SAME file using scam's own
helpers and the same selection math, then read its ``source_url``.

Every path returns a calm, non-empty string and never raises
(Requirements 2.1-2.5, 4.1, 4.2, 4.3).
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))  # repo root

import json
import types
from datetime import datetime

from mcp.server.fastmcp import FastMCP

from hub import scam

# Calm fallback used whenever there is no warning to share: fetch_line returns
# None/empty, the file is missing/malformed, or anything raises. No Source line.
# Requirements 2.5, 4.1, 4.2.
SCAM_FALLBACK = "There is no scam warning to share today."

# The alerts file lives beside this server (mcp/scam-alerts/alerts.json).
_ALERTS_PATH = pathlib.Path(__file__).with_name("alerts.json")

# Minimal settings shim: scam.fetch_line reads only `scam_alerts_path`.
# We do NOT call hub.config.load(); we build only what the source needs.
_SETTINGS = types.SimpleNamespace(scam_alerts_path=str(_ALERTS_PATH))

mcp = FastMCP("scam-alerts")


def _source_url_for_week() -> str | None:
    """Return the ``source_url`` of this ISO week's alert, or ``None``.

    Re-selects the SAME alert that ``scam.fetch_line`` picks, staying in
    lockstep: it reads and parses the same file via scam's own helpers and
    applies the identical selection math (``index = ISO-week mod alert-count``,
    ISO week from today in SGT). Any failure yields ``None`` so the caller
    simply omits the Source line. This function never raises.
    """
    try:
        raw = _ALERTS_PATH.read_text(encoding="utf-8")
        alerts = scam._alerts_from(json.loads(raw))
        if not alerts:
            return None
        iso_week = datetime.now(scam.SGT).date().isocalendar()[1]
        index = iso_week % len(alerts)
        url = alerts[index].get("source_url")
        if isinstance(url, str) and url.strip():
            return url.strip()
        return None
    except Exception:
        return None


def get_weekly_scam_alert() -> str:
    """Return this week's spoken scam warning, with an official source line.

    The warning is the authoritative Hub line from ``scam.fetch_line``. When a
    warning exists and the same ISO-week alert has a ``source_url``, the result
    is two newline-joined lines: the warning, then ``Source: <url>``. When the
    warning exists but there is no source, only the warning is returned (no
    empty ``Source:`` line). On any failure, or when there is no warning, the
    calm fallback is returned with no Source line. This function never raises
    and never returns an empty or whitespace-only string
    (Requirements 2.1-2.5, 4.1, 4.2).
    """
    try:
        warning = scam.fetch_line(_SETTINGS)
        if not warning or not warning.strip():
            return SCAM_FALLBACK

        url = _source_url_for_week()
        if url:
            return f"{warning}\nSource: {url}"
        return warning
    except Exception:
        return SCAM_FALLBACK


# Register the plain function as the MCP tool. We register the undecorated
# implementation (rather than reassigning the name) so tests can import and
# call `get_weekly_scam_alert` directly without an MCP session.
mcp.tool()(get_weekly_scam_alert)


if __name__ == "__main__":
    mcp.run()  # FastMCP defaults to stdio transport
