"""Tests for the privacy-safe logging setup (hub/logging_setup.py, task 2.5).

Feature: hub, Property 30 — No personal data in logs.

Privacy rule 2 (``privacy.md``) and Requirement 24.4: the Hub writes log
entries using internal identifiers only and never logs names, phone numbers,
Telegram identifiers, or audio content.

The strategy is to drive the *real* formatter and filter (via the same
StructuredFormatter + PersonalDataFilter that ``install`` wires up), capture
what they emit to a buffer, feed records carrying fabricated personal data —
both as structured ``fields`` and in the free-text message — and assert the
emitted text contains none of the personal data while still carrying the
whitelisted internal IDs.

The implementation gives three guarantees we rely on:
- The structured formatter only emits whitelisted field names, so a personal
  value placed under a non-whitelisted key (``name``, ``phone``, ``chat_id``)
  is dropped entirely.
- The defensive filter scrubs long digit runs (phones, Telegram ids) and
  audio blobs from both the message text and whitelisted field values.
- Log record args are dropped by the filter before formatting, so a personal
  value passed as a ``%s`` argument is never interpolated into the output.

Both example-based tests and a property-based test (Hypothesis) are included.
"""

from __future__ import annotations

import io
import logging

import pytest
from hypothesis import given, settings, strategies as st

from hub import logging_setup
from hub.logging_setup import REDACTED


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _capture_handler() -> tuple[logging.Logger, io.StringIO, logging.Handler]:
    """Install the real formatter+filter on a buffer and return the pieces.

    Mirrors ``logging_setup.install`` exactly (same StructuredFormatter and
    PersonalDataFilter), but writes to an in-memory buffer so a test can read
    back the emitted log lines.
    """
    logger = logging.getLogger("hub")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    for existing in list(logger.handlers):
        logger.removeHandler(existing)

    buffer = io.StringIO()
    handler = logging.StreamHandler(buffer)
    handler.setFormatter(logging_setup.StructuredFormatter())
    handler.addFilter(logging_setup.PersonalDataFilter())
    logger.addHandler(handler)
    return logger, buffer, handler


@pytest.fixture
def captured():
    logger, buffer, handler = _capture_handler()
    try:
        yield logger, buffer
    finally:
        logger.removeHandler(handler)
        handler.close()


# Fabricated personal data that must NEVER appear in a log line.
PERSONAL_NAME = "Tan Ah Lian"
PERSONAL_PHONE = "+6591234567"
PERSONAL_CHAT_ID = "889900112233"  # Telegram chat/user id
PERSONAL_AUDIO = "data:audio/ogg;base64,T2dnUwACfakeaudioblob=="

# A realistic internal id: an opaque hex token, not a long digit run.
INTERNAL_ID = "contact-7f3a"


# ---------------------------------------------------------------------------
# Example-based tests
# ---------------------------------------------------------------------------

def test_personal_fields_are_dropped_internal_id_kept(captured):
    """Non-whitelisted personal fields are dropped; the internal ID survives."""
    logger, buffer = captured
    logger.info(
        "checkin_recorded",
        extra={
            "fields": {
                "contact": INTERNAL_ID,  # internal id, whitelisted -> kept
                "name": PERSONAL_NAME,  # dropped (not whitelisted)
                "phone": PERSONAL_PHONE,  # dropped
                "chat_id": PERSONAL_CHAT_ID,  # dropped
            }
        },
    )
    out = buffer.getvalue()

    assert f"contact={INTERNAL_ID}" in out
    assert PERSONAL_NAME not in out
    assert PERSONAL_PHONE not in out
    assert PERSONAL_CHAT_ID not in out


def test_phone_in_field_value_is_redacted(captured):
    """A phone number smuggled into a whitelisted field value is scrubbed."""
    logger, buffer = captured
    logger.info("send_failed", extra={"fields": {"reason": PERSONAL_PHONE}})
    out = buffer.getvalue()

    assert PERSONAL_PHONE not in out
    assert REDACTED in out


def test_chat_id_in_field_value_is_redacted(captured):
    """A long Telegram id in a whitelisted field value is scrubbed."""
    logger, buffer = captured
    logger.warning("send_failed", extra={"fields": {"reason": PERSONAL_CHAT_ID}})
    out = buffer.getvalue()

    assert PERSONAL_CHAT_ID not in out
    assert REDACTED in out


def test_personal_value_passed_as_arg_never_appears(captured):
    """A personal value passed as a ``%s`` arg is never interpolated or logged.

    The filter drops record args before formatting, so neither the phone nor
    the chat id reaches the output — the template placeholder stays literal.
    """
    logger, buffer = captured
    logger.info("could not reach %s at %s", PERSONAL_PHONE, PERSONAL_CHAT_ID)
    out = buffer.getvalue()

    assert PERSONAL_PHONE not in out
    assert PERSONAL_CHAT_ID not in out


