"""Weather content source for the daily Programme.

Fetches Singapore's 24-hour weather forecast directly from the official
data.gov.sg API (Requirement 19.1) and renders it as one short, warm English
line suitable for Ah Ma, for example::

    "Today will be partly cloudy, between 25 and 32 degrees."

The returned line is English *source* text: the Producer translates and
synthesises it into her language with Amazon Translate and Polly later. This
module does no translation and no TTS.

Graceful degradation (Requirement 19.2): any failure at all — network error,
timeout, a non-200 response, missing or malformed JSON, an empty forecast — is
swallowed and reported as ``None``, so the Producer simply omits the weather
segment and still builds the rest of the Programme. This module never raises.
"""

from __future__ import annotations

from typing import Any

import httpx

from .logging_setup import get_logger

_log = get_logger("weather")

# Official data.gov.sg 24-hour weather forecast endpoint. The v1 response places
# the island-wide outlook under items[0].general with a forecast phrase and a
# low/high temperature range in degrees Celsius.
FORECAST_URL = "https://api.data.gov.sg/v1/environment/24-hour-weather-forecast"

# Keep the fetch short: the Producer runs on a schedule and must not hang on a
# slow source. On timeout we degrade to no weather segment.
_TIMEOUT_SECONDS = 8.0


def fetch_line(settings: Any = None) -> str | None:
    """Return one spoken English weather line, or ``None`` on any failure.

    ``settings`` is accepted for a uniform source signature (mirroring the
    other content sources) but is not required here; the endpoint needs no
    configuration. Any exception or unexpected payload yields ``None``.
    """
    try:
        response = httpx.get(FORECAST_URL, timeout=_TIMEOUT_SECONDS)
    except httpx.HTTPError:
        _log.info("weather_skipped", extra={"fields": {"source": "weather", "reason": "network"}})
        return None

    if response.status_code != 200:
        _log.info("weather_skipped", extra={"fields": {"source": "weather", "reason": "status"}})
        return None

    try:
        payload = response.json()
    except ValueError:
        _log.info("weather_skipped", extra={"fields": {"source": "weather", "reason": "parse"}})
        return None

    line = _line_from_payload(payload)
    if line is None:
        _log.info("weather_skipped", extra={"fields": {"source": "weather", "reason": "empty"}})
    return line


def _line_from_payload(payload: Any) -> str | None:
    """Build the spoken line from a parsed data.gov.sg payload.

    Returns ``None`` whenever the pieces we need are missing or not the shape
    we expect, so the caller degrades gracefully. The forecast phrase is
    required; the temperature range is included only when both ends are
    present and sensible.
    """
    if not isinstance(payload, dict):
        return None

    items = payload.get("items")
    if not isinstance(items, list) or not items:
        return None

    general = items[0].get("general") if isinstance(items[0], dict) else None
    if not isinstance(general, dict):
        return None

    forecast = general.get("forecast")
    if not isinstance(forecast, str) or not forecast.strip():
        return None

    phrase = _humanise_forecast(forecast)
    temperature_clause = _temperature_clause(general.get("temperature"))

    if temperature_clause:
        return f"Today will be {phrase}, {temperature_clause}."
    return f"Today will be {phrase}."


def _humanise_forecast(forecast: str) -> str:
    """Lower-case the forecast phrase so it reads naturally mid-sentence.

    data.gov.sg uses title case like "Partly Cloudy (Day)" or "Thundery
    Showers". We drop the parenthetical time-of-day note and lower-case the
    rest, so the sentence reads "Today will be partly cloudy, ...".
    """
    text = forecast.strip()
    if "(" in text:
        text = text.split("(", 1)[0].strip()
    return text.lower()


def _temperature_clause(temperature: Any) -> str | None:
    """Render "between 24 and 34 degrees" from the low/high pair, or ``None``.

    Both ends must be present and numeric; if the data is partial or odd we
    simply omit the temperature and keep the forecast phrase.
    """
    if not isinstance(temperature, dict):
        return None

    low = temperature.get("low")
    high = temperature.get("high")
    if not isinstance(low, (int, float)) or not isinstance(high, (int, float)):
        return None
    if isinstance(low, bool) or isinstance(high, bool):
        return None

    low_i = round(low)
    high_i = round(high)
    if low_i > high_i:
        low_i, high_i = high_i, low_i
    return f"between {low_i} and {high_i} degrees"
