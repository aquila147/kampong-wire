"""trusted-news MCP server: one short trusted headline as a spoken line.

A thin FastMCP adapter. It asks the Hub news source (``hub/news.py``) for the
authoritative headline line, shortens it with plain rules only (no AI call),
and guarantees a calm, non-empty string so a failed feed never alarms Ah Ma or
breaks the Programme.
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))  # repo root

import html
import os
import re
import types

from mcp.server.fastmcp import FastMCP

from hub import news

mcp = FastMCP("trusted-news")

# Calm, non-alarming line returned when there is no news to share.
NEWS_FALLBACK = "There is no news to share today."

# The known prefix hub/news.py wraps around the headline title.
_HEADLINE_PREFIX = "Here's today's headline: "

# First sentence end: a ., ? or ! followed by whitespace or the end of string.
_SENTENCE_END = re.compile(r"[.?!](?=\s|$)")

# Any HTML tag.
_HTML_TAG = re.compile(r"<[^>]*>")

_MAX_WORDS = 25


def _shorten(title: str) -> str:
    """Shorten a headline title with plain rules only (no AI call).

    Strips HTML tags, unescapes entities, keeps the first sentence, and caps
    the result at 25 words, appending ``...`` when truncated.
    """
    # Strip HTML tags, then unescape entities.
    text = html.unescape(_HTML_TAG.sub("", title))

    # Collapse repeated whitespace.
    text = " ".join(text.split())

    # Take the first sentence (keep its terminator); keep all text if none.
    match = _SENTENCE_END.search(text)
    if match:
        text = text[: match.end()]

    # Cap at 25 words.
    tokens = text.split()
    if len(tokens) > _MAX_WORDS:
        text = " ".join(tokens[:_MAX_WORDS]) + " ..."

    return text.strip()


def get_headline() -> str:
    """Return one short, trusted headline as a spoken English line.

    Falls back to a calm line when there is no feed, the source returns
    nothing, or anything goes wrong. Never raises; never returns empty.
    """
    try:
        settings = types.SimpleNamespace(news_rss_url=os.environ.get("NEWS_RSS_URL"))
        raw = news.fetch_line(settings)
        if not raw or not raw.strip():
            return NEWS_FALLBACK

        title = raw.strip()
        if title.startswith(_HEADLINE_PREFIX):
            title = title[len(_HEADLINE_PREFIX):]

        shortened = _shorten(title)
        return shortened if shortened and shortened.strip() else NEWS_FALLBACK
    except Exception:
        return NEWS_FALLBACK


mcp.tool()(get_headline)


if __name__ == "__main__":
    mcp.run()
