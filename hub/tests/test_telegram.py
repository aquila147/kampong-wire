"""Unit tests for the Telegram bot's pure core (task 7.1).

These exercise onboarding/consent and the family-only guard directly, without a
live Telegram connection or the ``python-telegram-bot`` package: the handlers
take plain values (chat id, text, voice bytes, a db connection, the settings)
and return a :class:`BotReply`. The REQUIRED property tests (family-only
enforcement, consent gate, non-alarming wording) are task 7.3.
"""

from __future__ import annotations

from datetime import datetime, time, timezone
from pathlib import Path

import pytest

from hub import db, telegram_bot as tb
from hub.config import Settings


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

NOW = datetime(2026, 1, 18, 0, 0, tzinfo=timezone.utc)


def _settings(media_dir: Path, language: str = "english") -> Settings:
    return Settings(
        radio_token=None,
        station_token=None,
        telegram_bot_token="test-token",
        public_base_url="https://hub.example",
        language=language,
        programme_time=time(8, 0),
        news_rss_url=None,
        invite_family="FAM-CODE",
        invite_neighbour="NBR-CODE",
        invite_care="CARE-CODE",
        aws_region="ap-southeast-1",
        media_dir=media_dir,
        db_path=media_dir / "hub.db",
        scam_alerts_path=media_dir / "alerts.json",
        family_default_time=time(8, 0),
    )


@pytest.fixture
def conn(db_path: Path):
    connection = db.init(db_path)
    yield connection
    connection.close()


@pytest.fixture
def settings(media_dir: Path) -> Settings:
    return _settings(media_dir)


@pytest.fixture
def store() -> tb.PendingConsentStore:
    return tb.PendingConsentStore()


def _seed_contact(conn, internal_id, role, chat_id, consent=True) -> None:
    db.upsert_contact(
        conn,
        internal_id=internal_id,
        role=role,
        telegram_chat_id=str(chat_id),
        consent=consent,
        consent_at=NOW,
    )


# ---------------------------------------------------------------------------
# Onboarding: /start <code>
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "code,expected_role",
    [("FAM-CODE", tb.ROLE_FAMILY), ("NBR-CODE", tb.ROLE_NEIGHBOUR), ("CARE-CODE", tb.ROLE_CARE)],
)
def test_start_valid_code_prompts_consent_without_storing(
    conn, settings, store, code, expected_role
):
    reply = tb.handle_start(conn, settings, "chat-1", code, now=NOW, store=store)

    # Prompt + both buttons, but nothing written to the database yet.
    assert reply.text
    assert [data for _, data in reply.buttons] == [tb.CONSENT_AGREE, tb.CONSENT_DECLINE]
    assert reply.stored is None
    assert db.all_contacts(conn) == []
    # The pending role is remembered transiently, keyed by chat id.
    assert store.get("chat-1").role == expected_role


def test_start_invalid_code_declines_and_stores_nothing(conn, settings, store):
    reply = tb.handle_start(conn, settings, "chat-1", "WRONG", now=NOW, store=store)

    assert reply.buttons == []
    assert reply.stored is None
    assert db.all_contacts(conn) == []
    assert store.get("chat-1") is None


def test_start_missing_code_asks_for_invite_link(conn, settings, store):
    reply = tb.handle_start(conn, settings, "chat-1", "", now=NOW, store=store)

    assert reply.text
    assert reply.buttons == []
    assert store.get("chat-1") is None


# ---------------------------------------------------------------------------
# Consent: "I agree" / "No thanks"
# ---------------------------------------------------------------------------


def test_agree_after_valid_start_writes_consented_contact(conn, settings, store):
    tb.handle_start(conn, settings, "chat-7", "FAM-CODE", now=NOW, store=store)

    reply = tb.handle_consent(conn, settings, "chat-7", tb.CONSENT_AGREE, now=NOW, store=store)

    assert reply.stored == "contact"
    rows = db.all_contacts(conn)
    assert len(rows) == 1
    assert rows[0]["role"] == tb.ROLE_FAMILY
    assert rows[0]["telegram_chat_id"] == "chat-7"
    assert bool(rows[0]["consent"]) is True
    assert rows[0]["consent_at"]  # consent timestamp recorded
    # Pending entry is cleared once resolved.
    assert store.get("chat-7") is None