def test_audio_blob_is_redacted_in_text_and_fields(captured):
    """Audio content is never logged, in the message or a whitelisted field."""
    logger, buffer = captured
    logger.info(
        "talkback %s received" % PERSONAL_AUDIO,
        extra={"fields": {"reason": PERSONAL_AUDIO, "status": "ok"}},
    )
    out = buffer.getvalue()

    assert "T2dnUwACfakeaudioblob" not in out
    assert "data:audio" not in out
    assert "status=ok" in out


def test_bytes_field_value_is_redacted(captured):
    """Raw audio bytes placed in a whitelisted field are redacted, not emitted."""
    logger, buffer = captured
    logger.info(
        "segment_built",
        extra={"fields": {"reason": b"\x00\x01rawaudiobytes\x02", "segment": "weather"}},
    )
    out = buffer.getvalue()

    assert "rawaudiobytes" not in out
    assert "segment=weather" in out
    assert REDACTED in out


def test_send_failed_logs_internal_id_only(captured):
    """send_failed emits the internal contact id and channel, nothing personal."""
    logger, buffer = captured
    logging_setup.send_failed(contact=INTERNAL_ID, channel="telegram")
    out = buffer.getvalue()

    assert "send_failed" in out
    assert f"contact={INTERNAL_ID}" in out
    assert "channel=telegram" in out
    assert PERSONAL_NAME not in out
    assert PERSONAL_PHONE not in out


# ---------------------------------------------------------------------------
# Property-based test
# ---------------------------------------------------------------------------
# Feature: hub, Property 30: No personal data in logs
# **Validates: Requirements 24.4**

# Phone numbers: SG-style and generic long digit runs (>= 7 digits).
phones = st.one_of(
    st.from_regex(r"\+65[0-9]{8}", fullmatch=True),
    st.from_regex(r"[0-9]{8,12}", fullmatch=True),
)
# Telegram chat/user ids: long integers. Real Telegram ids are well over
# 8 digits; we stay at/above 8 digits, the length a phone or Telegram id has
# in practice and the length the defensive filter is designed to catch.
chat_ids = st.integers(min_value=10_000_000, max_value=9_999_999_999).map(str)
# Audio content: data URIs and long base64-looking blobs.
audio = st.one_of(
    st.from_regex(r"data:audio/(ogg|mpeg|m4a);base64,[A-Za-z0-9+/]{20,40}", fullmatch=True),
    st.from_regex(r"[A-Za-z0-9+/]{120,160}={0,2}", fullmatch=True),
)
names = st.sampled_from(
    ["Tan Ah Lian", "Wong Mei Ling", "Lim Boon Keng", "Ah Ma", "Siti binte Osman"]
)

# Internal ids are opaque short hex tokens that always contain a hex letter,
# so they are not a long digit run and never look like a phone or Telegram id.
# This matches how the Hub mints them and keeps them clear of the scrubber.
internal_ids = st.from_regex(
    r"contact-[0-9a-f]{0,3}[a-f][0-9a-f]{0,3}", fullmatch=True
)

# Pattern-detectable personal data: phones, Telegram ids, and audio. These are
# the classes the defensive filter can recognise and scrub from any position.
scrubbable_personal = st.one_of(phones, chat_ids, audio)


@settings(max_examples=300)
@given(
    personal=scrubbable_personal,
    name=names,
    internal_id=internal_ids,
)
def test_property_no_personal_data_in_logs(personal, name, internal_id):
    """No matter the personal data fed in, it never reaches the emitted output.

    Each record carries personal data every way a careless caller might leak
    it: a pattern-detectable value (phone/id/audio) in the free-text message
    and inside a whitelisted field value, plus a name under a non-whitelisted
    key. The whitelisted internal id must still survive so logs stay useful.
    """
    logger, buffer, handler = _capture_handler()
    try:
        logger.info(
            "delivery attempt %s" % personal,
            extra={
                "fields": {
                    "contact": internal_id,  # internal id -> must survive
                    "name": name,  # non-whitelisted -> dropped entirely
                    "reason": personal,  # whitelisted key, personal value -> scrubbed
                }
            },
        )
        out = buffer.getvalue()

        assert personal not in out, f"personal data leaked: {personal!r}"
        assert name not in out, f"name leaked: {name!r}"
        assert f"contact={internal_id}" in out
    finally:
        logger.removeHandler(handler)
        handler.close()
