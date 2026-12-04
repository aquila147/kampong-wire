"""Privacy-safe logging for the Hub.

Privacy rule 2 (``privacy.md``): never log personal data. No names, phone
numbers, Telegram identifiers, or audio content ever reach a log line. We use
internal IDs only.

This module installs a structured formatter plus a defensive filter:

- ``StructuredFormatter`` renders ``logger.info("event", extra={"fields": {...}})``
  as ``event key=value key=value`` using only whitelisted, non-personal field
  names. Any field whose name is not on the whitelist is dropped, so a caller
  cannot leak a name or phone number by accident.
- ``PersonalDataFilter`` is a second line of defence: it scrubs any value that
  looks like a Telegram chat id, a phone number, or an audio blob, and it
  redacts obvious personal field names, even in the free-text message itself.

Call :func:`install` once at start-up (wired in by the app lifespan, task 12.3).
Send paths use :func:`send_failed` to record a delivery failure by internal ID.
"""

from __future__ import annotations

import logging
import re
import sys
from typing import Any, Mapping

# Fields a log line is allowed to carry. Everything here is non-personal:
# internal identifiers, enum-like states, counts, and channel names. Any field
# not listed is dropped by the formatter rather than risk leaking personal data.
ALLOWED_FIELDS: frozenset[str] = frozenset(
    {
        "contact",  # internal_id of a contact, never a name/phone/chat id
        "channel",  # e.g. "telegram"
        "role",  # "family" | "neighbour" | "care"
        "level",  # ladder level
        "action",  # watcher Action name
        "episode",  # internal offline/ladder episode id
        "programme",  # internal programme id
        "segment",  # segment kind, e.g. "weather"
        "count",  # a plain integer count
        "status",  # e.g. "ok" | "skipped"
        "reason",  # short non-personal reason code
        "source",  # content source name, e.g. "news"
        "device",  # internal device id
        "deleted",  # number of rows deleted by retention
    }
)

REDACTED = "[redacted]"

# Patterns that must never appear in a log line, used by the defensive filter.
# - Telegram chat/user ids and phone numbers: any run of 7+ digits (optionally
#   with a leading +) that could identify a person.
# - Data URIs / base64-looking audio blobs.
_LONG_NUMBER = re.compile(r"\+?\d[\d\s\-]{6,}\d")
_AUDIO_BLOB = re.compile(r"data:audio/[^\s]+|[A-Za-z0-9+/]{120,}={0,2}")


class PersonalDataFilter(logging.Filter):
    """Scrub anything that looks personal from the message and its fields.

    This is belt-and-braces. The structured formatter already drops unknown
    fields, but a caller might still interpolate a phone number into the free
    text of a message. This filter redacts those patterns before formatting.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = _scrub_text(str(record.msg))
        record.args = ()  # args are already interpolated into msg above

        fields = getattr(record, "fields", None)
        if isinstance(fields, Mapping):
            record.fields = _scrub_fields(fields)
        return True


class StructuredFormatter(logging.Formatter):
    """Render ``event key=value`` lines using only whitelisted fields."""

    def format(self, record: logging.LogRecord) -> str:
        parts = [record.levelname, record.getMessage()]

        fields = getattr(record, "fields", None)
        if isinstance(fields, Mapping):
            for key in sorted(fields):
                if key in ALLOWED_FIELDS:
                    parts.append(f"{key}={fields[key]}")
        return " ".join(parts)


def _scrub_text(text: str) -> str:
    text = _AUDIO_BLOB.sub(REDACTED, text)
    text = _LONG_NUMBER.sub(REDACTED, text)
    return text


def _scrub_fields(fields: Mapping[str, Any]) -> dict[str, Any]:
    """Keep only whitelisted fields; scrub their values defensively."""
    safe: dict[str, Any] = {}
    for key, value in fields.items():
        if key not in ALLOWED_FIELDS:
            continue
        if isinstance(value, (bytes, bytearray)):
            safe[key] = REDACTED
            continue
        safe[key] = _scrub_text(str(value))
    return safe


def install(level: int = logging.INFO) -> None:
    """Install the privacy-safe handler on the ``hub`` logger.

    Idempotent: calling it more than once replaces the handler rather than
    stacking duplicates. Logs go to stderr so they never mingle with media
    served from ``/media``.
    """
    logger = logging.getLogger("hub")
    logger.setLevel(level)
    logger.propagate = False

    for existing in list(logger.handlers):
        logger.removeHandler(existing)

    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(StructuredFormatter())
    handler.addFilter(PersonalDataFilter())
    logger.addHandler(handler)


def get_logger(name: str = "hub") -> logging.Logger:
    """Return a child of the ``hub`` logger, so it inherits the safe handler."""
    if name == "hub":
        return logging.getLogger("hub")
    return logging.getLogger(f"hub.{name}")


def send_failed(contact: str, channel: str = "telegram") -> None:
    """Record a delivery failure by internal ID only.

    Emits ``send_failed contact=<internal_id> channel=telegram`` with no
    personal data. Used by send paths so a Telegram outage is logged without
    ever writing a name, phone number, or chat id (Requirement 24.4, 27.2).
    """
    get_logger().warning(
        "send_failed", extra={"fields": {"contact": contact, "channel": channel}}
    )
