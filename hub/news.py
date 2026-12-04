"""News source: one trusted headline for the daily Programme (task 9.4).

The Producer calls :func:`fetch_line` while building the Programme. It fetches
the single RSS feed named by the ``NEWS_RSS_URL`` setting, takes the top
headline, and returns one short, warm English source line. That English line is
translated and synthesised later by ``hub/polly.py`` (Amazon Translate + Polly),
exactly like the weather and scam segments.

Following the skip-on-fail pattern of ``hub/weather.py`` and ``hub/scam.py``,
this module returns ``None`` on *any* failure — no URL configured, a network or
parse error, or an empty feed — so the Producer simply omits the news segment
and still builds the rest of the Programme (Requirements 21.1, 21.2).
"""

from __future__ import annotations

import logging

import feedparser
import httpx

logger = logging.getLogger(__name__)

# Keep the fetch quick: the daily build must never hang on a slow feed.
_TIMEOUT_SECONDS = 10.0


def fetch_line(settings) -> str | None:
    """Return one spoken English headline line, or ``None`` on any failure.

    ``settings`` is the Hub :class:`~hub.config.Settings`; only ``news_rss_url``
    is read. Returns a line like ``"Here's today's headline: <title>."`` built
    from the top entry of the configured RSS feed. Any problem (no URL,
    fetch/parse error, empty feed, blank title) yields ``None`` so the Producer
    omits only the news segment (Requirement 21.2).
    """
    url = getattr(settings, "news_rss_url", None)
    if not url:
        # No feed configured: nothing to say, but not an error worth logging loudly.
        return None

    try:
        # Fetch the bytes ourselves so we control the timeout, then hand them
        # to feedparser (which has no timeout of its own).
        response = httpx.get(url, timeout=_TIMEOUT_SECONDS, follow_redirects=True)
        response.raise_for_status()
        feed = feedparser.parse(response.content)

        entries = getattr(feed, "entries", None) or []
        if not entries:
            return None

        title = (entries[0].get("title") or "").strip()
        if not title:
            return None

        return f"Here's today's headline: {title}."
    except Exception:
        # Any failure (network, HTTP status, parse) skips the news segment.
        logger.warning("news fetch failed; omitting news segment")
        return None
