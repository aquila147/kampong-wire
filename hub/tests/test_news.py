"""Tests for the news source (hub/news.py, task 9.4).

These cover the two things the Producer relies on (Requirements 21.1, 21.2):

1. Happy path: the top RSS headline becomes one short English spoken line.
2. ``None`` on any failure — no URL configured, an HTTP/network error, a parse
   error, or an empty feed — so the Producer omits only the news segment.

The test is hermetic: ``httpx.get`` and ``feedparser.parse`` are monkeypatched,
so nothing touches the network and it runs offline.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from hub import news


# ---------------------------------------------------------------------------
# Helpers / fakes
# ---------------------------------------------------------------------------

@dataclass
class _FakeSettings:
    """Minimal stand-in for Settings carrying only the field news.py reads."""

    news_rss_url: str | None = "https://feed.test/rss"


class _FakeResponse:
    """Just enough of an httpx.Response for news.fetch_line."""

    def __init__(self, content: bytes = b"<rss></rss>", *, raise_status: bool = False):
        self.content = content
        self._raise_status = raise_status

    def raise_for_status(self) -> None:
        if self._raise_status:
            raise RuntimeError("HTTP 500")


class _FakeFeed:
    def __init__(self, entries):
        self.entries = entries


def _patch_http(monkeypatch: pytest.MonkeyPatch, response_or_exc) -> None:
    """Patch httpx.get to return a fake response or raise."""
    def fake_get(*_args, **_kwargs):
        if isinstance(response_or_exc, Exception):
            raise response_or_exc
        return response_or_exc

    monkeypatch.setattr(news.httpx, "get", fake_get)


def _patch_feed(monkeypatch: pytest.MonkeyPatch, entries) -> None:
    """Patch feedparser.parse to return a fake feed with the given entries."""
    monkeypatch.setattr(news.feedparser, "parse", lambda _content: _FakeFeed(entries))


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------

def test_returns_spoken_line_from_top_headline(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_http(monkeypatch, _FakeResponse())
    _patch_feed(
        monkeypatch,
        [{"title": "Rain expected over the weekend"}, {"title": "Second story"}],
    )

    line = news.fetch_line(_FakeSettings())

    # One short, warm English line built from the FIRST entry only.
    assert line == "Here's today's headline: Rain expected over the weekend."


def test_strips_whitespace_around_title(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_http(monkeypatch, _FakeResponse())
    _patch_feed(monkeypatch, [{"title": "  Spaced out  "}])

    assert news.fetch_line(_FakeSettings()) == "Here's today's headline: Spaced out."


# ---------------------------------------------------------------------------
# None on any failure
# ---------------------------------------------------------------------------

def test_none_when_no_url_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    # Should short-circuit without ever calling httpx.
    def boom(*_a, **_k):  # pragma: no cover - must not be reached
        raise AssertionError("httpx.get should not be called when URL is unset")

    monkeypatch.setattr(news.httpx, "get", boom)

    assert news.fetch_line(_FakeSettings(news_rss_url=None)) is None
    assert news.fetch_line(_FakeSettings(news_rss_url="")) is None


def test_none_on_http_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_http(monkeypatch, _FakeResponse(raise_status=True))
    assert news.fetch_line(_FakeSettings()) is None


def test_none_on_network_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_http(monkeypatch, RuntimeError("connection refused"))
    assert news.fetch_line(_FakeSettings()) is None


def test_none_on_parse_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_http(monkeypatch, _FakeResponse())

    def bad_parse(_content):
        raise ValueError("malformed feed")

    monkeypatch.setattr(news.feedparser, "parse", bad_parse)
    assert news.fetch_line(_FakeSettings()) is None


def test_none_on_empty_feed(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_http(monkeypatch, _FakeResponse())
    _patch_feed(monkeypatch, [])
    assert news.fetch_line(_FakeSettings()) is None


def test_none_on_blank_title(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_http(monkeypatch, _FakeResponse())
    _patch_feed(monkeypatch, [{"title": "   "}])
    assert news.fetch_line(_FakeSettings()) is None
