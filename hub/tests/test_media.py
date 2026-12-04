"""Tests for the ffmpeg media helper (task 9.1).

Feature: hub, task 9.1 (Requirements 4.4, 18.4).

These tests exercise the real ffmpeg binary bundled by ``imageio-ffmpeg`` when
it is runnable, generating tiny synthetic tones so no real audio assets are
needed. If the binary cannot run in this environment, every real-audio test is
skipped; the command-construction tests below never touch the binary and always
run, so the module stays meaningfully covered either way.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from hub import media


# ---------------------------------------------------------------------------
# Binary availability probe
# ---------------------------------------------------------------------------

def _ffmpeg_runnable() -> bool:
    try:
        exe = media.ffmpeg_exe()
        subprocess.run([exe, "-version"], capture_output=True, check=True)
        return True
    except Exception:  # noqa: BLE001 - any failure means "cannot run here"
        return False


ffmpeg_required = pytest.mark.skipif(
    not _ffmpeg_runnable(),
    reason="ffmpeg binary from imageio-ffmpeg is not runnable in this environment",
)


def _make_tone(path: Path, *, seconds: float = 1.0, codec: str = "aac") -> Path:
    """Generate a short mono sine-wave file at ``path`` using ffmpeg directly."""
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        media.ffmpeg_exe(),
        "-nostdin",
        "-y",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={seconds}",
        "-c:a",
        codec,
        str(path),
    ]
    subprocess.run(cmd, capture_output=True, check=True)
    return path


# ---------------------------------------------------------------------------
# Command-construction tests (no real binary needed)
# ---------------------------------------------------------------------------

def test_m4a_to_ogg_default_destination_and_opus_codec(monkeypatch, tmp_path):
    """m4a_to_ogg defaults to a sibling .ogg and requests the Opus codec."""
    src = tmp_path / "talkback.m4a"
    src.write_bytes(b"not-real-audio")

    captured: dict[str, list[str]] = {}

    def fake_run(args):
        captured["args"] = list(args)

        class _R:
            stdout = ""

        return _R()

    monkeypatch.setattr(media, "_run", fake_run)

    out = media.m4a_to_ogg(str(src))

    assert out == str(src.with_suffix(".ogg"))
    assert "libopus" in captured["args"]
    assert "-i" in captured["args"]
    assert str(src) in captured["args"]


def test_concat_builds_filter_complex_for_each_segment(monkeypatch, tmp_path):
    """concat wires one input per segment and an N-way concat filter to AAC."""
    segs = []
    for i in range(3):
        p = tmp_path / f"seg{i}.m4a"
        p.write_bytes(b"x")
        segs.append(str(p))
    dst = tmp_path / "out.m4a"

    captured: dict[str, list[str]] = {}

    def fake_run(args):
        captured["args"] = list(args)

        class _R:
            stdout = ""

        return _R()

    monkeypatch.setattr(media, "_run", fake_run)

    out = media.concat(segs, str(dst))

    assert out == str(dst)
    args = captured["args"]
    assert args.count("-i") == 3
    filter_idx = args.index("-filter_complex")
    assert "concat=n=3:v=0:a=1[out]" in args[filter_idx + 1]
    assert "aac" in args


def test_concat_rejects_empty_segment_list(tmp_path):
    with pytest.raises(media.MediaError):
        media.concat([], str(tmp_path / "out.m4a"))


def test_convert_raises_when_source_missing(tmp_path):
    with pytest.raises(media.MediaError):
        media.convert(str(tmp_path / "nope.m4a"), str(tmp_path / "out.ogg"))


def test_run_raises_media_error_on_nonzero_exit(monkeypatch):
    """A non-zero ffmpeg exit surfaces as MediaError with the stderr tail."""

    def fake_subprocess_run(cmd, **kwargs):
        class _R:
            returncode = 1
            stdout = ""
            stderr = "boom"

        return _R()

    monkeypatch.setattr(subprocess, "run", fake_subprocess_run)

    with pytest.raises(media.MediaError) as exc:
        media._run(["-version"])
    assert "boom" in str(exc.value)


# ---------------------------------------------------------------------------
# Real-audio tests (skipped when the binary is unavailable)
# ---------------------------------------------------------------------------

@ffmpeg_required
def test_m4a_to_ogg_produces_playable_opus(tmp_path):
    src = _make_tone(tmp_path / "talk.m4a", seconds=1.0, codec="aac")
    out = media.m4a_to_ogg(str(src))
    out_path = Path(out)
    assert out_path.is_file()
    assert out_path.stat().st_size > 0
    assert out_path.suffix == ".ogg"


@ffmpeg_required
def test_ogg_to_m4a_round_trips(tmp_path):
    src = _make_tone(tmp_path / "talk.m4a", seconds=1.0, codec="aac")
    ogg = media.m4a_to_ogg(str(src))
    back = media.ogg_to_m4a(ogg)
    assert Path(back).is_file()
    assert Path(back).stat().st_size > 0


@ffmpeg_required
def test_concat_joins_segments_into_one_m4a(tmp_path):
    seg0 = _make_tone(tmp_path / "a.m4a", seconds=1.0, codec="aac")
    seg1 = _make_tone(tmp_path / "b.m4a", seconds=1.0, codec="aac")
    dst = tmp_path / "programme.m4a"
    media.concat([str(seg0), str(seg1)], str(dst))
    assert dst.is_file()
    # Two one-second tones joined should be close to two seconds.
    total = media.duration(str(dst))
    assert 1.5 <= total <= 2.6


@ffmpeg_required
def test_duration_estimates_known_length(tmp_path):
    src = _make_tone(tmp_path / "tone.m4a", seconds=2.0, codec="aac")
    secs = media.duration(str(src))
    assert 1.6 <= secs <= 2.4
