"""Telegram bot: onboarding, consent, and the family-only message guard.

This module is the Hub's Telegram surface. It is deliberately split into two
layers so the safety-critical behaviour can be unit-tested without a live
Telegram connection or even the ``python-telegram-bot`` package installed:

- **Pure core (tested directly).** Small functions that take plain Python
  values (a chat id, a text, raw voice bytes, a db connection, the settings)
  and return a plain :class:`BotReply` describing what the bot should say and
  send. They hold no Telegram objects, do no network I/O, and never raise on a
  stranger's message. The consent flow, the family-only guard, and family
  message storage all live here:

    - :func:`handle_start`      -> ``/start <code>`` onboarding
    - :func:`handle_consent`    -> the "I agree" / "No thanks" button press
    - :func:`handle_message`    -> an inbound text or voice message (guarded)

- **Thin PTB wiring (not unit-tested).** :func:`build_application` builds the
  ``python-telegram-bot`` ``Application`` and registers async handlers that
  translate real ``Update`` / ``Context`` objects into calls on the pure core
  and then perform the reply. ``python-telegram-bot`` is imported lazily inside
  that function so importing this module never requires the package. Task 7.2
  extends the same ``Application`` with notifications, ladder alerts,
  acknowledgement callbacks, and the ``/pause`` ``/resume`` ``/status``
  ``/rebuild`` commands, so the wiring is kept small and obvious here.

Privacy (privacy.md rule 2): a contact's Telegram chat id is stored only in
``contacts.telegram_chat_id`` for sending and is never logged. The pure core
logs by internal id only; a stranger's message is dropped without logging the
sender (safety rule 8 / family-only).

Pending consent is held transiently in memory, keyed by chat id, until the
button press resolves it. Nothing is written to the database until the person
presses "I agree" (Requirement 6.5): a ``contacts`` row is created then with
``consent = 1`` and ``consent_at = now``. "No thanks" and invalid codes store
nothing (Requirements 6.3, 6.4).
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional

from . import db
from .config import Settings
from .logging_setup import get_logger

_log = get_logger("telegram")


# ---------------------------------------------------------------------------
# Roles and the invite-code lookup
# ---------------------------------------------------------------------------

# The three roles a person can join as, and the callback-data / internal value
# each maps to. Level 1 = family, level 2 = neighbour, level 3 = care (see
# hub/contacts.py). The invite code for each comes from Settings (env only).
ROLE_FAMILY = "family"
ROLE_NEIGHBOUR = "neighbour"
ROLE_CARE = "care"

# Callback-data payloads for the inline consent buttons. Kept short and
# non-personal; they carry no name, phone number, or chat id.
CONSENT_AGREE = "consent:agree"
CONSENT_DECLINE = "consent:decline"


def _role_for_code(settings: Settings, code: str) -> Optional[str]:
    """Return the role a ``/start`` invite code grants, or ``None`` if unknown.

    Matched against the three configured invite codes (``INVITE_FAMILY``,
    ``INVITE_NEIGHBOUR``, ``INVITE_CARE``). An unknown code returns ``None`` so
    the caller declines without storing anything (Requirement 6.4).
    """
    code = (code or "").strip()
    if not code:
        return None
    if code == settings.invite_family:
        return ROLE_FAMILY
    if code == settings.invite_neighbour:
        return ROLE_NEIGHBOUR
    if code == settings.invite_care:
        return ROLE_CARE
    return None


# ---------------------------------------------------------------------------
# In-language wording (elder-ux: Cantonese, Mandarin, English all exist)
# ---------------------------------------------------------------------------
#
# Every user-facing string exists in Cantonese, Mandarin and English. The bot
# speaks family members in the senior's configured LANGUAGE, defaulting to
# English for any other value. These are warm, plain-language descriptions of
# what joining in each role means, plus the two consent confirmations.

# What joining means, per role, per language. Keyed [language][role].
_ROLE_DESCRIPTIONS: Dict[str, Dict[str, str]] = {
    "english": {
        ROLE_FAMILY: (
            "You are being added as family for Ah Ma's radio. Each morning you "
            "can send her a short message, and you will see when she taps her "
            "radio to say she is well. If she does not, you will be the first "
            "to be asked to check on her. Do you agree to join as family?"
        ),
        ROLE_NEIGHBOUR: (
            "You are being added as the neighbour on Ah Ma's list. If her family "
            "cannot be reached when she has not checked in, you will be asked to "
            "look in on her. Do you agree to help as her neighbour?"
        ),
        ROLE_CARE: (
            "You are being added as the care contact on Ah Ma's list. If neither "
            "her family nor her neighbour can be reached when she has not checked "
            "in, you will be asked to check on her. Do you agree to be her care "
            "contact?"
        ),
    },
    "cantonese": {
        ROLE_FAMILY: (
            "你會成為阿嫲個收音機嘅家人。每朝你可以send個短訊畀佢，仲會見到佢撳收音機報平安。"
            "如果佢無撳，你會係第一個收到提示去睇下佢。你同唔同意做家人？"
        ),
        ROLE_NEIGHBOUR: (
            "你會成為阿嫲名單上面嘅鄰居。如果佢無報平安又搵唔到佢屋企人，我哋會請你上去睇下佢。"
            "你同唔同意做佢嘅鄰居幫手？"
        ),
        ROLE_CARE: (
            "你會成為阿嫲名單上面嘅照顧聯絡人。如果佢無報平安，又搵唔到屋企人同鄰居，我哋會請你去睇下佢。"
            "你同唔同意做佢嘅照顧聯絡人？"
        ),
    },
    "mandarin": {
        ROLE_FAMILY: (
            "您将成为阿嬷收音机的家人。每天早上您可以给她发一条短讯，也会看到她按收音机报平安。"
            "如果她没有按，您会是第一个收到提醒去看看她的人。您同意加入成为家人吗？"
        ),
        ROLE_NEIGHBOUR: (
            "您将成为阿嬷名单上的邻居。如果她没有报平安又联系不上她的家人，我们会请您上门看看她。"
            "您同意作为邻居帮忙吗？"
        ),
        ROLE_CARE: (
            "您将成为阿嬷名单上的看护联系人。如果她没有报平安，又联系不上家人和邻居，我们会请您去看看她。"
            "您同意作为她的看护联系人吗？"
        ),
    },
}

# Button labels per language: "I agree" and "No thanks".
_AGREE_LABEL: Dict[str, str] = {
    "english": "I agree",
    "cantonese": "我同意",
    "mandarin": "我同意",
}
_DECLINE_LABEL: Dict[str, str] = {
    "english": "No thanks",
    "cantonese": "唔使喇",
    "mandarin": "不用了",
}

# Confirmation shown after pressing "I agree".
_AGREED_CONFIRM: Dict[str, str] = {
    "english": "Thank you. You are now on Ah Ma's list.",
    "cantonese": "多謝你。你已經加入咗阿嫲嘅名單。",
    "mandarin": "谢谢您。您已经加入阿嬷的名单。",
}

# Confirmation shown after pressing "No thanks": nothing was stored.
_DECLINED_CONFIRM: Dict[str, str] = {
    "english": "No problem. Nothing was saved, and you were not added.",
    "cantonese": "無問題。我哋無儲低任何嘢，亦都無加你入去。",
    "mandarin": "没问题。我们没有保存任何资料，也没有把您加进去。",
}

# Shown when a /start code does not match any configured invite code.
_INVALID_CODE: Dict[str, str] = {
    "english": "Sorry, that invite code is not valid. Nothing was saved.",
    "cantonese": "唔好意思，呢個邀請碼唔啱。我哋無儲低任何嘢。",
    "mandarin": "抱歉，这个邀请码无效。我们没有保存任何资料。",
}

# Shown when /start arrives without any code at all.
_MISSING_CODE: Dict[str, str] = {
    "english": "Please use the invite link your family shared with you.",
    "cantonese": "請用屋企人分享畀你嘅邀請連結。",
    "mandarin": "请使用家人分享给您的邀请链接。",
}


def _lang(settings: Settings) -> str:
    """Resolve the configured language to one we have wording for.

    Defaults to English for any unrecognised value so the bot always has
    something warm to say (elder-ux: every message exists in all three).
    """
    language = (settings.language or "").strip().lower()
    return language if language in _ROLE_DESCRIPTIONS else "english"


def role_description(settings: Settings, role: str) -> str:
    """Return the in-language description of what joining in ``role`` means."""
    return _ROLE_DESCRIPTIONS[_lang(settings)][role]


def agree_label(settings: Settings) -> str:
    """Return the in-language "I agree" button label."""
    return _AGREE_LABEL[_lang(settings)]


def decline_label(settings: Settings) -> str:
    """Return the in-language "No thanks" button label."""
    return _DECLINE_LABEL[_lang(settings)]


# ---------------------------------------------------------------------------
# Transient pending-consent store (code -> role, chat id), keyed by chat id
# ---------------------------------------------------------------------------
#
# When someone sends a valid /start code we remember, in memory only, which
# role their chat id is about to join. Nothing is written to the database until
# they press "I agree" (Requirement 6.5). The entry is cleared as soon as the
# button press resolves (agree or decline), so a declined or abandoned flow
# leaves no trace.


@dataclass
class PendingConsent:
    """A role a chat id is about to join, awaiting the consent button press."""

    role: str
    created_at: datetime


@dataclass
class PendingConsentStore:
    """In-memory map of ``chat_id -> PendingConsent`` (transient, not durable).

    Lives for the life of the process. It holds no personal data beyond the
    chat id used as its key, and it is never logged or persisted.
    """

    _pending: Dict[str, PendingConsent] = field(default_factory=dict)

    def put(self, chat_id: str, role: str, now: datetime) -> None:
        self._pending[str(chat_id)] = PendingConsent(role=role, created_at=now)

    def get(self, chat_id: str) -> Optional[PendingConsent]:
        return self._pending.get(str(chat_id))

    def pop(self, chat_id: str) -> Optional[PendingConsent]:
        return self._pending.pop(str(chat_id), None)

    def clear(self) -> None:
        self._pending.clear()


# A module-level default store, used by the PTB wiring. Tests construct their
# own store and pass it to the pure handlers so they stay isolated.
_pending_store = PendingConsentStore()


# ---------------------------------------------------------------------------
# BotReply: a plain description of what the bot should say / do
# ---------------------------------------------------------------------------


@dataclass
class BotReply:
    """What the bot should do in response, as plain data (no Telegram objects).

    The pure handlers return this; the PTB wiring (or a test) interprets it.

    - ``text`` is the message to send back, or ``None`` to stay silent (a
      stranger's message produces ``BotReply()`` -- silence, nothing stored).
    - ``buttons`` is a list of ``(label, callback_data)`` pairs to render as an
      inline keyboard (the consent prompt uses this).
    - ``stored`` records what the handler persisted, for assertions and logging
      by internal id: one of ``None``, ``"contact"``, ``"family_text"``, or
      ``"family_voice"``.
    """

    text: Optional[str] = None
    buttons: List[tuple[str, str]] = field(default_factory=list)
    stored: Optional[str] = None


# ---------------------------------------------------------------------------
# Pure core: onboarding / consent
# ---------------------------------------------------------------------------


def handle_start(
    conn: sqlite3.Connection,
    settings: Settings,
    chat_id: str,
    code: str,
    *,
    now: datetime,
    store: Optional[PendingConsentStore] = None,
) -> BotReply:
    """Handle ``/start <code>`` (Requirement 6.1, 6.4).

    A code that matches one of the configured invite codes records a transient
    pending-consent entry for this chat id and replies with the in-language
    description of that role plus the "I agree" / "No thanks" buttons. Nothing
    is written to the database yet (Requirement 6.5).

    A missing or unknown code declines without storing anything and without a
    pending entry (Requirement 6.4).
    """
    store = store if store is not None else _pending_store
    lang = _lang(settings)

    if not (code or "").strip():
        return BotReply(text=_MISSING_CODE[lang])

    role = _role_for_code(settings, code)
    if role is None:
        # Unknown code: decline, store nothing, remember nothing.
        _log.info("start_invalid_code", extra={"fields": {"status": "declined"}})
        return BotReply(text=_INVALID_CODE[lang])

    # Valid code: remember the pending role for this chat id (in memory only)
    # and prompt for consent. No contacts row is written until "I agree".
    store.put(chat_id, role, now)
    _log.info(
        "start_prompt_consent",
        extra={"fields": {"role": role, "status": "pending"}},
    )
    return BotReply(
        text=role_description(settings, role),
        buttons=[
            (_AGREE_LABEL[lang], CONSENT_AGREE),
            (_DECLINE_LABEL[lang], CONSENT_DECLINE),
        ],
    )


def handle_consent(
    conn: sqlite3.Connection,
    settings: Settings,
    chat_id: str,
    decision: str,
    *,
    now: datetime,
    store: Optional[PendingConsentStore] = None,
) -> BotReply:
    """Handle the consent button press (Requirement 6.2, 6.3, 6.5).

    ``decision`` is the inline-button callback data (:data:`CONSENT_AGREE` or
    :data:`CONSENT_DECLINE`).

    - On "I agree" *and* a matching pending entry, a ``contacts`` row is written
      with the pending role, ``consent = 1`` and ``consent_at = now``, and the
      in-language thank-you is returned (Requirement 6.2, 6.5).
    - On "No thanks", the pending entry is discarded and the in-language
      "nothing was saved" confirmation is returned; no row is written
      (Requirement 6.3).
    - With no pending entry (e.g. a stray button press), nothing is stored.
    """
    store = store if store is not None else _pending_store
    lang = _lang(settings)

    pending = store.get(chat_id)

    if decision == CONSENT_DECLINE:
        # Discard any pending entry; store nothing (Requirement 6.3).
        store.pop(chat_id)
        _log.info("consent_declined", extra={"fields": {"status": "declined"}})
        return BotReply(text=_DECLINED_CONFIRM[lang])

    if decision == CONSENT_AGREE:
        if pending is None:
            # No pending role for this chat id: nothing to add, store nothing.
            _log.info(
                "consent_no_pending", extra={"fields": {"status": "ignored"}}
            )
            return BotReply(text=_DECLINED_CONFIRM[lang])

        # Only here do we create the durable contacts row (Requirement 6.5).
        internal_id = uuid.uuid4().hex
        db.upsert_contact(
            conn,
            internal_id=internal_id,
            role=pending.role,
            telegram_chat_id=str(chat_id),
            consent=True,
            consent_at=now,
        )
        store.pop(chat_id)
        _log.info(
            "consent_agreed",
            extra={"fields": {"contact": internal_id, "role": pending.role,
                              "status": "added"}},
        )
        return BotReply(text=_AGREED_CONFIRM[lang], stored="contact")

    # Any other callback data is ignored safely.
    return BotReply()


# ---------------------------------------------------------------------------
# Pure core: family-only message guard (safety rule 8)
# ---------------------------------------------------------------------------
#
# A family voice note is downloaded through an injectable "voice saver" so the
# pure handler never touches Telegram or the filesystem directly in a test. The
# saver takes the raw voice bytes and a destination path and writes the file; it
# returns the path that was stored (path only ever reaches the database).

# Signature: (voice_bytes, dest_path) -> written_path
VoiceSaver = Callable[[bytes, str], str]


def _default_voice_saver(voice_bytes: bytes, dest_path: str) -> str:
    """Write voice bytes to ``dest_path`` and return the path (path-only in DB)."""
    from pathlib import Path

    path = Path(dest_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(voice_bytes)
    return str(path)


def _voice_dest(settings: Settings, sender_id: str, now: datetime) -> str:
    """Compose the on-disk destination for a family voice note.

    Family voice notes are stored under ``MEDIA_DIR`` (alongside talk-back and
    programme audio) so the producer can insert them as their own audio. The
    name uses an opaque id so no personal data appears in the path.
    """
    from pathlib import Path

    stamp = now.strftime("%Y%m%dT%H%M%S")
    name = f"{sender_id}-{stamp}-{uuid.uuid4().hex}.ogg"
    return str(Path(settings.media_dir) / "family" / name)


def handle_message(
    conn: sqlite3.Connection,
    settings: Settings,
    chat_id: str,
    *,
    now: datetime,
    text: Optional[str] = None,
    voice_bytes: Optional[bytes] = None,
    voice_saver: Optional[VoiceSaver] = None,
) -> BotReply:
    """Guard and store an inbound family message (Requirements 7.1, 7.2, 7.3).

    The **family-only guard** (safety rule 8) runs first: the sender's chat id
    is mapped to a ``contacts`` row, and unless that row exists with
    ``role = 'family'``, the message is ignored and nothing is stored or played
    (Requirement 7.2). This returns ``BotReply()`` -- silence -- for a stranger,
    a neighbour, a care contact, or an un-consented row, and never logs the
    sender.

    For a family sender:

    - A **text** message is stored as ``family_messages(kind='text')`` for the
      next programme (Requirement 7.1).
    - A **voice note** is downloaded via ``voice_saver`` and stored as
      ``family_messages(kind='voice', media_path=...)`` -- the path only, never
      the audio bytes -- so it plays back in the sender's own recorded voice
      (Requirement 7.3).

    When both ``text`` and ``voice_bytes`` are given (a captioned voice note),
    the voice note is stored (its own voice is the point); the caption is
    ignored for playback.
    """
    row = db.get_contact_by_chat(conn, str(chat_id))

    # Family-only guard: only a consented family contact may be stored/played.
    if row is None or row["role"] != ROLE_FAMILY or not bool(row["consent"]):
        # Dropped. Do not store, do not play, do not log the sender (rule 8).
        return BotReply()

    sender_id = row["internal_id"]
    saver = voice_saver if voice_saver is not None else _default_voice_saver

    if voice_bytes is not None:
        dest = _voice_dest(settings, sender_id, now)
        media_path = saver(voice_bytes, dest)
        db.store_family_message(
            conn, sender_id, "voice", now, media_path=media_path
        )
        _log.info(
            "family_voice_stored",
            extra={"fields": {"contact": sender_id, "status": "stored"}},
        )
        return BotReply(stored="family_voice")

    if text is not None and text.strip():
        db.store_family_message(conn, sender_id, "text", now, text=text)
        _log.info(
            "family_text_stored",
            extra={"fields": {"contact": sender_id, "status": "stored"}},
        )
        return BotReply(stored="family_text")

    # A family member sent something with no usable content (e.g. an empty
    # edit): store nothing, say nothing. Not a stranger, so no guard concern.
    return BotReply()


# ---------------------------------------------------------------------------
# Thin PTB wiring (imported lazily; not unit-tested)
# ---------------------------------------------------------------------------


def build_application(
    conn: sqlite3.Connection, settings: Settings, *, clock: Optional[Callable[[], datetime]] = None
):
    """Build the ``python-telegram-bot`` ``Application`` and register handlers.

    ``python-telegram-bot`` is imported here, lazily, so importing this module
    never requires the package to be installed (the pure core above and its
    tests do not need it). The handlers are thin adapters: they pull the chat
    id, text, or voice out of the real ``Update``, call the matching pure
    handler, and then carry out the returned :class:`BotReply`.

    ``clock`` supplies ``now`` (UTC-aware); it defaults to the real UTC clock.
    Task 7.2 extends the returned ``Application`` with notification sends,
    ladder alerts, the acknowledgement callback, and the ``/pause`` ``/resume``
    ``/status`` ``/rebuild`` commands.
    """
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
    from telegram.ext import (
        Application,
        CallbackQueryHandler,
        CommandHandler,
        ContextTypes,
        MessageHandler,
        filters,
    )

    now_fn = clock if clock is not None else (lambda: datetime.now(timezone.utc))

    def _keyboard(reply: BotReply):
        if not reply.buttons:
            return None
        return InlineKeyboardMarkup(
            [[InlineKeyboardButton(label, callback_data=data)]
             for (label, data) in reply.buttons]
        )

    async def _on_start(update: "Update", _ctx: "ContextTypes.DEFAULT_TYPE") -> None:
        chat_id = str(update.effective_chat.id)
        # /start <code>: the code is the first argument after the command.
        parts = (update.effective_message.text or "").split(maxsplit=1)
        code = parts[1].strip() if len(parts) > 1 else ""
        reply = handle_start(conn, settings, chat_id, code, now=now_fn())
        if reply.text:
            await update.effective_message.reply_text(
                reply.text, reply_markup=_keyboard(reply)
            )

    async def _on_consent(update: "Update", _ctx: "ContextTypes.DEFAULT_TYPE") -> None:
        query = update.callback_query
        await query.answer()
        chat_id = str(query.message.chat.id)
        reply = handle_consent(conn, settings, chat_id, query.data, now=now_fn())
        if reply.text:
            await query.edit_message_text(reply.text)

    async def _on_message(update: "Update", ctx: "ContextTypes.DEFAULT_TYPE") -> None:
        message = update.effective_message
        chat_id = str(update.effective_chat.id)
        voice_bytes: Optional[bytes] = None
        if message.voice is not None:
            # Download the family voice note; only the saved path reaches the DB.
            tg_file = await message.voice.get_file()
            voice_bytes = bytes(await tg_file.download_as_bytearray())
        reply = handle_message(
            conn,
            settings,
            chat_id,
            now=now_fn(),
            text=message.text,
            voice_bytes=voice_bytes,
        )
        # The guard stays silent for strangers; family messages are stored
        # quietly and surface in the next programme, so no reply is sent here.
        _ = reply

    application = Application.builder().token(settings.telegram_bot_token).build()
    application.add_handler(CommandHandler("start", _on_start))
    application.add_handler(
        CallbackQueryHandler(_on_consent, pattern=r"^consent:(agree|decline)$")
    )
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, _on_message)
    )
    application.add_handler(MessageHandler(filters.VOICE, _on_message))

    return application


# ===========================================================================
# Task 7.2: notifications, ladder alerts, acknowledgement, and commands
# ===========================================================================
#
# This half of the module turns a watcher *intent* (a short ``kind`` label such
# as ``"ladder_alert"`` or ``"checkin"``) into the actual words Telegram sends,
# and adds the family commands. It keeps the same two-layer shape as the
# onboarding half above:
#
# - **Pure core (unit-tested).** Template builders map ``(kind, language)`` to
#   warm, in-language text using the mandated ``safety.md`` wording; the
#   outbound helpers (:func:`notify_family`, :func:`alert_contact`,
#   :func:`send_voice_to_family`) resolve recipients and hand each send to an
#   injectable ``sender`` callable, swallowing and logging any failure by
#   internal id; and the command handlers (:func:`handle_pause`,
#   :func:`handle_resume`, :func:`handle_status`, :func:`handle_rebuild`) and
#   the acknowledgement handler (:func:`handle_acknowledgement`) return a plain
#   :class:`BotReply` / result and touch the database through ``hub/db.py``.
# - **Thin PTB wiring.** :func:`install_watcher_send_hook` builds a real
#   Telegram ``sender`` from a PTB ``bot`` and installs it as the single
#   :func:`hub.watcher.set_send_hook`, so every carried-out ``Action`` (and the
#   check-in / offline / back-online notices routed through
#   ``watcher.notify_family``) actually messages the right chats. The command
#   and callback handlers are registered on the same ``Application``.
#
# The **template builders are the only source of outbound text**. Ladder alerts
# say "please check on her"; no outbound message ever contains "emergency" or
# "she is in danger" (safety.md "Wording"; Requirement 8.3). This single choke
# point is what makes the non-alarming-wording property (task 7.3) testable.

from typing import Any as _Any  # noqa: E402  (kept local to this half)


# ---------------------------------------------------------------------------
# Outbound message kinds
# ---------------------------------------------------------------------------
#
# These match the ``kind`` labels the watcher and radio API already emit
# (see hub/watcher.py ``_send`` / ``notify_family`` and hub/radio_api.py), so
# installing the real sender as the watcher send hook needs no changes there.

KIND_CHECKIN = "checkin"            # first check-in of the SGT day (to family)
KIND_RADIO_OFFLINE = "radio_offline"  # radio has gone quiet (to family only)
KIND_BACK_ONLINE = "back_online"    # radio reconnected (to family)
KIND_LADDER_ALERT = "ladder_alert"  # "please check on her" + ack button
KIND_ALL_CLEAR = "all_clear"        # resolved; tell everyone who was alerted

# Callback-data payload for the "I'm checking on her" acknowledgement button.
# Like the consent payloads it is short and non-personal.
ACK_CALLBACK = "ack:checking"


# ---------------------------------------------------------------------------
# Template builders: the ONLY source of outbound text (safety.md wording)
# ---------------------------------------------------------------------------
#
# Every user-facing line exists in Cantonese, Mandarin and English (elder-ux).
# A ``{time}`` placeholder in the check-in line is filled with an SGT clock
# string ("8:12am") built by hub/timeutil.format_sgt_clock. The wording is warm
# and never blaming; the ladder alert uses the mandated "please check on her".

# Standing, non-parameterised notices keyed [kind][language].
_NOTICE_TEXT: Dict[str, Dict[str, str]] = {
    KIND_RADIO_OFFLINE: {
        "english": (
            "Ah Ma's radio has not come online today. It may just be unplugged "
            "or off the internet. When you can, please take a look."
        ),
        "cantonese": (
            "阿嫲個收音機今日仲未上線。可能係拔咗插蘇或者無網絡啫。得閒嘅時候，麻煩你睇下。"
        ),
        "mandarin": (
            "阿嬷的收音机今天还没有上线。可能只是拔了插头或者没有网络。方便的时候，麻烦您看一下。"
        ),
    },
    KIND_BACK_ONLINE: {
        "english": "Ah Ma's radio is back online.",
        "cantonese": "阿嫲個收音機已經重新上線。",
        "mandarin": "阿嬷的收音机已经重新上线。",
    },
    KIND_LADDER_ALERT: {
        # safety.md: say "please check on her", never "emergency"/"she is in danger".
        "english": (
            "Ah Ma has not turned on her radio today. Please check on her when "
            "you can, and tap the button below to let the others know."
        ),
        "cantonese": (
            "阿嫲今日仲未開收音機。得閒麻煩你睇下佢，撳一下下面嘅掣話畀其他人知。"
        ),
        "mandarin": (
            "阿嬷今天还没有打开收音机。方便的话麻烦您看看她，点一下下面的按钮让其他人知道。"
        ),
    },
    KIND_ALL_CLEAR: {
        "english": "All is well — Ah Ma has checked in. Thank you for looking out for her.",
        "cantonese": "一切都好 — 阿嫲已經報咗平安。多謝你咁關心佢。",
        "mandarin": "一切都好 — 阿嬷已经报了平安。谢谢您这么关心她。",
    },
}

# The check-in line carries the SGT clock time, so it is a format template.
_CHECKIN_TEXT: Dict[str, str] = {
    "english": "Ah Ma checked in at {time}.",
    "cantonese": "阿嫲喺 {time} 報咗平安。",
    "mandarin": "阿嬷在 {time} 报了平安。",
}

# The "I'm checking on her" acknowledgement button label.
_ACK_LABEL: Dict[str, str] = {
    "english": "I'm checking on her",
    "cantonese": "我而家去睇佢",
    "mandarin": "我现在去看她",
}

# Command confirmations: pause / resume.
_PAUSED_TEXT: Dict[str, str] = {
    "english": "Check-ins are paused. No alerts will be sent until you resume.",
    "cantonese": "已經暫停報平安提示。喺你恢復之前，唔會發任何提示。",
    "mandarin": "已暂停报平安提示。在您恢复之前，不会发送任何提示。",
}
_RESUMED_TEXT: Dict[str, str] = {
    "english": "Check-ins are back on. We are watching over Ah Ma again.",
    "cantonese": "已經重新開始報平安。我哋又會幫你睇住阿嫲喇。",
    "mandarin": "已经重新开始报平安。我们又会帮您看着阿嬷了。",
}

# /status lines. The status body is assembled from these labelled parts so each
# phrase exists in every language and no free text sneaks in.
_STATUS_PAUSED: Dict[str, str] = {
    "english": "Check-ins are paused.",
    "cantonese": "報平安提示而家暫停咗。",
    "mandarin": "报平安提示目前已暂停。",
}
_STATUS_ACTIVE: Dict[str, str] = {
    "english": "We are watching over Ah Ma.",
    "cantonese": "我哋而家幫你睇住阿嫲。",
    "mandarin": "我们正在帮您看着阿嬷。",
}
_STATUS_CHECKED_IN: Dict[str, str] = {
    "english": "She has checked in today.",
    "cantonese": "佢今日已經報咗平安。",
    "mandarin": "她今天已经报了平安。",
}
_STATUS_NOT_CHECKED_IN: Dict[str, str] = {
    "english": "She has not checked in yet today.",
    "cantonese": "佢今日仲未報平安。",
    "mandarin": "她今天还没有报平安。",
}
_STATUS_LAST_HEARTBEAT: Dict[str, str] = {
    "english": "Her radio was last online at {time}.",
    "cantonese": "佢個收音機上次上線係 {time}。",
    "mandarin": "她的收音机上次上线是在 {time}。",
}
_STATUS_NO_HEARTBEAT: Dict[str, str] = {
    "english": "Her radio has not been online yet.",
    "cantonese": "佢個收音機仲未上過線。",
    "mandarin": "她的收音机还没有上过线。",
}

# /rebuild confirmations.
_REBUILD_OK: Dict[str, str] = {
    "english": "Today's programme has been rebuilt.",
    "cantonese": "今日嘅節目已經重新整理好。",
    "mandarin": "今天的节目已经重新整理好了。",
}
_REBUILD_PENDING: Dict[str, str] = {
    "english": "The programme maker is not ready yet, so nothing was rebuilt.",
    "cantonese": "節目製作仲未準備好，所以暫時未重整到。",
    "mandarin": "节目制作还没有准备好，所以暂时没有重整。",
}


def ack_label(settings: Settings) -> str:
    """Return the in-language "I'm checking on her" button label."""
    return _ACK_LABEL[_lang(settings)]


def build_notice(settings: Settings, kind: str, *, time_str: Optional[str] = None) -> str:
    """Render the outbound text for a notice ``kind`` (the one source of words).

    ``kind`` is one of the ``KIND_*`` labels. The check-in line needs the SGT
    clock time in ``time_str`` (e.g. ``"8:12am"``); every other notice is a
    standing phrase. The returned string uses only ``safety.md`` wording: the
    ladder alert says "please check on her" and no notice ever says "emergency"
    or "she is in danger".

    Raises ``KeyError`` for an unknown ``kind`` so a typo surfaces in tests
    rather than sending an empty message.
    """
    lang = _lang(settings)
    if kind == KIND_CHECKIN:
        return _CHECKIN_TEXT[lang].format(time=time_str or "")
    return _NOTICE_TEXT[kind][lang]


# ---------------------------------------------------------------------------
# The outbound sender (injectable; real Telegram wiring is at the bottom)
# ---------------------------------------------------------------------------
#
# A *sender* performs one delivery: given a resolved recipient, the already
# rendered text, and an optional inline keyboard spec, it puts the message on
# the wire. It is injected so the pure helpers below can be unit-tested with a
# spy, and so the real PTB send (a coroutine on ``bot.send_message``) is the
# only async, I/O-bearing part of this file.
#
# Signature: (chat_id, text, buttons) -> None
#   chat_id : the recipient's Telegram chat id (never logged)
#   text    : the rendered message (already safety-worded)
#   buttons : list of (label, callback_data), e.g. the ack button, or [] for none
Sender = Callable[[str, str, List[tuple[str, str]]], None]


def _deliver(
    sender: Sender,
    contact: "_Any",
    text: str,
    buttons: List[tuple[str, str]],
) -> bool:
    """Send one message, swallowing and logging any failure by internal id.

    A Telegram outage (or a buggy sender) must never propagate into the watcher
    tick or an evaluation (design.md "Telegram failures are contained";
    Requirement 27.2). On failure we log ``send_failed contact=<internal_id>
    channel=telegram`` (no name, phone, chat id, or audio) and return ``False``.
    """
    try:
        sender(contact.telegram_chat_id, text, buttons)
        return True
    except Exception:  # noqa: BLE001 - deliberately broad; sends must never raise out
        _log.warning(
            "send_failed",
            extra={"fields": {"contact": contact.internal_id, "channel": "telegram"}},
        )
        return False


def notify_family(
    conn: sqlite3.Connection,
    settings: Settings,
    sender: Sender,
    kind: str,
    *,
    time_str: Optional[str] = None,
) -> List["_Any"]:
    """Send a family-only notice of ``kind`` to every consented family member.

    Used for the first-check-in-of-the-day line (``KIND_CHECKIN``, with the SGT
    ``time_str``), the radio offline notice (``KIND_RADIO_OFFLINE``), and the
    back-online notice (``KIND_BACK_ONLINE``). Each delivery is contained by
    :func:`_deliver`, so one failing send never stops the rest or the caller.
    Returns the resolved family recipients for logging/assertions.
    """
    from . import contacts

    family = contacts.family(conn)
    text = build_notice(settings, kind, time_str=time_str)
    for contact in family:
        _deliver(sender, contact, text, [])
    return family


def alert_contact(
    conn: sqlite3.Connection,
    settings: Settings,
    sender: Sender,
    recipients: List["_Any"],
    kind: str,
) -> None:
    """Send a ladder alert (or all-clear) to each of ``recipients``.

    ``kind`` is ``KIND_LADDER_ALERT`` (which carries the "I'm checking on her"
    acknowledgement button) or ``KIND_ALL_CLEAR`` (no button). The caller
    (the watcher send hook) has already resolved exactly the right recipients
    for the ladder level, so this helper only renders and delivers. Each send is
    contained by :func:`_deliver`.
    """
    text = build_notice(settings, kind)
    buttons: List[tuple[str, str]] = (
        [(ack_label(settings), ACK_CALLBACK)] if kind == KIND_LADDER_ALERT else []
    )
    for contact in recipients:
        _deliver(sender, contact, text, buttons)


def send_voice_to_family(
    conn: sqlite3.Connection,
    settings: Settings,
    voice_sender: Callable[[str, "_Any"], None],
    ogg_path: "_Any",
    recipients: List["_Any"],
) -> None:
    """Send a converted talk-back voice note to each family recipient.

    ``voice_sender(chat_id, ogg_path)`` performs the real voice delivery (a PTB
    ``bot.send_voice``); it is injected for the same testability reason as the
    text sender. Failures are swallowed and logged by internal id so a Telegram
    outage never loses Ah Ma's already-stored check-in (Requirement 4.5, 27.2).
    """
    for contact in recipients:
        try:
            voice_sender(contact.telegram_chat_id, ogg_path)
        except Exception:  # noqa: BLE001 - voice delivery is best-effort
            _log.warning(
                "send_failed",
                extra={"fields": {"contact": contact.internal_id,
                                  "channel": "telegram"}},
            )


# ---------------------------------------------------------------------------
# The watcher send hook: route every carried-out Action through the templates
# ---------------------------------------------------------------------------
#
# hub/watcher.py emits sends as ``(kind, recipients)`` and lets whoever is
# installed via ``watcher.set_send_hook`` perform them. Here we build that hook
# from a ``sender`` (and the db + settings) so a real Telegram ``Action`` turns
# into real, safety-worded messages, while tests keep installing their own spy.


def make_send_hook(
    conn: sqlite3.Connection, settings: Settings, sender: Sender
):
    """Build the ``(kind, recipients)`` hook the watcher installs.

    Maps each watcher ``kind`` to the matching template + recipients:

    - ``checkin`` / ``radio_offline`` / ``back_online`` — a family notice. The
      check-in line needs the SGT time; we read the newest check-in from the db
      and render it with ``format_sgt_clock`` so the one source of words stays
      in this module.
    - ``ladder_alert`` — "please check on her" plus the acknowledgement button,
      to the recipients the watcher resolved for this level.
    - ``all_clear`` — the resolved notice to everyone who was alerted.

    The hook never raises: each delivery is contained by :func:`_deliver`.
    """
    from . import db
    from .timeutil import format_sgt_clock

    def hook(kind: str, recipients: List["_Any"]) -> None:
        if kind == KIND_CHECKIN:
            checkins = db.read_checkins(conn)
            time_str = format_sgt_clock(checkins[-1]) if checkins else None
            text = build_notice(settings, KIND_CHECKIN, time_str=time_str)
            for contact in recipients:
                _deliver(sender, contact, text, [])
            return
        if kind in (KIND_RADIO_OFFLINE, KIND_BACK_ONLINE):
            text = build_notice(settings, kind)
            for contact in recipients:
                _deliver(sender, contact, text, [])
            return
        if kind in (KIND_LADDER_ALERT, KIND_ALL_CLEAR):
            alert_contact(conn, settings, sender, recipients, kind)
            return
        # Any other kind (e.g. a talk-back voice placeholder) is not a text
        # notice; ignore it here so the hook stays total and never raises.
        _log.info("send_unhandled_kind", extra={"fields": {"action": kind}})

    return hook


# ---------------------------------------------------------------------------
# Pure core: acknowledgement ("I'm checking on her")
# ---------------------------------------------------------------------------


@dataclass
class AckResult:
    """Outcome of an acknowledgement button press (plain data for the wiring).

    - ``reply`` is the in-language confirmation to show the presser, or ``None``.
    - ``acknowledged`` is ``True`` when a contact's press was recorded on an
      active episode (so the wiring knows to run the immediate evaluation).
    """

    reply: Optional[str] = None
    acknowledged: bool = False


_ACK_THANKS: Dict[str, str] = {
    "english": "Thank you for checking on her. We have let the others know.",
    "cantonese": "多謝你去睇佢。我哋已經話咗畀其他人知。",
    "mandarin": "谢谢您去看她。我们已经通知了其他人。",
}
_ACK_NO_EPISODE: Dict[str, str] = {
    "english": "Thank you. Everything is already settled.",
    "cantonese": "多謝你。而家一切都已經安頓好。",
    "mandarin": "谢谢您。现在一切都已经安顿好了。",
}
_ACK_NOT_ON_LIST: Dict[str, str] = {
    "english": "Thank you for your concern.",
    "cantonese": "多謝你嘅關心。",
    "mandarin": "谢谢您的关心。",
}


def handle_acknowledgement(
    conn: sqlite3.Connection,
    settings: Settings,
    chat_id: str,
    *,
    now: datetime,
) -> AckResult:
    """Record an "I'm checking on her" press (Requirements 13.1, 13.2).

    The presser's chat id is mapped to a contact; an unknown chat is thanked
    but records nothing. When there is an active (unresolved) episode, the
    episode is marked ``acknowledged = 1`` with ``acknowledged_by`` set to the
    presser's internal id via ``db.update_episode``, and ``acknowledged`` is
    returned ``True`` so the wiring runs one immediate ``watcher.run`` — which
    the core turns into ``RESOLVE``, stopping the ladder and sending the
    all-clear to everyone alerted (Requirements 13.3, 13.4).

    Only the database write lives here (this stays pure and testable); the
    immediate evaluation and the all-clear send happen in the thin wiring so the
    watcher remains the single writer of ladder *resolution* state.
    """
    from . import db

    lang = _lang(settings)
    contact = db.get_contact_by_chat(conn, str(chat_id))
    if contact is None:
        return AckResult(reply=_ACK_NOT_ON_LIST[lang], acknowledged=False)

    episode = db.active_episode(conn)
    if episode is None:
        return AckResult(reply=_ACK_NO_EPISODE[lang], acknowledged=False)

    db.update_episode(
        conn,
        episode["episode_id"],
        acknowledged=True,
        acknowledged_by=contact["internal_id"],
    )
    _log.info(
        "ladder_acknowledged",
        extra={"fields": {"contact": contact["internal_id"], "status": "acknowledged"}},
    )
    return AckResult(reply=_ACK_THANKS[lang], acknowledged=True)


# ---------------------------------------------------------------------------
# Pure core: family commands (/pause, /resume, /status, /rebuild)
# ---------------------------------------------------------------------------
#
# Each command is a small pure function returning a BotReply with in-language
# text. They are guarded to family only: a non-family sender gets no action and
# no reply (the same family-only principle as the message guard, safety rule 8).


def _is_family(conn: sqlite3.Connection, chat_id: str) -> bool:
    """True when ``chat_id`` maps to a consented ``role='family'`` contact."""
    from . import db

    row = db.get_contact_by_chat(conn, str(chat_id))
    return (
        row is not None
        and row["role"] == ROLE_FAMILY
        and bool(row["consent"])
    )


def handle_pause(
    conn: sqlite3.Connection, settings: Settings, chat_id: str
) -> BotReply:
    """Handle ``/pause``: suspend all alerts until resumed (Requirement 15.1).

    Family-only. Sets ``flags.paused = 1`` and confirms in the senior's
    language. A non-family sender changes nothing and gets no reply.
    """
    from . import db

    if not _is_family(conn, chat_id):
        return BotReply()
    db.set_flag(conn, "paused", True)
    _log.info("paused", extra={"fields": {"status": "paused"}})
    return BotReply(text=_PAUSED_TEXT[_lang(settings)])


def handle_resume(
    conn: sqlite3.Connection, settings: Settings, chat_id: str
) -> BotReply:
    """Handle ``/resume``: resume monitoring (Requirement 15.2).

    Family-only. Clears ``flags.paused`` and confirms. A non-family sender
    changes nothing and gets no reply.
    """
    from . import db

    if not _is_family(conn, chat_id):
        return BotReply()
    db.set_flag(conn, "paused", False)
    _log.info("resumed", extra={"fields": {"status": "active"}})
    return BotReply(text=_RESUMED_TEXT[_lang(settings)])


def handle_status(
    conn: sqlite3.Connection, settings: Settings, chat_id: str
) -> BotReply:
    """Handle ``/status``: report pause, today's check-in, and last heartbeat.

    Family-only (Requirement 16.1). The body is assembled from the labelled,
    in-language status phrases, with the last-heartbeat time shown in SGT via
    ``format_sgt_clock`` (Requirement 16.2, 16.3). A non-family sender gets no
    reply.
    """
    from . import db
    from .timeutil import format_sgt_clock

    if not _is_family(conn, chat_id):
        return BotReply()

    lang = _lang(settings)
    flags = db.get_flags(conn)

    lines: List[str] = []
    lines.append(_STATUS_PAUSED[lang] if flags["paused"] else _STATUS_ACTIVE[lang])
    lines.append(
        _STATUS_CHECKED_IN[lang]
        if flags["today_checked_in"]
        else _STATUS_NOT_CHECKED_IN[lang]
    )

    last_hb = db.last_heartbeat(conn)
    if last_hb is not None:
        lines.append(_STATUS_LAST_HEARTBEAT[lang].format(time=format_sgt_clock(last_hb)))
    else:
        lines.append(_STATUS_NO_HEARTBEAT[lang])

    return BotReply(text="\n".join(lines))


def handle_rebuild(
    conn: sqlite3.Connection, settings: Settings, chat_id: str, *, now: datetime
) -> BotReply:
    """Handle ``/rebuild``: rebuild today's programme via the Producer.

    Family-only. Calls ``hub.producer.build(conn, settings, now=now)`` to
    rebuild today's programme and confirms on success. The import is lazy so
    this module never hard-depends on the Producer. If ``build`` raises (for
    example a synthesis or media failure), the family still gets a calm reply
    saying nothing was rebuilt, and the exception type plus a short, non-
    personal reason are logged so the failure is visible in the hub window.
    """
    if not _is_family(conn, chat_id):
        return BotReply()

    lang = _lang(settings)
    try:
        from . import producer  # imported lazily so this module never hard-depends on it

        programme_id = producer.build(conn, settings, now=now)
    except Exception as exc:  # noqa: BLE001 - build may fail (AWS, ffmpeg, network, ...)
        # Keep the friendly reply, but make the failure visible in the hub window:
        # log the exception type and a short, non-personal reason only.
        _log.warning(
            "rebuild_failed",
            extra={"fields": {
                "status": "failed",
                "error": type(exc).__name__,
                "reason": str(exc)[:120],
            }},
        )
        return BotReply(text=_REBUILD_PENDING[lang])

    _log.info("rebuild_done", extra={"fields": {"status": "ok", "programme": programme_id}})
    return BotReply(text=_REBUILD_OK[lang])

_TEST_SENT: Dict[str, str] = {
    "english": "Sent a test check-in notice to the family chat.",
    "cantonese": "已經向家庭群組發了一個測試報平安提示。",
    "mandarin": "已向家庭群组发送了一个测试报平安提示。",
}


def handle_test(
    conn: sqlite3.Connection, settings: Settings, chat_id: str
) -> BotReply:
    """Handle ``/test``: fire a check-in notice through the real send hook.

    Family-only. This routes through ``watcher.notify_family(conn, "checkin")``
    - the exact same injectable send hook the hub's check-in and offline notices
    use - so it exercises the thread-to-loop delivery path live. The reply to
    the sender is just a confirmation; the notice itself goes to every consented
    family member through the hook.
    """
    if not _is_family(conn, chat_id):
        return BotReply()

    from . import watcher

    watcher.notify_family(conn, KIND_CHECKIN)
    return BotReply(text=_TEST_SENT[_lang(settings)])


# ---------------------------------------------------------------------------
# Thin PTB wiring: real senders + command/callback registration
# ---------------------------------------------------------------------------


def _make_ptb_senders(bot, loop=None):
    """Return ``(text_sender, voice_sender)`` bound to a PTB ``bot`` and its loop.

    The pure helpers above are synchronous and take a ``Sender``; PTB sends are
    coroutines that must run on the application's event loop. These sends are
    fired from places that are *not* on that loop: a FastAPI worker thread (the
    radio API check-in/heartbeat path) and the APScheduler tick. Scheduling a
    coroutine with ``asyncio.get_event_loop().create_task()`` from such a thread
    silently puts it on a loop that never runs, so the message is never sent.

    We therefore capture the running loop once (at startup) and marshal every
    send onto it: ``run_coroutine_threadsafe`` from another thread, or a plain
    ``create_task`` when we are already on the loop. If a send still fails the
    exception type is logged as ``send_failed`` (no personal data).
    """
    import asyncio

    from telegram import InlineKeyboardButton, InlineKeyboardMarkup

    if loop is None:
        # We are being wired from the async lifespan, so the running loop here
        # is the application loop the bot will use.
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # no running loop (e.g. a unit test); fall back
            loop = asyncio.get_event_loop()

    def _keyboard(buttons: List[tuple[str, str]]):
        if not buttons:
            return None
        return InlineKeyboardMarkup(
            [[InlineKeyboardButton(label, callback_data=data)]
             for (label, data) in buttons]
        )

    def _on_done(fut) -> None:
        # Raises here only if the send coroutine itself failed; log the type.
        try:
            fut.result()
        except Exception as exc:  # noqa: BLE001
            _log.warning(
                "send_failed",
                extra={"fields": {"channel": "telegram", "error": type(exc).__name__}},
            )

    def _dispatch(coro) -> None:
        """Run ``coro`` on the captured loop from any thread, never raising."""
        try:
            running = None
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is loop:
                # Already on the application loop (e.g. a command handler).
                loop.create_task(coro).add_done_callback(_on_done)
            else:
                # Called from a worker/scheduler thread: marshal onto the loop.
                fut = asyncio.run_coroutine_threadsafe(coro, loop)
                fut.add_done_callback(_on_done)
        except Exception as exc:  # noqa: BLE001 - scheduling must never raise out
            coro.close()
            _log.warning(
                "send_failed",
                extra={"fields": {"channel": "telegram", "error": type(exc).__name__}},
            )

    def text_sender(chat_id: str, text: str, buttons: List[tuple[str, str]]) -> None:
        _dispatch(bot.send_message(chat_id=chat_id, text=text, reply_markup=_keyboard(buttons)))

    def voice_sender(chat_id: str, ogg_path) -> None:
        _dispatch(bot.send_voice(chat_id=chat_id, voice=open(ogg_path, "rb")))

    return text_sender, voice_sender


def install_watcher_send_hook(
    conn: sqlite3.Connection, settings: Settings, bot, loop=None
) -> None:
    """Install the real Telegram sender as ``hub.watcher``'s send hook.

    Called once from the app lifespan (task 12.3) after the PTB ``Application``
    is built. ``loop`` is the application's running event loop (captured in the
    lifespan); every send is marshalled onto it so notices fired from a FastAPI
    worker thread or the scheduler tick actually reach Telegram. From then on
    every carried-out ``Action`` (and every ``watcher.notify_family`` call from
    the radio API) sends real, safety-worded messages to the right chats, while
    never raising into the tick.
    """
    from . import watcher

    text_sender, _voice_sender = _make_ptb_senders(bot, loop)
    watcher.set_send_hook(make_send_hook(conn, settings, text_sender))


def register_commands_and_callbacks(
    application, conn: sqlite3.Connection, settings: Settings,
    *, clock: Optional[Callable[[], datetime]] = None,
) -> None:
    """Register the family commands and the acknowledgement callback on ``app``.

    Extends the ``Application`` built by :func:`build_application` with the
    ``/pause`` ``/resume`` ``/status`` ``/rebuild`` command handlers and the
    "I'm checking on her" callback. Each thin adapter pulls the chat id out of
    the real ``Update``, calls the matching pure handler, and sends its reply.
    The acknowledgement adapter additionally runs one immediate ``watcher.run``
    when a press was recorded (Requirement 13.3), which the core turns into the
    all-clear through the already-installed send hook.
    """
    from telegram import Update  # noqa: F401 - type only, lazy import
    from telegram.ext import CallbackQueryHandler, CommandHandler

    from . import watcher

    now_fn = clock if clock is not None else (lambda: datetime.now(timezone.utc))

    async def _reply(update, reply: BotReply) -> None:
        if reply.text:
            await update.effective_message.reply_text(reply.text)

    async def _on_pause(update, _ctx) -> None:
        await _reply(update, handle_pause(conn, settings, str(update.effective_chat.id)))

    async def _on_resume(update, _ctx) -> None:
        await _reply(update, handle_resume(conn, settings, str(update.effective_chat.id)))

    async def _on_status(update, _ctx) -> None:
        await _reply(update, handle_status(conn, settings, str(update.effective_chat.id)))

    async def _on_rebuild(update, _ctx) -> None:
        reply = handle_rebuild(
            conn, settings, str(update.effective_chat.id), now=now_fn()
        )
        await _reply(update, reply)

    async def _on_test(update, _ctx) -> None:
        await _reply(update, handle_test(conn, settings, str(update.effective_chat.id)))

    async def _on_ack(update, _ctx) -> None:
        query = update.callback_query
        await query.answer()
        chat_id = str(query.message.chat.id)
        result = handle_acknowledgement(conn, settings, chat_id, now=now_fn())
        if result.reply:
            await query.edit_message_text(result.reply)
        if result.acknowledged:
            # One immediate evaluation; the core returns RESOLVE and the
            # installed send hook delivers the all-clear to the alert-log set.
            watcher.run(conn, settings, now_fn())

    application.add_handler(CommandHandler("pause", _on_pause))
    application.add_handler(CommandHandler("resume", _on_resume))
    application.add_handler(CommandHandler("status", _on_status))
    application.add_handler(CommandHandler("rebuild", _on_rebuild))
    application.add_handler(CommandHandler("test", _on_test))
    application.add_handler(
        CallbackQueryHandler(_on_ack, pattern=r"^ack:checking$")
    )
