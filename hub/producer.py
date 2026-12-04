"""The daily Programme producer (task 10.1).

``build`` assembles the ordered programme, synthesises the spoken segments,
concatenates them into one AAC M4A, writes it to ``MEDIA_DIR/programmes/<id>.m4a``,
inserts a ``programmes`` row, and marks the included family messages played.

Segment order
-------------

The final programme is always a subsequence of::

    [hello, family, weather, scam, news, goodbye]

- **hello** — a short synthesised greeting.
- **family** — every pending ``family_messages`` row, in the order received.
  Text messages are synthesised like any spoken line; **voice notes are inserted
  as their own audio** (converted to AAC), never re-synthesised, so Ah Ma hears
  the sender's own voice (Requirements 7.3, 17.6).
- **weather / scam / news** — English source lines synthesised with Amazon
  Translate + Polly. Any that are unavailable are simply omitted.
- **goodbye** — a closing line reminding Ah Ma to tap the radio.

When any family message exists, the family segments sit immediately after the
hello and before every other spoken segment (safety rule 9, family-first). The
scam segment sits between weather and news, and the last segment is always the
goodbye.

Two build modes
---------------

- ``build(conn, settings)`` (``segments=None``) is the daily job and
  ``/rebuild``: the Hub builds the weather/scam/news lines from its own sources
  (:mod:`hub.weather`, :mod:`hub.scam`, :mod:`hub.news`).
- ``build(conn, settings, segments=[...])`` is the Station path: the supplied
  spoken segments replace the Hub's own weather/scam/news for that build. The
  Hub fetches none of its own sources and calls no MCP server (Requirements
  22.1, 22.3). Family-first ordering still applies.

Graceful degradation
---------------------

A Polly/Translate failure for one spoken segment skips only that segment and the
rest of the programme still builds (Requirement 27.1). The weather/scam/news
sources already return ``None`` on any failure, in which case that segment is
simply absent.

Testability
-----------

The external boundaries are referenced through module-level names so a test can
monkeypatch them to run offline without AWS or ffmpeg:

- ``polly.synthesize`` — English text -> spoken audio bytes.
- ``media.concat`` / ``media.duration`` — ffmpeg concatenation and timing.
- ``media.ogg_to_m4a`` — convert a family voice note to AAC.
- ``weather.fetch_line`` / ``scam.fetch_line`` / ``news.fetch_line`` — sources.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Sequence

from . import db, media, news, polly, scam, weather
from .logging_setup import get_logger
from .models import Segment
from .timeutil import SGT, sgt_day

_log = get_logger("producer")

# A short greeting and a closing reminder. Both are English source lines that are
# translated and synthesised into Ah Ma's language, just like the content lines.
HELLO_TEXT = "Good morning. Here is today's programme."
GOODBYE_TEXT = "That's all for today. Please tap the radio so your family knows you're well."

# Audio containers used while assembling.
_SPOKEN_SUFFIX = ".mp3"  # Polly neural output; ffmpeg re-encodes on concat.


def build(
    conn,
    settings,
    segments: Optional[Sequence[Segment]] = None,
    now: Optional[datetime] = None,
) -> str:
    """Assemble, synthesise, and publish the daily programme; return its id.

    ``conn`` is an open SQLite connection, ``settings`` the Hub
    :class:`~hub.config.Settings`. When ``segments`` is ``None`` the weather,
    scam, and news lines come from the Hub's own sources; otherwise the supplied
    segments replace them (the Station path) and no source is fetched. ``now``
    is an injectable UTC-aware clock (defaults to the real current time); the
    programme id is the SGT calendar day it is built for (e.g. ``"2026-01-18"``).

    Returns the programme id. Raises :class:`~hub.media.MediaError` only if no
    segment at all could be rendered (nothing to concatenate).
    """
    if now is None:
        now = datetime.now(timezone.utc)

    programme_id = sgt_day(now).isoformat()

    # 1. Gather the pending family messages once; they are needed both for
    #    assembly order and to mark them played at the end.
    family_rows = db.pending_family_messages(conn)

    # 2. Build the ordered list of segments (family-first).
    ordered = _assemble_segments(settings, family_rows, segments, now)

    # 3. Render each segment to an audio file on disk, skipping any spoken
    #    segment whose synthesis fails and any voice note that cannot be
    #    converted. Family voice notes are inserted as their own audio.
    work_dir = Path(settings.media_dir) / "programmes" / f".build-{programme_id}"
    work_dir.mkdir(parents=True, exist_ok=True)
    rendered_paths = _render_segments(ordered, settings, work_dir)

    if not rendered_paths:
        # Nothing could be rendered (e.g. every synthesis failed). Do not write
        # an empty programme; surface it so the caller/scheduler logs and moves on.
        raise media.MediaError("no segments could be rendered for the programme")

    # 4. Concatenate into one AAC M4A at the published path.
    out_path = Path(settings.media_dir) / "programmes" / f"{programme_id}.m4a"
    media.concat([str(p) for p in rendered_paths], str(out_path))

    # 5. Estimate duration and insert the programme row.
    try:
        total_seconds = int(round(media.duration(str(out_path))))
    except media.MediaError:
        total_seconds = 0

    scheduled_time = _scheduled_time_utc(settings, now)
    db.insert_programme(
        conn,
        programme_id=programme_id,
        path=str(out_path),
        scheduled_time=scheduled_time,
        duration=total_seconds,
        language=settings.language,
        created_at=now,
    )

    # 6. Mark the included family messages played (starts their 7-day clock).
    for row in family_rows:
        db.mark_family_message_played(conn, int(row["id"]), now)

    _log.info(
        "programme_built",
        extra={"fields": {"programme": programme_id, "count": len(rendered_paths)}},
    )
    return programme_id


# ---------------------------------------------------------------------------
# Segment assembly (family-first ordering)
# ---------------------------------------------------------------------------

def _assemble_segments(
    settings,
    family_rows,
    supplied: Optional[Sequence[Segment]],
    now: datetime,
) -> list[Segment]:
    """Return the ordered segment list, family messages placed family-first.

    The result is always a subsequence of
    ``[hello, family, weather, scam, news, goodbye]``: hello first, then the
    family segments, then the spoken content segments, then goodbye last.
    """
    ordered: list[Segment] = [Segment(kind="hello", text=HELLO_TEXT)]

    # Family messages immediately after hello and before every other spoken
    # segment (safety rule 9).
    ordered.extend(_family_segments(family_rows))

    # The middle content: either the Station-supplied segments or the Hub's own.
    if supplied is None:
        ordered.extend(_own_content_segments(settings, now))
    else:
        ordered.extend(_supplied_content_segments(supplied))

    ordered.append(Segment(kind="goodbye", text=GOODBYE_TEXT))
    return ordered


def _family_segments(family_rows) -> list[Segment]:
    """Turn pending ``family_messages`` rows into ordered segments.

    Text messages become ``family_text`` spoken segments; voice notes become
    ``family_voice`` audio segments carrying the stored path (no TTS).
    """
    segments: list[Segment] = []
    for row in family_rows:
        kind = row["kind"]
        if kind == "voice":
            media_path = row["media_path"]
            if media_path:
                segments.append(
                    Segment(kind="family_voice", audio_path=media_path)
                )
        else:  # 'text'
            text = (row["text"] or "").strip()
            if text:
                segments.append(Segment(kind="family_text", text=text))
    return segments


def _own_content_segments(settings, now: datetime) -> list[Segment]:
    """Build weather/scam/news segments from the Hub's own sources.

    Each source returns ``None`` on any failure, in which case that segment is
    omitted. The scam segment sits between weather and news.
    """
    segments: list[Segment] = []

    weather_line = weather.fetch_line(settings)
    if weather_line:
        segments.append(Segment(kind="weather", text=weather_line))

    scam_line = scam.fetch_line(settings, sgt_day(now))
    if scam_line:
        segments.append(Segment(kind="scam", text=scam_line))

    news_line = news.fetch_line(settings)
    if news_line:
        segments.append(Segment(kind="news", text=news_line))

    return segments


def _supplied_content_segments(supplied: Sequence[Segment]) -> list[Segment]:
    """Normalise Station-supplied segments into spoken content segments.

    The Station supplies spoken content (weather/scam/news-style) in place of
    the Hub's own sources. Segments without usable text are dropped. Family
    segments never come from the Station; they always come from the roster, so
    any family-kind segment here is ignored to keep family-first authoritative.
    """
    segments: list[Segment] = []
    for seg in supplied:
        if seg.kind in ("hello", "goodbye", "family_text", "family_voice"):
            # Station cannot supply the greeting/closing or family content.
            continue
        text = (seg.text or "").strip()
        if text:
            segments.append(Segment(kind=seg.kind, text=text))
    return segments


# ---------------------------------------------------------------------------
# Rendering each segment to an audio file
# ---------------------------------------------------------------------------

def _render_segments(
    segments: Sequence[Segment], settings, work_dir: Path
) -> list[Path]:
    """Render each segment to an audio file, returning the paths in order.

    - Spoken segments are synthesised via ``polly.synthesize``; a
      :class:`~hub.polly.SynthesisError` skips only that segment.
    - ``family_voice`` segments are inserted as their own audio, converted to
      AAC M4A via ``media.ogg_to_m4a``; a conversion failure skips only that
      segment.
    """
    paths: list[Path] = []
    for index, seg in enumerate(segments):
        if seg.kind == "family_voice":
            rendered = _render_voice_note(seg, work_dir, index)
        else:
            rendered = _render_spoken(seg, settings, work_dir, index)
        if rendered is not None:
            paths.append(rendered)
    return paths


def _render_spoken(
    seg: Segment, settings, work_dir: Path, index: int
) -> Optional[Path]:
    """Synthesise one spoken segment to an audio file, or ``None`` on failure."""
    text = (seg.text or "").strip()
    if not text:
        return None
    try:
        audio = polly.synthesize(text, settings)
    except polly.SynthesisError:
        _log.warning(
            "segment_skipped",
            extra={"fields": {"segment": seg.kind, "reason": "synthesis"}},
        )
        return None

    dst = work_dir / f"{index:02d}-{seg.kind}{_SPOKEN_SUFFIX}"
    dst.write_bytes(audio)
    return dst


def _render_voice_note(
    seg: Segment, work_dir: Path, index: int
) -> Optional[Path]:
    """Convert a family voice note to AAC M4A, inserted as its own audio.

    Returns the converted path, or ``None`` if the source is missing or the
    conversion fails, so a single bad voice note skips only itself.
    """
    source = seg.audio_path
    if not source or not Path(source).is_file():
        _log.warning(
            "segment_skipped",
            extra={"fields": {"segment": seg.kind, "reason": "missing_audio"}},
        )
        return None

    dst = work_dir / f"{index:02d}-{seg.kind}.m4a"
    try:
        media.ogg_to_m4a(source, str(dst))
    except media.MediaError:
        _log.warning(
            "segment_skipped",
            extra={"fields": {"segment": seg.kind, "reason": "convert"}},
        )
        return None
    return dst


# ---------------------------------------------------------------------------
# Scheduled-time helper
# ---------------------------------------------------------------------------

def _scheduled_time_utc(settings, now: datetime) -> datetime:
    """Return the programme's scheduled SGT wall time as a UTC-aware datetime.

    ``PROGRAMME_TIME`` is an SGT wall-clock time; it is placed on the SGT day
    that ``now`` falls on and converted to UTC for storage (times are stored in
    UTC, shown in SGT).
    """
    day = sgt_day(now)
    sgt_moment = datetime(
        day.year,
        day.month,
        day.day,
        settings.programme_time.hour,
        settings.programme_time.minute,
        settings.programme_time.second,
        tzinfo=SGT,
    )
    return sgt_moment.astimezone(timezone.utc)
