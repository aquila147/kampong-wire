"""API request/response models and internal record types for the Hub.

Two kinds of type live here:

- **Pydantic models** for the HTTP boundary. The radio PWA speaks camelCase
  (``scheduledTime``, ``audioUrl``, ``deviceId``), so those models carry field
  aliases and serialise by alias. The Station API speaks the same JSON shape
  described in ``design.md``.
- **Plain dataclasses** for internal records passed between the db layer, the
  producer, and the watcher. They never cross the HTTP boundary, so they stay
  simple Python values.

All timestamps on the wire are ISO-8601 strings: radio timestamps arrive in any
offset and are parsed to UTC-aware datetimes by ``hub.timeutil`` before reaching
the database or ``core.evaluate``; ``scheduledTime`` is rendered in SGT
(``HH:MM:SS+08:00``) on the way out. The database stores file paths only, so the
internal records carry ``audio_path`` strings, never audio bytes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# Segment kinds (shared by the internal Segment record and the station model)
# ---------------------------------------------------------------------------

# The canonical programme order is a subsequence of these kinds, with the
# family segments (family_text / family_voice) placed first (safety rule 9).
SegmentKind = Literal[
    "hello",
    "family_text",
    "family_voice",
    "weather",
    "scam",
    "news",
    "goodbye",
]


# ---------------------------------------------------------------------------
# Radio API models
# ---------------------------------------------------------------------------


class ProgrammeMetadata(BaseModel):
    """The ``metadata`` block of a programme response."""

    duration: int  # seconds
    language: str  # "cantonese" | "mandarin" | ...


class ProgrammeResponse(BaseModel):
    """Response body for ``GET /api/programme``.

    Shape (design.md "Radio API Design")::

        {
          "id": "2026-01-18",
          "scheduledTime": "08:00:00+08:00",
          "audioUrl": "https://hub.example/media/programmes/2026-01-18.m4a",
          "metadata": { "duration": 95, "language": "cantonese" }
        }

    ``scheduledTime`` is the stored UTC programme time rendered in SGT, and
    ``audioUrl`` is ``PUBLIC_BASE_URL + /media/programmes/<id>.m4a``.
    """

    model_config = ConfigDict(populate_by_name=True)

    id: str
    scheduled_time: str = Field(alias="scheduledTime")
    audio_url: str = Field(alias="audioUrl")
    metadata: ProgrammeMetadata


class CheckInRequest(BaseModel):
    """Body for ``POST /api/checkin``: ``{"timestamp": "<ISO>", "deviceId": "<id>"}``.

    ``timestamp`` may carry any offset; the Hub parses it to a UTC-aware
    datetime (rejecting unparseable values with 400 before reaching core).
    """

    model_config = ConfigDict(populate_by_name=True)

    timestamp: str
    device_id: str = Field(alias="deviceId")


class HeartbeatRequest(BaseModel):
    """Body for ``POST /api/heartbeat``: ``{"timestamp": "<ISO>", "deviceId": "<id>"}``."""

    model_config = ConfigDict(populate_by_name=True)

    timestamp: str
    device_id: str = Field(alias="deviceId")


# ---------------------------------------------------------------------------
# Station API models
# ---------------------------------------------------------------------------


class StationSegment(BaseModel):
    """One Station-supplied segment: ``{"kind": ..., "text": ...}``.

    The Station supplies spoken segments (weather/scam/news-style content) in
    place of the Hub's own sources for a single build; ``text`` is the English
    source line that the producer translates and synthesises.
    """

    kind: str
    text: Optional[str] = None


class StationProgrammeRequest(BaseModel):
    """Body for ``POST /api/station/programme``: ``{"segments": [{"kind", "text"}]}``."""

    segments: list[StationSegment]


class StationStateResponse(BaseModel):
    """Response body for ``GET /api/station/state``: the current safety state.

    A read-only snapshot of what the watcher reasons over, so the Station can
    show the senior's status. Times are rendered in SGT. It carries no personal
    data, only the ladder level, acknowledgement, and the daily flags.
    """

    model_config = ConfigDict(populate_by_name=True)

    paused: bool
    today_checked_in: bool = Field(alias="todayCheckedIn")
    ladder_done_today: bool = Field(alias="ladderDoneToday")
    offline_notified: bool = Field(alias="offlineNotified")
    ladder_level: int = Field(alias="ladderLevel")  # 0 = not started, 1..3
    ladder_acknowledged: bool = Field(alias="ladderAcknowledged")
    ladder_resolved: bool = Field(alias="ladderResolved")
    last_checkin: Optional[str] = Field(default=None, alias="lastCheckin")  # SGT display
    last_heartbeat: Optional[str] = Field(default=None, alias="lastHeartbeat")  # SGT display


# ---------------------------------------------------------------------------
# Internal records (not serialised over HTTP)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Contact:
    """A person on the roster, resolved from a ``contacts`` row.

    ``internal_id`` is the opaque id used in logs; ``telegram_chat_id`` is kept
    only for sending and is never logged.
    """

    internal_id: str
    role: Literal["family", "neighbour", "care"]
    telegram_chat_id: str
    consent: bool


@dataclass(frozen=True)
class FamilyMessage:
    """A pending or played family message, from a ``family_messages`` row.

    Text messages carry ``text``; voice notes carry ``audio_path`` (a file path
    only, never audio bytes) so they play back in the sender's own voice.
    """

    id: int
    sender_id: str
    kind: Literal["text", "voice"]
    text: Optional[str] = None
    audio_path: Optional[str] = None


@dataclass
class Segment:
    """One programme segment assembled by the producer.

    ``kind`` is one of the :data:`SegmentKind` values including ``scam``.
    Spoken segments (hello/weather/scam/news/goodbye and ``family_text``) carry
    ``text`` to synthesise; audio segments (``family_voice`` and any already
    rendered segment) carry ``audio_path`` to insert as-is without TTS.
    """

    kind: SegmentKind
    text: Optional[str] = None
    audio_path: Optional[str] = None
