"""Tests for the weather source (hub/weather.py, task 9.3).

These cover what the Producer relies on (Requirements 19.1, 19.2):

1. Happy path: the data.gov.sg 24-hour forecast becomes one short, warm
   English spoken line with the forecast phrase and temperature range.
2. ``None`` on any failure — network error, non-200 status, a JSON parse
   error, or an empty/misshaped payload — so the Producer omits only the
   weather segment and still builds the Programme.

The test is hermetic: ``weather.httpx.get`` is monkeypatched, so nothing
touches the network and it runs offline.
"""

from __future__ import annotations

import pytest

from hub import weather


# ---------------------------------------------------------------------------
# Helpers / fakes
# ---------------------------------------------------------------------------

class _FakeResponse:
    """Just enough of an httpx.Response for weather.fetch_line."""

    def __init__(self, *, status_code: int = 200, payload=None, bad_json: bool = False):
        self.status_code = status_code
        self._payload = payload
        self._bad_json = bad_json

    def json(self):
        if self._bad_json:
            raise ValueError("not json")
        return self._payload


def _patch_http(monkeypatch: pytest.MonkeyPatch, response_or_exc) -> None:
    """Patch httpx.get to return a fake response or raise."""
    def fake_get(*_args, **_kwargs):
        if isinstance(response_or_exc, Exception):
            raise response_or_exc
        return response_or_exc

    monkeypatch.setattr(weather.httpx, "get", fake_get)


def _payload(forecast: str, low, high) -> dict:
    """Build a data.gov.sg-shaped payload with the fields weather.py reads."""
    return {
        "items": [
            {
                "general": {
                    "forecast": forecast,
                    "temperature": {"low": low, "high": high},
                }
            }
        ],
        "api_info": {"status": "healthy"},
    }


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------

def test_returns_spoken_line_with_forecast_and_range(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_http(monkeypatch, _FakeResponse(payload=_payload("Partly Cloudy (Day)", 25, 32)))

    line = weather.fetch_line()

    assert line == "Today will be partly cloudy, between 25 and 32 degrees."


def test_drops_time_of_day_note_and_lowercases(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_http(monkeypatch, _FakeResponse(payload=_payload("Thundery Showers", 24, 34)))

    assert weather.fetch_line() == "Today will be thundery showers, between 24 and 34 degrees."


def test_swaps_reversed_temperature_range(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_http(monkeypatch, _FakeResponse(payload=_payload("Cloudy", 33, 26)))

    assert weather.fetch_line() == "Today will be cloudy, between 26 and 33 degrees."


def test_line_without_temperature_when_range_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {"items": [{"general": {"forecast": "Fair"}}]}
    _patch_http(monkeypatch, _FakeResponse(payload=payload))

    assert weather.fetch_line() == "Today will be fair."


# ---------------------------------------------------------------------------
# None on any failure
# ---------------------------------------------------------------------------

def test_none_on_network_error(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    _patch_http(monkeypatch, httpx.ConnectError("connection refused"))
    assert weather.fetch_line() is None


def test_none_on_non_200(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_http(monkeypatch, _FakeResponse(status_code=503, payload={}))
    assert weather.fetch_line() is None


def test_none_on_json_parse_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_http(monkeypatch, _FakeResponse(bad_json=True))
    assert weather.fetch_line() is None


def test_none_on_empty_items(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_http(monkeypatch, _FakeResponse(payload={"items": []}))
    assert weather.fetch_line() is None


def test_none_on_missing_forecast(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_http(monkeypatch, _FakeResponse(payload={"items": [{"general": {}}]}))
    assert weather.fetch_line() is None


def test_none_on_blank_forecast(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_http(monkeypatch, _FakeResponse(payload=_payload("   ", 25, 30)))
    assert weather.fetch_line() is None


def test_none_on_non_dict_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_http(monkeypatch, _FakeResponse(payload=["unexpected"]))
    assert weather.fetch_line() is None