def test_decline_stores_nothing_and_clears_pending(conn, settings, store):
    tb.handle_start(conn, settings, "chat-7", "FAM-CODE", now=NOW, store=store)

    reply = tb.handle_consent(conn, settings, "chat-7", tb.CONSENT_DECLINE, now=NOW, store=store)

    assert reply.stored is None
    assert db.all_contacts(conn) == []
    assert store.get("chat-7") is None


def test_agree_without_pending_entry_stores_nothing(conn, settings, store):
    # A stray "I agree" with no prior valid /start writes no contact.
    reply = tb.handle_consent(conn, settings, "ghost", tb.CONSENT_AGREE, now=NOW, store=store)

    assert reply.stored is None
    assert db.all_contacts(conn) == []


def test_neighbour_and_care_consent_store_correct_role(conn, settings, store):
    tb.handle_start(conn, settings, "nbr-chat", "NBR-CODE", now=NOW, store=store)
    tb.handle_consent(conn, settings, "nbr-chat", tb.CONSENT_AGREE, now=NOW, store=store)
    tb.handle_start(conn, settings, "care-chat", "CARE-CODE", now=NOW, store=store)
    tb.handle_consent(conn, settings, "care-chat", tb.CONSENT_AGREE, now=NOW, store=store)

    roles = {r["telegram_chat_id"]: r["role"] for r in db.all_contacts(conn)}
    assert roles == {"nbr-chat": tb.ROLE_NEIGHBOUR, "care-chat": tb.ROLE_CARE}


# ---------------------------------------------------------------------------
# Family-only guard (safety rule 8)
# ---------------------------------------------------------------------------


def test_family_text_is_stored(conn, settings):
    _seed_contact(conn, "fam-a", "family", "chat-fam")

    reply = tb.handle_message(conn, settings, "chat-fam", now=NOW, text="Good morning Ah Ma")

    assert reply.stored == "family_text"
    pending = db.pending_family_messages(conn)
    assert len(pending) == 1
    assert pending[0]["kind"] == "text"
    assert pending[0]["text"] == "Good morning Ah Ma"
    assert pending[0]["sender_id"] == "fam-a"


def test_family_voice_is_downloaded_and_stored_as_path_only(conn, settings):
    _seed_contact(conn, "fam-a", "family", "chat-fam")
    saved: dict = {}

    def saver(voice_bytes: bytes, dest_path: str) -> str:
        saved["bytes"] = voice_bytes
        saved["dest"] = dest_path
        return dest_path  # pretend it wrote the file

    reply = tb.handle_message(
        conn, settings, "chat-fam", now=NOW, voice_bytes=b"OGGDATA", voice_saver=saver
    )

    assert reply.stored == "family_voice"
    assert saved["bytes"] == b"OGGDATA"
    pending = db.pending_family_messages(conn)
    assert len(pending) == 1
    assert pending[0]["kind"] == "voice"
    # The DB holds the path only, never the audio bytes (Requirement 7.3, 24.5).
    assert pending[0]["media_path"] == saved["dest"]
    assert pending[0]["text"] is None


def test_stranger_message_is_dropped(conn, settings):
    # No contact row at all for this chat id.
    reply = tb.handle_message(conn, settings, "stranger", now=NOW, text="let me in")

    assert reply.stored is None
    assert reply.text is None
    assert db.pending_family_messages(conn) == []


@pytest.mark.parametrize("role", ["neighbour", "care"])
def test_non_family_contact_message_is_dropped(conn, settings, role):
    _seed_contact(conn, f"{role}-x", role, f"chat-{role}")

    reply = tb.handle_message(conn, settings, f"chat-{role}", now=NOW, text="hello")

    assert reply.stored is None
    assert db.pending_family_messages(conn) == []


def test_unconsented_family_message_is_dropped(conn, settings):
    _seed_contact(conn, "fam-no", "family", "chat-noconsent", consent=False)

    reply = tb.handle_message(conn, settings, "chat-noconsent", now=NOW, text="hi")

    assert reply.stored is None
    assert db.pending_family_messages(conn) == []


