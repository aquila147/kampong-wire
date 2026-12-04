"""Unit tests for the trusted-news MCP server (network faked).

Two tests: a normal long HTML title is shortened to its first sentence and
capped at 25 words, and no feed URL (or no line) returns the calm news
fallback. The server folder has a hyphen, so we load it by file path and call
the tool function directly (no live stdio session). We fake the network by
monkeypatching the server module's bound ``news.fetch_line``.
"""

from __future__ import annotations

import importlib.util
import pathlib

import pytest

_SERVER_PATH = (
    pathlib.Path(__file__).resolve().parents[1]
    / "mcp" / "trusted-news" / "server.py"
)


def _load_server():
    """Load mcp/trusted-news/server.py as a module by file path."""
    spec = importlib.util.spec_from_file_location("trusted_news_server", _SERVER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def server():
    return _load_server()


def test_normal_shortens_html_title_to_first_sentence(server, monkeypatch):
    """A long multi-sentence HTML title becomes a clean, short first sentence."""
    raw = (
        "Here's today's headline: <b>Breaking</b> news about the new community "
        "centre opening downtown with many activities for residents of all ages "
        "and backgrounds this coming weekend. More details to follow soon."
    )
    monkeypatch.setenv("NEWS_RSS_URL", "https://example.test/feed.xml")
    monkeypatch.setattr(server.news, "fetch_line", lambda settings: raw)

    result = server.get_headline()

    assert isinstance(result, str) and result.strip()
    # No HTML tags survive.
    assert "<" not in result
    # First sentence only; the second sentence is dropped.
    assert "More details to follow" not in result
    # Capped at 25 words (a trailing "..." token is allowed by the cap).
    assert len(result.split()) <= 25


def test_no_url_and_no_line_returns_news_fallback(server, monkeypatch):
    """Missing URL and fetch_line -> None yield the calm, non-empty fallback."""
    monkeypatch.delenv("NEWS_RSS_URL", raising=False)
    monkeypatch.setattr(server.news, "fetch_line", lambda settings: None)

    result = server.get_headline()

    assert isinstance(result, str) and result.strip()
    assert result == server.NEWS_FALLBACK
    assert result == "There is no news to share today."
