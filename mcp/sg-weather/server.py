"""sg-weather MCP server: today's Singapore weather as one warm spoken line.

A thin FastMCP adapter over ``hub/weather.py``. The spoken line always comes
from ``weather.fetch_line`` (the authoritative Hub line), so this server and
the Hub never diverge. The only extra shaping is the stay-cool reminder, which
needs the numeric forecast high; since the Hub line does not expose it, we make
one small, guarded read of the same data.gov.sg endpoint for the high alone.

Every path returns a calm, non-empty string and never raises
(Requirements 4.1, 4.2, 4.3).
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))  # repo root

import httpx
from mcp.server.fastmcp import FastMCP

from hub import weather

# Calm fallback used whenever the weather source is unavailable
# (fetch_line returns None/empty, or anything raises). Requirement 1.5, 4.2.
WEATHER_FALLBACK = "The weather report is not ready today."

# Threshold (degrees Celsius) at and above which we add the stay-cool reminder.
_STAY_COOL_HIGH = 33
_STAY_COOL_SENTENCE = "Please stay cool and drink plenty of water."

# Short timeout: the one extra read must not hang the programme build.
_HIGH_READ_TIMEOUT = 8.0

mcp = FastMCP("sg-weather")


def _read_forecast_high() -> float | None:
    """Return today's forecast high in degrees, or ``None`` if unknown.

    Reads ``items[0].general.temperature.high`` from the same endpoint the Hub
    uses (``weather.FORECAST_URL``). Any missing/non-numeric high, a bool, or
    any exception at all is treated as unknown so the caller simply omits the
    stay-cool sentence. This function never raises.
    """
    try:
        response = httpx.get(weather.FORECAST_URL, timeout=_HIGH_READ_TIMEOUT)
        payload = response.json()
        high = payload["items"][0]["general"]["temperature"]["high"]
        # Reject bool (a subclass of int) and anything non-numeric.
        if isinstance(high, bool) or not isinstance(high, (int, float)):
            return None
        return high
    except Exception:
        return None


def get_today_weather() -> str:
    """Return one warm spoken weather line, with an optional stay-cool reminder.

    The spoken line is the authoritative Hub line from ``weather.fetch_line``.
    When there is a real line and the forecast high is >= 33 degrees, one extra
    sentence reminds her to stay cool. On any failure the calm fallback is
    returned. This function never raises and never returns an empty or
    whitespace-only string (Requirements 1.1-1.5, 4.1, 4.2).
    """
    try:
        line = weather.fetch_line()
        if not line or not line.strip():
            return WEATHER_FALLBACK

        # The stay-cool read is only relevant when there IS a real line.
        high = _read_forecast_high()
        if high is not None and high >= _STAY_COOL_HIGH:
            return f"{line} {_STAY_COOL_SENTENCE}"
        return line
    except Exception:
        return WEATHER_FALLBACK


# Register the plain function as the MCP tool. We register the undecorated
# implementation (rather than reassigning the name) so tests can import and
# call `get_today_weather` directly without an MCP session.
mcp.tool()(get_today_weather)


if __name__ == "__main__":
    mcp.run()  # FastMCP defaults to stdio transport