def test_captioned_voice_note_stores_the_voice(conn, settings):
    _seed_contact(conn, "fam-a", "family", "chat-fam")

    reply = tb.handle_message(
        conn,
        settings,
        "chat-fam",
        now=NOW,
        text="caption",
        voice_bytes=b"VOICE",
        voice_saver=lambda b, d: d,
    )

    assert reply.stored == "family_voice"
    (msg,) = db.pending_family_messages(conn)
    assert msg["kind"] == "voice"


# ---------------------------------------------------------------------------
# In-language wording exists for all three languages (elder-ux)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("language", ["english", "cantonese", "mandarin"])
@pytest.mark.parametrize("role", [tb.ROLE_FAMILY, tb.ROLE_NEIGHBOUR, tb.ROLE_CARE])
def test_role_descriptions_exist_in_every_language(media_dir, language, role):
    s = _settings(media_dir, language=language)
    text = tb.role_description(s, role)
    assert text and text.strip()
    assert tb.agree_label(s)
    assert tb.decline_label(s)


def test_unknown_language_falls_back_to_english(media_dir):
    s = _settings(media_dir, language="hokkien")
    assert tb.role_description(s, tb.ROLE_FAMILY) == tb.role_description(
        _settings(media_dir, language="english"), tb.ROLE_FAMILY
    )


# ===========================================================================
# REQUIRED property-based tests (task 7.3)
#
# Feature: hub. These guard safety rule 8 (family-only) and the non-alarming
# wording rule, plus the consent gate. They drive the pure handlers
# (handle_start, handle_consent, handle_message) and the template builders
# (build_notice, ack_label, notify_family, alert_contact) directly, with a
# send spy, so no live Telegram connection is needed.
# ===========================================================================

import contextlib
import tempfile

from hypothesis import HealthCheck, given, settings as hyp_settings
from hypothesis import strategies as st

from hub import contacts as contacts_mod

# These PBTs build their own isolated temp dirs per example (see _pbt_env) rather
# than relying on the function-scoped tmp_path/media_dir fixtures, which
# Hypothesis does not reset between generated inputs.
_SUPPRESS_FIXTURE = [HealthCheck.function_scoped_fixture]


# Languages the bot speaks, and the notice kinds build_notice renders.
LANGUAGES = ["english", "cantonese", "mandarin"]
NOTICE_KINDS = [
    tb.KIND_CHECKIN,
    tb.KIND_RADIO_OFFLINE,
    tb.KIND_BACK_ONLINE,
    tb.KIND_LADDER_ALERT,
    tb.KIND_ALL_CLEAR,
]

# Wording that may never appear in any outbound family/ladder message
# (safety.md "Wording"; Requirement 8.3). Checked case-insensitively.
FORBIDDEN_WORDS = ["emergency", "she is in danger"]


