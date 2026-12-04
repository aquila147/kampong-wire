"""Light unit tests for hub/producer.py (Feature: hub, task 10.1).

These run fully offline: Amazon Polly/Translate, the ffmpeg media helper, and
the weather/scam/news sources are monkeypatched. They cover the happy path
(assemble -> synthesise -> concat -> publish -> mark played), skipping a spoken
segment whose synthesis fails, omitting the scam segment when the source returns
``None``, inserting family voice notes as their own audio (no TTS), and the
Station path using supplied segments without touching the Hub's own sources.

The REQUIRED family-first ordering and family-voice property tests are task 10.2.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timezone
from pathlib import Path

import pytest

from hub import db, producer
from hub.models import Segment
from hub.polly import SynthesisError


# ---------------------------------------------------------------------------
# A minimal Settings stand-in and a fake media/polly harness
# ---------------------------------------------------------------------------

@dataclass
class _Settings:
    media_dir: Path
    language: str = "cantonese"
    programme_time: time = time(8, 0)
    scam_alerts_path: Path = Path("unused.json")
    news_rss_url: str | None = None


NOW = datetime(2026, 1, 18, 0, 0, tzinfo=timezone.utc)  # 08:00 SGT on 2026-01-18


@pytest.fixture
def settings(media_dir: Path) -> _Settings:
    return _Settings(media_dir=media_dir)


@pytest.fixture
def conn(db_path: Path):
    connection = db.init(db_path)
    yield connection
    connection.close()


@pytest.fixture
def fake_boundaries(monkeypatch):
    """Monkeypatch Polly, ffmpeg concat/duration, and ogg->m4a conversion.

    ``concat`` records the exact ordered segment paths it was handed so tests
    can assert ordering, and writes a real (tiny) output file. ``synthesize``
    writes deterministic bytes. ``ogg_to_m4a`` copies the source to the target.
    """
    recorded: dict[str, object] = {"concat_inputs": None, "synth_calls": []}

    def fake_synthesize(text, settings, *, session=None):
        recorded["synth_calls"].append(text)
        return f"AUDIO:{text}".encode("utf-8")

    def fake_concat(segment_paths, dst_path):
        recorded["concat_inputs"] = list(segment_paths)
        Path(dst_path).write_bytes(b"CONCAT")
        return dst_path

    def fake_duration(path):
        return 42.0

    def fake_ogg_to_m4a(src_path, dst_path=None):
        if dst_path is None:
            dst_path = str(Path(src_path).with_suffix(".m4a"))
        Path(dst_path).write_bytes(Path(src_path).read_bytes())
        return dst_path

    monkeypatch.setattr(producer.polly, "synthesize", fake_synthesize)
    monkeypatch.setattr(producer.media, "concat", fake_concat)
    monkeypatch.setattr(producer.media, "duration", fake_duration)
    monkeypatch.setattr(producer.media, "ogg_to_m4a", fake_ogg_to_m4a)
    return recorded


def _patch_sources(monkeypatch, *, weather=None, scam=None, news=None):
    monkeypatch.setattr(producer.weather, "fetch_line", lambda s: weather)
    monkeypatch.setattr(producer.scam, "fetch_line", lambda s, day=None: scam)
    monkeypatch.setattr(producer.news, "fetch_line", lambda s: news)


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------

def test_build_publishes_programme_and_inserts_row(
    conn, settings, fake_boundaries, monkeypatch
):
    _patch_sources(
        monkeypatch,
        weather="Today will be sunny.",
        scam="Beware fake calls.",
        news="Here's today's headline.",
    )

    programme_id = producer.build(conn, settings, now=NOW)

    assert programme_id == "2026-01-18"
    out_path = settings.media_dir / "programmes" / "2026-01-18.m4a"
    assert out_path.is_file()

    row = db.newest_programme(conn)
    assert row is not None
    assert row["id"] == "2026-01-18"
    assert row["path"] == str(out_path)
    assert row["duration"] == 42
    assert row["language"] == "cantonese"
    # scheduledTime stored in UTC = 08:00 SGT - 8h = 00:00 UTC.
    assert row["scheduled_time"].startswith("2026-01-18T00:00:00")


def test_build_synthesises_hello_content_and_goodbye(
    conn, settings, fake_boundaries, monkeypatch
):
    _patch_sources(monkeypatch, weather="W line", scam="S line", news="N line")

    producer.build(conn, settings, now=NOW)

    spoken = fake_boundaries["synth_calls"]
    # hello, weather, scam, news, goodbye are all spoken (no family here).
    assert producer.HELLO_TEXT in spoken
    assert "W line" in spoken
    assert "S line" in spoken
    assert "N line" in spoken
    assert producer.GOODBYE_TEXT in spoken


# ---------------------------------------------------------------------------
# Omitting the scam segment when the source returns None
# ---------------------------------------------------------------------------

def test_scam_segment_omitted_when_source_returns_none(
    conn, settings, fake_boundaries, monkeypatch
):
    _patch_sources(monkeypatch, weather="W line", scam=None, news="N line")

    producer.build(conn, settings, now=NOW)

    spoken = fake_boundaries["synth_calls"]
    assert "W line" in spoken
    assert "N line" in spoken
    # No scam line was synthesised.
    assert all("scam" not in s.lower() for s in spoken)
    # Concat received exactly: hello, weather, news, goodbye = 4 segments.
    assert len(fake_boundaries["concat_inputs"]) == 4


# ---------------------------------------------------------------------------
# A failing synthesis skips only that one spoken segment
# ---------------------------------------------------------------------------

def test_failed_synthesis_skips_only_that_segment(
    conn, settings, monkeypatch
):
    _patch_sources(monkeypatch, weather="W line", scam="S line", news="N line")

    concat_inputs: dict[str, object] = {}

    def flaky_synthesize(text, settings, *, session=None):
        if text == "S line":
            raise SynthesisError("boom")
        return f"AUDIO:{text}".encode("utf-8")

    def fake_concat(segment_paths, dst_path):
        concat_inputs["paths"] = list(segment_paths)
        Path(dst_path).write_bytes(b"CONCAT")
        return dst_path

    monkeypatch.setattr(producer.polly, "synthesize", flaky_synthesize)
    monkeypatch.setattr(producer.media, "concat", fake_concat)
    monkeypatch.setattr(producer.media, "duration", lambda p: 1.0)

    producer.build(conn, settings, now=NOW)

    # The scam file was skipped: hello, weather, news, goodbye = 4 segments.
    assert len(concat_inputs["paths"]) == 4
    # The surviving programme was still written.
    assert (settings.media_dir / "programmes" / "2026-01-18.m4a").is_file()


# ---------------------------------------------------------------------------
# Family voice notes are inserted as their own audio (no TTS)
# ---------------------------------------------------------------------------

def test_family_voice_note_inserted_without_tts(
    conn, settings, fake_boundaries, monkeypatch
):
    _patch_sources(monkeypatch, weather=None, scam=None, news=None)

    # A real voice-note file on disk to be converted and inserted.
    voice_src = settings.media_dir / "talkback" / "family-voice.ogg"
    voice_src.parent.mkdir(parents=True, exist_ok=True)
    voice_src.write_bytes(b"OGGVOICE")
    msg_id = db.store_family_message(
        conn, sender_id="fam-1", kind="voice", created_at=NOW,
        media_path=str(voice_src),
    )

    producer.build(conn, settings, now=NOW)

    # The voice text was never handed to Polly.
    assert all("OGGVOICE" not in s for s in fake_boundaries["synth_calls"])
    # Its converted audio is one of the concatenated inputs.
    inputs = fake_boundaries["concat_inputs"]
    assert any(p.endswith("family_voice.m4a") for p in inputs)
    # The message is marked played.
    row = conn.execute(
        "SELECT played_at FROM family_messages WHERE id = ?", (msg_id,)
    ).fetchone()
    assert row["played_at"] is not None


# ---------------------------------------------------------------------------
# Station path: supplied segments replace the Hub's own sources
# ---------------------------------------------------------------------------

def test_station_segments_replace_own_sources(
    conn, settings, fake_boundaries, monkeypatch
):
    # If any own source is consulted, fail the test.
    def boom(*a, **k):  # noqa: ANN001
        raise AssertionError("own source must not be fetched on the Station path")

    monkeypatch.setattr(producer.weather, "fetch_line", boom)
    monkeypatch.setattr(producer.scam, "fetch_line", boom)
    monkeypatch.setattr(producer.news, "fetch_line", boom)

    supplied = [
        Segment(kind="weather", text="Station weather"),
        Segment(kind="news", text="Station news"),
    ]

    producer.build(conn, settings, segments=supplied, now=NOW)

    spoken = fake_boundaries["synth_calls"]
    assert "Station weather" in spoken
    assert "Station news" in spoken
    # hello, station weather, station news, goodbye = 4 segments.
    assert len(fake_boundaries["concat_inputs"]) == 4
