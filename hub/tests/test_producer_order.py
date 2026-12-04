"""REQUIRED property-based tests for programme ordering (Feature: hub, task 10.2).

These guard the family-first promise of the programme (safety rule 9) and the
"play in the sender's own voice" promise for family voice notes. They run fully
offline: Amazon Polly/Translate, the ffmpeg media helper, and the
weather/scam/news sources are monkeypatched so no AWS, ffmpeg binary, or network
is touched.

Properties covered:

- **Feature: hub, Property 14 — Family-first in the programme**
  _Validates: Requirements 17.3, 22.2, 23.6_ (REQUIRED: guards safety rule 9)
  For any assembled programme containing at least one family message, whether
  built from the Hub's own sources OR from Station-supplied segments, every
  family segment appears after the hello and before every other spoken segment
  (weather, scam, news, station-supplied) and before the goodbye. The canonical
  order hello, family, weather, scam, news, goodbye holds for both build paths.

- **Feature: hub, Property 18 — Family voice notes play in the sender's own voice**
  _Validates: Requirements 7.3, 17.6_
  Family voice notes (``family_messages`` kind='voice') are inserted as their
  own audio (their stored ``media_path``), never re-synthesised via Polly.

The driver is ``hub.producer.build(conn, settings, segments=None, now=None)``.
``media.concat`` is monkeypatched to record the ordered list of source paths it
is handed (the real concatenation order), and ``polly.synthesize`` is
monkeypatched to record which texts were synthesised. Family messages and the
roster are seeded through :mod:`hub.db`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timezone
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings as hyp_settings
from hypothesis import strategies as st

from hub import db, producer
from hub.models import Segment


# ---------------------------------------------------------------------------
# A minimal Settings stand-in (mirrors test_producer_unit.py)
# ---------------------------------------------------------------------------

@dataclass
class _Settings:
    media_dir: Path
    language: str = "cantonese"
    programme_time: time = time(8, 0)
    scam_alerts_path: Path = Path("unused.json")
    news_rss_url: str | None = None


NOW = datetime(2026, 1, 18, 0, 0, tzinfo=timezone.utc)  # 08:00 SGT on 2026-01-18

# The canonical content order the producer must preserve between hello and
# goodbye. Family always sits first, before any of these.
_CONTENT_ORDER = ["weather", "scam", "news"]


# ---------------------------------------------------------------------------
# Offline harness: record concat order + which texts were synthesised
# ---------------------------------------------------------------------------

def _install_offline_boundaries(monkeypatch):
    """Monkeypatch Polly + ffmpeg so build runs offline and records behaviour.

    Returns a dict with:
    - ``concat_inputs``: the ordered list of source paths handed to concat.
    - ``synth_calls``: the ordered list of texts handed to ``polly.synthesize``.
    """
    recorded: dict[str, object] = {"concat_inputs": [], "synth_calls": []}

    def fake_synthesize(text, settings, *, session=None):
        recorded["synth_calls"].append(text)
        return f"AUDIO:{text}".encode("utf-8")

    def fake_concat(segment_paths, dst_path):
        recorded["concat_inputs"] = list(segment_paths)
        Path(dst_path).write_bytes(b"CONCAT")
        return dst_path

    def fake_ogg_to_m4a(src_path, dst_path=None):
        if dst_path is None:
            dst_path = str(Path(src_path).with_suffix(".m4a"))
        Path(dst_path).write_bytes(Path(src_path).read_bytes())
        return dst_path

    monkeypatch.setattr(producer.polly, "synthesize", fake_synthesize)
    monkeypatch.setattr(producer.media, "concat", fake_concat)
    monkeypatch.setattr(producer.media, "duration", lambda p: 1.0)
    monkeypatch.setattr(producer.media, "ogg_to_m4a", fake_ogg_to_m4a)
    return recorded


def _patch_own_sources(monkeypatch, *, weather=None, scam=None, news=None):
    monkeypatch.setattr(producer.weather, "fetch_line", lambda s: weather)
    monkeypatch.setattr(producer.scam, "fetch_line", lambda s, day=None: scam)
    monkeypatch.setattr(producer.news, "fetch_line", lambda s: news)


def _fresh_conn(db_dir: Path):
    """Open a fresh initialised SQLite connection in a unique file.

    A Hypothesis example runs the body many times, so each example gets its own
    database file to stay independent.
    """
    import uuid

    path = db_dir / f"hub-{uuid.uuid4().hex}.db"
    return db.init(path)


def _classify(path: str) -> str:
    """Map a recorded concat source path back to its segment kind.

    Rendered spoken segments are written as ``NN-<kind>.mp3`` and voice notes as
    ``NN-family_voice.m4a`` (see ``producer._render_segments``), so the stem
    after the two-digit index is the kind.
    """
    stem = Path(path).stem  # e.g. "00-hello" or "01-family_voice"
    _, _, kind = stem.partition("-")
    return kind


# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------

# A family message is either a non-empty text or a voice note. We keep text
# short and free of the control characters that ``.strip()`` would drop to empty.
_family_text = st.text(
    alphabet=st.characters(min_codepoint=33, max_codepoint=126),
    min_size=1,
    max_size=20,
).map(lambda s: ("text", s))

_family_voice = st.just(("voice", None))

_family_message = st.one_of(_family_text, _family_voice)

# At least one family message (Property 14's precondition), up to a handful.
_family_messages = st.lists(_family_message, min_size=1, max_size=5)

# Which optional content segments are present, as a subset of weather/scam/news.
_present_content = st.lists(
    st.sampled_from(_CONTENT_ORDER), unique=True, min_size=0, max_size=3
)


# ---------------------------------------------------------------------------
# Property 14 (own sources): family-first then canonical content order
# ---------------------------------------------------------------------------

@hyp_settings(max_examples=60, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(messages=_family_messages, present=_present_content)
def test_property_14_family_first_own_sources(
    tmp_path, monkeypatch, messages, present
):
    """Feature: hub, Property 14 — family-first on the Hub's own-sources build.

    _Validates: Requirements 17.3, 22.2, 23.6_
    """
    db_dir = tmp_path / "db"
    db_dir.mkdir(exist_ok=True)
    media_root = tmp_path / "media"
    (media_root / "programmes").mkdir(parents=True, exist_ok=True)
    (media_root / "talkback").mkdir(parents=True, exist_ok=True)
    settings = _Settings(media_dir=media_root)

    recorded = _install_offline_boundaries(monkeypatch)
    _patch_own_sources(
        monkeypatch,
        weather="Weather line" if "weather" in present else None,
        scam="Scam line" if "scam" in present else None,
        news="News line" if "news" in present else None,
    )

    conn = _fresh_conn(db_dir)
    try:
        db.upsert_contact(
            conn, internal_id="fam-1", role="family",
            telegram_chat_id="100", consent=True, consent_at=NOW,
        )
        n_family = _seed_family(conn, settings, messages)

        producer.build(conn, settings, now=NOW)
    finally:
        conn.close()

    kinds = [_classify(p) for p in recorded["concat_inputs"]]
    _assert_family_first(kinds, n_family, expected_content=present)


# ---------------------------------------------------------------------------
# Property 14 (Station path): family-first then supplied spoken segments
# ---------------------------------------------------------------------------

@hyp_settings(max_examples=60, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(messages=_family_messages, present=_present_content)
def test_property_14_family_first_station_segments(
    tmp_path, monkeypatch, messages, present
):
    """Feature: hub, Property 14 — family-first on the Station-supplied build.

    _Validates: Requirements 17.3, 22.2, 23.6_

    The Station supplies the spoken content (in the canonical weather/scam/news
    positions); the Hub's own sources must not be consulted, and family messages
    must still precede every supplied spoken segment.
    """
    db_dir = tmp_path / "db"
    db_dir.mkdir(exist_ok=True)
    media_root = tmp_path / "media"
    (media_root / "programmes").mkdir(parents=True, exist_ok=True)
    (media_root / "talkback").mkdir(parents=True, exist_ok=True)
    settings = _Settings(media_dir=media_root)

    recorded = _install_offline_boundaries(monkeypatch)

    def boom(*a, **k):  # noqa: ANN001, ANN002, ANN003
        raise AssertionError("own source must not be fetched on the Station path")

    monkeypatch.setattr(producer.weather, "fetch_line", boom)
    monkeypatch.setattr(producer.scam, "fetch_line", boom)
    monkeypatch.setattr(producer.news, "fetch_line", boom)

    # Station supplies segments in canonical order for the present kinds.
    supplied = [
        Segment(kind=kind, text=f"Station {kind}")
        for kind in _CONTENT_ORDER
        if kind in present
    ]

    conn = _fresh_conn(db_dir)
    try:
        db.upsert_contact(
            conn, internal_id="fam-1", role="family",
            telegram_chat_id="100", consent=True, consent_at=NOW,
        )
        n_family = _seed_family(conn, settings, messages)

        producer.build(conn, settings, segments=supplied, now=NOW)
    finally:
        conn.close()

    kinds = [_classify(p) for p in recorded["concat_inputs"]]
    _assert_family_first(kinds, n_family, expected_content=present)


# ---------------------------------------------------------------------------
# Property 18: family voice notes play in the sender's own voice (no TTS)
# ---------------------------------------------------------------------------

@hyp_settings(max_examples=60, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(messages=_family_messages, present=_present_content)
def test_property_18_voice_notes_bypass_polly(
    tmp_path, monkeypatch, messages, present
):
    """Feature: hub, Property 18 — voice notes are inserted as their own audio.

    _Validates: Requirements 7.3, 17.6_

    Every family voice note's stored ``media_path`` is converted and appears in
    the concat list, and its audio bytes are never handed to ``polly.synthesize``.
    """
    db_dir = tmp_path / "db"
    db_dir.mkdir(exist_ok=True)
    media_root = tmp_path / "media"
    (media_root / "programmes").mkdir(parents=True, exist_ok=True)
    (media_root / "talkback").mkdir(parents=True, exist_ok=True)
    settings = _Settings(media_dir=media_root)

    recorded = _install_offline_boundaries(monkeypatch)
    _patch_own_sources(
        monkeypatch,
        weather="Weather line" if "weather" in present else None,
        scam="Scam line" if "scam" in present else None,
        news="News line" if "news" in present else None,
    )

    conn = _fresh_conn(db_dir)
    try:
        db.upsert_contact(
            conn, internal_id="fam-1", role="family",
            telegram_chat_id="100", consent=True, consent_at=NOW,
        )
        voice_markers = _seed_family(
            conn, settings, messages, collect_voice_markers=True
        )

        producer.build(conn, settings, now=NOW)
    finally:
        conn.close()

    # No voice-note bytes were synthesised. The marker (the unique per-note
    # content) never appears in the text handed to Polly.
    synth_blob = "\n".join(recorded["synth_calls"])
    for marker in voice_markers:
        assert marker not in synth_blob, (
            "a family voice note was re-synthesised instead of inserted as audio"
        )

    # Each voice note appears in the concat list as a converted family_voice m4a.
    kinds = [_classify(p) for p in recorded["concat_inputs"]]
    voice_in_concat = sum(1 for k in kinds if k == "family_voice")
    assert voice_in_concat == len(voice_markers), (
        "every seeded voice note must be inserted as its own audio"
    )
    # Those concat entries carry the converted stored media (file exists on disk).
    for p in recorded["concat_inputs"]:
        if _classify(p) == "family_voice":
            assert Path(p).is_file()


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _seed_family(conn, settings, messages, *, collect_voice_markers=False):
    """Seed the given family messages into the DB in order.

    Returns the number of family segments seeded, or, when
    ``collect_voice_markers`` is True, the list of unique content markers
    written into each voice note's file (used to prove no TTS happened).
    """
    markers: list[str] = []
    count = 0
    talkback_dir = Path(settings.media_dir) / "talkback"
    for index, (kind, payload) in enumerate(messages):
        if kind == "voice":
            marker = f"OGGVOICE-{index}"
            src = talkback_dir / f"voice-{index}.ogg"
            src.write_bytes(marker.encode("utf-8"))
            db.store_family_message(
                conn, sender_id="fam-1", kind="voice", created_at=NOW,
                media_path=str(src),
            )
            markers.append(marker)
        else:  # text
            db.store_family_message(
                conn, sender_id="fam-1", kind="text", created_at=NOW,
                text=payload,
            )
        count += 1
    return markers if collect_voice_markers else count


def _assert_family_first(kinds, n_family, expected_content):
    """Assert the recorded concat order is family-first and canonically ordered.

    ``kinds`` is the ordered list of segment kinds that were concatenated.
    The expected canonical order is::

        hello, <n_family family segments>, [weather, scam, news subset], goodbye
    """
    # Structure: hello first, goodbye last.
    assert kinds[0] == "hello", f"programme must start with hello, got {kinds}"
    assert kinds[-1] == "goodbye", f"programme must end with goodbye, got {kinds}"

    family_kinds = {"family_text", "family_voice"}
    spoken_content = {"weather", "scam", "news"}

    # Every family segment index is before every non-hello spoken content index.
    family_positions = [i for i, k in enumerate(kinds) if k in family_kinds]
    content_positions = [i for i, k in enumerate(kinds) if k in spoken_content]

    assert len(family_positions) == n_family, (
        f"expected {n_family} family segments, got {len(family_positions)} in {kinds}"
    )

    if family_positions and content_positions:
        assert max(family_positions) < min(content_positions), (
            f"family must precede every other spoken segment, got {kinds}"
        )

    # Family sits immediately after hello (contiguous block starting at index 1).
    for offset in range(n_family):
        assert kinds[1 + offset] in family_kinds, (
            f"family block must sit immediately after hello, got {kinds}"
        )

    # The content segments appear in canonical weather, scam, news order.
    present_order = [k for k in kinds if k in spoken_content]
    canonical = [k for k in _CONTENT_ORDER if k in expected_content]
    assert present_order == canonical, (
        f"content order must be a subsequence of {_CONTENT_ORDER}, got {present_order}"
    )

    # Full canonical assembly: hello, family*, content*, goodbye.
    expected = (
        ["hello"]
        + [kinds[1 + i] for i in range(n_family)]
        + canonical
        + ["goodbye"]
    )
    assert kinds == expected, f"canonical order violated: {kinds} != {expected}"
