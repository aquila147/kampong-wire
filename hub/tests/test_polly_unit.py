"""Offline unit tests for hub.polly.

Feature: hub (task 9.2 synthesis + Translate). These run without real AWS:
a fake boto3-style session returns canned clients and records the calls, and a
failure mode is simulated by raising. The dedicated voice-selection property
test (Property 26) lives separately in task 9.6.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

import pytest

from hub import polly


@dataclass(frozen=True)
class FakeSettings:
    language: str
    aws_region: str = "ap-southeast-1"


class _FakeStream:
    """Mimics Polly's streaming AudioStream body with a .read()."""

    def __init__(self, data: bytes) -> None:
        self._buf = io.BytesIO(data)

    def read(self) -> bytes:
        return self._buf.read()


class FakeTranslateClient:
    def __init__(self, recorder: list, *, translated: str = "<translated>") -> None:
        self._recorder = recorder
        self._translated = translated

    def translate_text(self, **kwargs):
        self._recorder.append(("translate_text", kwargs))
        return {"TranslatedText": self._translated}


class FakePollyClient:
    def __init__(self, recorder: list, *, audio: bytes = b"MP3DATA") -> None:
        self._recorder = recorder
        self._audio = audio

    def synthesize_speech(self, **kwargs):
        self._recorder.append(("synthesize_speech", kwargs))
        return {"AudioStream": _FakeStream(self._audio)}


class FakeSession:
    """Injectable stand-in for boto3.session.Session."""

    def __init__(self, recorder: list, *, translate=None, polly_client=None) -> None:
        self._recorder = recorder
        self._translate = translate or FakeTranslateClient(recorder)
        self._polly = polly_client or FakePollyClient(recorder)

    def client(self, service, region_name=None):
        self._recorder.append(("client", {"service": service, "region": region_name}))
        if service == "translate":
            return self._translate
        if service == "polly":
            return self._polly
        raise AssertionError(f"unexpected service: {service}")


def test_voice_for_cantonese_is_hiujin():
    profile = polly.voice_for("cantonese")
    assert profile.voice_id == "Hiujin"
    assert profile.polly_language == "yue-CN"
    assert profile.translate_target == "zh-TW"


def test_voice_for_mandarin_is_zhiyu():
    profile = polly.voice_for("Mandarin")  # case-insensitive
    assert profile.voice_id == "Zhiyu"
    assert profile.polly_language == "cmn-CN"
    assert profile.translate_target == "zh"


def test_voice_for_unknown_language_raises():
    with pytest.raises(polly.SynthesisError):
        polly.voice_for("klingon")


def test_synthesize_translates_then_synthesizes_with_selected_voice():
    recorder: list = []
    session = FakeSession(recorder)
    settings = FakeSettings(language="cantonese", aws_region="ap-southeast-1")

    audio = polly.synthesize("Good morning", settings, session=session)

    assert audio == b"MP3DATA"

    # Translate was called first, EN -> zh-TW for Cantonese.
    translate_calls = [c for c in recorder if c[0] == "translate_text"]
    assert len(translate_calls) == 1
    t_kwargs = translate_calls[0][1]
    assert t_kwargs["Text"] == "Good morning"
    assert t_kwargs["SourceLanguageCode"] == "en"
    assert t_kwargs["TargetLanguageCode"] == "zh-TW"

    # Polly synthesised the translated text with the Cantonese neural voice.
    synth_calls = [c for c in recorder if c[0] == "synthesize_speech"]
    assert len(synth_calls) == 1
    s_kwargs = synth_calls[0][1]
    assert s_kwargs["Text"] == "<translated>"
    assert s_kwargs["VoiceId"] == "Hiujin"
    assert s_kwargs["LanguageCode"] == "yue-CN"
    assert s_kwargs["Engine"] == "neural"
    assert s_kwargs["OutputFormat"] == "mp3"

    # Region flows from settings into every client build.
    client_calls = [c for c in recorder if c[0] == "client"]
    assert all(c[1]["region"] == "ap-southeast-1" for c in client_calls)


def test_synthesize_mandarin_uses_zhiyu_and_zh():
    recorder: list = []
    session = FakeSession(recorder)
    settings = FakeSettings(language="mandarin")

    polly.synthesize("The weather is sunny", settings, session=session)

    assert recorder[0] == ("client", {"service": "translate", "region": "ap-southeast-1"})
    t_kwargs = next(c[1] for c in recorder if c[0] == "translate_text")
    assert t_kwargs["TargetLanguageCode"] == "zh"
    s_kwargs = next(c[1] for c in recorder if c[0] == "synthesize_speech")
    assert s_kwargs["VoiceId"] == "Zhiyu"
    assert s_kwargs["LanguageCode"] == "cmn-CN"


def test_translate_failure_raises_synthesis_error_and_skips_polly():
    recorder: list = []

    class BoomTranslate:
        def translate_text(self, **kwargs):
            raise RuntimeError("translate down")

    session = FakeSession(recorder, translate=BoomTranslate())
    settings = FakeSettings(language="cantonese")

    with pytest.raises(polly.SynthesisError):
        polly.synthesize("hello", settings, session=session)

    # Polly is never reached when translation fails.
    assert not any(c[0] == "synthesize_speech" for c in recorder)


def test_polly_failure_raises_synthesis_error():
    recorder: list = []

    class BoomPolly:
        def synthesize_speech(self, **kwargs):
            raise RuntimeError("polly down")

    session = FakeSession(recorder, polly_client=BoomPolly())
    settings = FakeSettings(language="mandarin")

    with pytest.raises(polly.SynthesisError):
        polly.synthesize("hello", settings, session=session)


def test_empty_audio_is_treated_as_failure():
    recorder: list = []
    session = FakeSession(
        recorder, polly_client=FakePollyClient(recorder, audio=b"")
    )
    settings = FakeSettings(language="cantonese")

    with pytest.raises(polly.SynthesisError):
        polly.synthesize("hello", settings, session=session)