class _SendSpy:
    """Records every (chat_id, text, buttons) a sender was asked to deliver."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, list]] = []

    def sender(self, chat_id: str, text: str, buttons: list) -> None:
        self.sent.append((chat_id, text, list(buttons)))

    def texts(self) -> list[str]:
        return [text for _, text, _ in self.sent]


@contextlib.contextmanager
def _pbt_env(language: str = "english"):
    """Yield ``(conn, settings)`` backed by a fresh temp dir, closed on exit.

    Each Hypothesis example gets its own isolated SQLite file and MEDIA_DIR, so
    nothing leaks between generated inputs (the reason we do not reuse the
    function-scoped fixtures inside ``@given``).
    """
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        media = root / "media"
        (media / "programmes").mkdir(parents=True)
        (media / "talkback").mkdir(parents=True)
        conn = db.init(root / "hub.db")
        try:
            yield conn, _settings(media, language=language)
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Property 13: Family-only enforcement (Validates: Requirements 7.1, 7.2)
#
# For any roster and any inbound sender, a message is stored only when the
# sender is a consented family contact; messages from strangers, the neighbour,
# the care contact, or an un-consented family row are dropped and never stored.
# ---------------------------------------------------------------------------

# A roster entry: a role and whether the person consented. We build contacts
# from these, each on its own chat id, then send from a chosen chat id (or an
# unknown "stranger" chat id) and assert the family-only outcome.
_ROSTER_ENTRY = st.tuples(
    st.sampled_from(["family", "neighbour", "care"]),
    st.booleans(),  # consent
)


@hyp_settings(max_examples=120, deadline=None, suppress_health_check=_SUPPRESS_FIXTURE)
@given(
    roster=st.lists(_ROSTER_ENTRY, min_size=0, max_size=6),
    sender_index=st.integers(min_value=-1, max_value=6),
    body=st.text(min_size=0, max_size=40),
    as_voice=st.booleans(),
)
def test_property_13_family_only_enforcement(roster, sender_index, body, as_voice):
    """Feature: hub, Property 13. Family-only enforcement (safety rule 8).

    Validates: Requirements 7.1, 7.2.
    """
    with _pbt_env() as (conn, s):
        # Seed the roster, one consented/un-consented contact per chat id.
        chat_ids: list[str] = []
        entries: list[tuple[str, bool]] = []
        for i, (role, consent) in enumerate(roster):
            chat_id = f"chat-{i}"
            _seed_contact(conn, f"id-{i}", role, chat_id, consent=consent)
            chat_ids.append(chat_id)
            entries.append((role, consent))

        # Pick who sends: index -1 is an unknown stranger not on the roster;
        # an index past the roster also behaves as a stranger.
        if 0 <= sender_index < len(chat_ids):
            sender_chat = chat_ids[sender_index]
            role, consent = entries[sender_index]
            is_consented_family = (role == "family" and consent)
        else:
            sender_chat = "stranger-chat"
            is_consented_family = False

        kwargs = {"voice_bytes": b"OGGDATA", "voice_saver": lambda b, d: d} if as_voice \
            else {"text": body}
        reply = tb.handle_message(conn, s, sender_chat, now=NOW, **kwargs)

        stored = db.pending_family_messages(conn)

        if is_consented_family and (as_voice or body.strip()):
            # A consented family member with usable content: exactly one stored,
            # attributed to that sender, nothing from anyone else.
            assert reply.stored in ("family_text", "family_voice")
            assert len(stored) == 1
            sender_row = db.get_contact_by_chat(conn, sender_chat)
            assert stored[0]["sender_id"] == sender_row["internal_id"]
        else:
            # Everyone else (stranger, neighbour, care, un-consented family, or
            # a family member with empty content) stores nothing and stays
            # silent -- never played, never stored (Requirement 7.2).
            assert reply.stored is None
            assert reply.text is None
            assert stored == []


@hyp_settings(max_examples=80, deadline=None, suppress_health_check=_SUPPRESS_FIXTURE)
@given(
    role=st.sampled_from(["neighbour", "care"]),
    consent=st.booleans(),
    body=st.text(min_size=1, max_size=40),
)
def test_property_13_nonfamily_never_stored_even_consented(role, consent, body):
    """Feature: hub, Property 13. A consented non-family sender is still dropped.

    Validates: Requirements 7.2.
    """
    with _pbt_env() as (conn, s):
        _seed_contact(conn, "nf", role, "chat-nf", consent=consent)
        reply = tb.handle_message(conn, s, "chat-nf", now=NOW, text=body)
        assert reply.stored is None
        assert db.pending_family_messages(conn) == []


# ---------------------------------------------------------------------------
# Property 23: Non-alarming wording (Validates: Requirement 8.3)
#
# Every outbound family/ladder message produced by the template builders
# contains none of the forbidden words, in every language and every notice
# kind. Ladder alerts additionally contain "please check on her".
# ---------------------------------------------------------------------------


@hyp_settings(max_examples=60, deadline=None, suppress_health_check=_SUPPRESS_FIXTURE)
@given(
    language=st.sampled_from(LANGUAGES),
    kind=st.sampled_from(NOTICE_KINDS),
    time_str=st.sampled_from(["8:12am", "7:05am", "11:59pm", "12:00pm"]),
)
def test_property_23_non_alarming_wording(language, kind, time_str):
    """Feature: hub, Property 23. Non-alarming wording across all notices.

    Validates: Requirement 8.3.
    """
    with _pbt_env(language=language) as (_conn, s):
        text = tb.build_notice(s, kind, time_str=time_str)

    assert text and text.strip()
    lowered = text.lower()
    for forbidden in FORBIDDEN_WORDS:
        assert forbidden not in lowered, (
            f"forbidden wording {forbidden!r} in {kind}/{language}: {text!r}"
        )

    # The English ladder alert carries the mandated "please check on her".
    if kind == tb.KIND_LADDER_ALERT and language == "english":
        assert "please check on her" in lowered


@hyp_settings(max_examples=60, deadline=None, suppress_health_check=_SUPPRESS_FIXTURE)
@given(
    language=st.sampled_from(LANGUAGES),
    kind=st.sampled_from([tb.KIND_LADDER_ALERT, tb.KIND_ALL_CLEAR]),
    n_recipients=st.integers(min_value=0, max_value=4),
)
def test_property_23_alert_contact_sends_only_safe_wording(language, kind, n_recipients):
    """Feature: hub, Property 23. Delivered alert/all-clear text is non-alarming.

    Validates: Requirement 8.3.
    """
    with _pbt_env(language=language) as (conn, s):
        recipients = []
        for i in range(n_recipients):
            chat_id = f"chat-care-{i}"
            _seed_contact(conn, f"care-{i}", "care", chat_id)
            recipients.append(contacts_mod.get_contact(conn, f"care-{i}"))

        spy = _SendSpy()
        tb.alert_contact(conn, s, spy.sender, recipients, kind)

        assert len(spy.sent) == n_recipients
        for _, text, buttons in spy.sent:
            lowered = text.lower()
            for forbidden in FORBIDDEN_WORDS:
                assert forbidden not in lowered
            if kind == tb.KIND_LADDER_ALERT:
                # Ladder alerts carry the acknowledgement button; all-clear does not.
                assert buttons and buttons[0][1] == tb.ACK_CALLBACK
            else:
                assert buttons == []


# ---------------------------------------------------------------------------
# Property 25: Consent gate (Validates: Requirements 6.1-6.5)
#
# A contacts row is written only after "I agree". "/start" with a valid code
# stores nothing yet; "No thanks" and invalid codes store nothing.
# ---------------------------------------------------------------------------

# A /start code: a valid one maps to a role; anything else is invalid.
_VALID_CODES = {"FAM-CODE": tb.ROLE_FAMILY, "NBR-CODE": tb.ROLE_NEIGHBOUR, "CARE-CODE": tb.ROLE_CARE}


@hyp_settings(max_examples=150, deadline=None, suppress_health_check=_SUPPRESS_FIXTURE)
@given(
    code=st.one_of(
        st.sampled_from(list(_VALID_CODES.keys())),
        st.text(max_size=12),  # arbitrary (usually invalid) codes, incl. ""
    ),
    decision=st.sampled_from([tb.CONSENT_AGREE, tb.CONSENT_DECLINE, None]),
)
def test_property_25_consent_gate(code, decision):
    """Feature: hub, Property 25. A contact exists only after "I agree".

    Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5.

    ``decision`` of ``None`` models "/start then no button press yet".
    """
    with _pbt_env() as (conn, s):
        store = tb.PendingConsentStore()
        chat_id = "chat-under-test"

        start_reply = tb.handle_start(conn, s, chat_id, code, now=NOW, store=store)
        valid = code in _VALID_CODES

        # /start never writes a contact, whatever the code (Requirement 6.5).
        assert db.all_contacts(conn) == []
        assert start_reply.stored is None

        if valid:
            # Valid code: prompt + both consent buttons, pending role remembered.
            assert [d for _, d in start_reply.buttons] == [tb.CONSENT_AGREE, tb.CONSENT_DECLINE]
            assert store.get(chat_id).role == _VALID_CODES[code]
        else:
            # Invalid/missing code: declined, no buttons, nothing remembered (6.4).
            assert start_reply.buttons == []
            assert store.get(chat_id) is None

        if decision is None:
            # No button press: still nothing stored.
            assert db.all_contacts(conn) == []
            return

        consent_reply = tb.handle_consent(conn, s, chat_id, decision, now=NOW, store=store)
        rows = db.all_contacts(conn)

        if valid and decision == tb.CONSENT_AGREE:
            # The only path that writes a contact (Requirements 6.2, 6.5).
            assert consent_reply.stored == "contact"
            assert len(rows) == 1
            assert rows[0]["role"] == _VALID_CODES[code]
            assert rows[0]["telegram_chat_id"] == chat_id
            assert bool(rows[0]["consent"]) is True
            assert rows[0]["consent_at"]
            assert store.get(chat_id) is None  # pending cleared once resolved
        else:
            # Decline (6.3), or agree with no valid pending entry: store nothing.
            assert consent_reply.stored is None
            assert rows == []
            assert store.get(chat_id) is None


# ---- /rebuild: calls producer.build with the real signature ----


def test_rebuild_calls_producer_build_and_confirms(conn, settings, monkeypatch):
    """/rebuild calls producer.build(conn, settings, now=...) and confirms on an id."""
    _seed_contact(conn, "fam-1", tb.ROLE_FAMILY, "chat-1")

    calls = {}

    def _fake_build(got_conn, got_settings, segments=None, now=None):
        calls["args"] = (got_conn, got_settings, segments, now)
        return "2026-01-18"

    import hub.producer as producer
    monkeypatch.setattr(producer, "build", _fake_build)

    reply = tb.handle_rebuild(conn, settings, "chat-1", now=NOW)

    # Build was called with the real signature: conn, settings, now=NOW.
    assert "args" in calls, "producer.build was not called"
    got_conn, got_settings, _segments, got_now = calls["args"]
    assert got_conn is conn
    assert got_settings is settings
    assert got_now == NOW

    # Success reply (not the "not ready" pending line).
    assert reply.text == tb._REBUILD_OK["english"]
    assert reply.text != tb._REBUILD_PENDING["english"]


def test_rebuild_failure_keeps_friendly_reply(conn, settings, monkeypatch):
    """When build raises, the family still gets the calm pending reply."""
    _seed_contact(conn, "fam-1", tb.ROLE_FAMILY, "chat-1")

    def _boom(got_conn, got_settings, segments=None, now=None):
        raise RuntimeError("synthesis failed")

    import hub.producer as producer
    monkeypatch.setattr(producer, "build", _boom)

    reply = tb.handle_rebuild(conn, settings, "chat-1", now=NOW)

    assert reply.text == tb._REBUILD_PENDING["english"]


# ---- send hook: thread-to-loop delivery ----


def test_ptb_sender_from_worker_thread_runs_on_the_loop():
    """A send fired from a non-loop thread is marshalled onto the app loop.

    Reproduces the bug: the watcher/radio send hooks run on a FastAPI worker
    thread or the scheduler tick, not on the bot's event loop. The fix captures
    the loop at startup and uses run_coroutine_threadsafe, so the fake bot's
    send_message coroutine actually runs.
    """
    import asyncio
    import threading

    recorded = {}
    done = threading.Event()

    class FakeBot:
        async def send_message(self, chat_id, text, reply_markup=None):
            recorded["chat_id"] = chat_id
            recorded["text"] = text
            recorded["loop"] = asyncio.get_running_loop()
            done.set()

    # Start a dedicated event loop in its own thread (the "app loop").
    loop = asyncio.new_event_loop()
    loop_thread = threading.Thread(target=loop.run_forever, daemon=True)
    loop_thread.start()
    try:
        text_sender, _voice = tb._make_ptb_senders(FakeBot(), loop)
        # Called from this (main) thread, which is NOT the loop thread.
        text_sender("chat-9", "hello", [])
        assert done.wait(timeout=2.0), "send coroutine never ran on the loop"
    finally:
        loop.call_soon_threadsafe(loop.stop)
        loop_thread.join(timeout=2.0)
        loop.close()

    assert recorded["chat_id"] == "chat-9"
    assert recorded["text"] == "hello"
    # It ran on the captured app loop, not some other loop.
    assert recorded["loop"] is loop