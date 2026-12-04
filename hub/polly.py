"""Amazon Polly synthesis with Amazon Translate (Requirements 18.1-18.3).

The Producer hands this module English source text and gets back spoken audio
bytes in Ah Ma's language. Two AWS services are used, both reached through
boto3:

1. **Amazon Translate** turns the English source line into the target language
   written form before anything is spoken (Requirement 18.3).
2. **Amazon Polly** synthesises that translated text with a neural voice
   selected by ``LANGUAGE`` (Requirement 18.1, 18.2):

   - Cantonese -> neural voice **Hiujin** (Polly language ``yue-CN``), with
     Translate producing Traditional Chinese (``zh-TW``), the written form
     Cantonese voices read.
   - Mandarin -> neural voice **Zhiyu** (Polly language ``cmn-CN``), with
     Translate producing Simplified Chinese (``zh``).

AWS credentials and the region come only from the environment: boto3 reads the
standard ``AWS_*`` variables, and the region is passed from
``Settings.aws_region``. No secret value appears in this source (Requirement
25.2).

Every failure (translate or synthesis) is raised, never swallowed, so the
caller in ``producer.py`` can skip just that one spoken segment and keep
building the rest of the programme (design: "A Polly/Translate failure skips
the affected spoken segment").
"""

from __future__ import annotations

from dataclasses import dataclass

# Polly output format and container. The producer concatenates segment audio
# into one AAC M4A; MP3 is a safe, widely supported Polly neural output that
# ffmpeg re-encodes cleanly during concat (media.py, task 9.1).
OUTPUT_FORMAT = "mp3"
ENGINE = "neural"


@dataclass(frozen=True)
class VoiceProfile:
    """The Polly voice and the Translate/Polly language codes for a language."""

    voice_id: str  # Polly VoiceId, e.g. "Hiujin"
    polly_language: str  # Polly LanguageCode, e.g. "yue-CN"
    translate_target: str  # Amazon Translate target code, e.g. "zh-TW"


# Language selection by the configured ``LANGUAGE`` value (lower-cased).
#
# - Cantonese is written in Traditional Chinese, so Translate targets "zh-TW"
#   and Polly speaks it with the Cantonese neural voice Hiujin ("yue-CN").
# - Mandarin targets Simplified Chinese "zh" and is spoken by Zhiyu ("cmn-CN").
_VOICES: dict[str, VoiceProfile] = {
    "cantonese": VoiceProfile(
        voice_id="Hiujin",
        polly_language="yue-CN",
        translate_target="zh-TW",
    ),
    "mandarin": VoiceProfile(
        voice_id="Zhiyu",
        polly_language="cmn-CN",
        translate_target="zh",
    ),
}

# The English source language code handed to Amazon Translate.
SOURCE_LANGUAGE = "en"


class SynthesisError(RuntimeError):
    """Raised when translation or synthesis fails for a segment.

    The producer catches this and skips only the affected spoken segment.
    """


def voice_for(language: str) -> VoiceProfile:
    """Return the :class:`VoiceProfile` for a configured ``LANGUAGE`` value.

    Cantonese -> Hiujin, Mandarin -> Zhiyu. Matching is case-insensitive and
    tolerant of surrounding whitespace. Raises :class:`SynthesisError` for an
    unknown language so a misconfiguration surfaces as a skipped segment
    rather than a wrong voice.
    """
    profile = _VOICES.get((language or "").strip().lower())
    if profile is None:
        raise SynthesisError(f"No Polly voice configured for language: {language!r}")
    return profile


def _make_client(service: str, settings, session):
    """Build a boto3 client for ``service`` in the configured region.

    ``session`` is injectable for tests (a fake session recording calls and
    returning canned clients); in production it defaults to a real
    ``boto3.session.Session``. boto3 reads AWS credentials from the environment.
    """
    if session is None:
        import boto3  # imported lazily so tests need not install real creds

        session = boto3.session.Session()
    return session.client(service, region_name=getattr(settings, "aws_region", None))


def translate_en(text: str, target_language: str, settings, *, session=None) -> str:
    """Translate English ``text`` into ``target_language`` via Amazon Translate.

    Raises :class:`SynthesisError` on any client failure so the caller can skip
    the segment.
    """
    try:
        client = _make_client("translate", settings, session)
        response = client.translate_text(
            Text=text,
            SourceLanguageCode=SOURCE_LANGUAGE,
            TargetLanguageCode=target_language,
        )
        return response["TranslatedText"]
    except SynthesisError:
        raise
    except Exception as exc:  # noqa: BLE001 - boto3 raises many client errors
        raise SynthesisError(f"Amazon Translate failed: {exc}") from exc


def synthesize(text: str, settings, *, session=None) -> bytes:
    """Translate English ``text`` then synthesise it, returning audio bytes.

    The voice is chosen from ``settings.language`` (Hiujin for Cantonese, Zhiyu
    for Mandarin). The English source is translated to the voice's written form
    with Amazon Translate (Requirement 18.3), then spoken by the Polly neural
    voice (Requirements 18.1, 18.2). The returned bytes are an ``mp3`` stream
    that ``media.py`` concatenates into the final AAC M4A.

    Any translate or synthesis failure is raised as :class:`SynthesisError`, so
    the producer skips only this spoken segment and still builds the programme.

    ``session`` is injectable for tests; when ``None`` a real boto3 session is
    created and AWS credentials are read from the environment.
    """
    profile = voice_for(getattr(settings, "language", ""))

    translated = translate_en(
        text, profile.translate_target, settings, session=session
    )

    try:
        client = _make_client("polly", settings, session)
        response = client.synthesize_speech(
            Text=translated,
            VoiceId=profile.voice_id,
            LanguageCode=profile.polly_language,
            Engine=ENGINE,
            OutputFormat=OUTPUT_FORMAT,
        )
        stream = response["AudioStream"]
        # Polly returns a streaming body with .read(); tolerate raw bytes too.
        audio = stream.read() if hasattr(stream, "read") else stream
        if not audio:
            raise SynthesisError("Amazon Polly returned empty audio")
        return audio
    except SynthesisError:
        raise
    except Exception as exc:  # noqa: BLE001 - boto3 raises many client errors
        raise SynthesisError(f"Amazon Polly failed: {exc}") from exc
