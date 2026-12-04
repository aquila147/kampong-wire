"""REQUIRED safety property tests for the watcher (missed vs offline, start ladder).

Feature: hub. These tests guard safety rules 1, 2 and 3 (``safety.md``) and the
privacy-safe send path. They drive the real bridge in ``hub/watcher.py`` which
calls the unmodified pure core in ``core/watcher_escalation.py`` via
``watcher.run(conn, settings, now)``.

Each test uses a temp SQLite database (the ``conn`` fixture), a fake UTC clock
(times chosen relative to Her_Window), a real roster seeded through
``hub/contacts.py`` / ``hub/db.py``, and a send spy installed with
``watcher.set_send_hook`` that records ``(kind, [internal_id, ...])`` for every
outbound send. No real Telegram I/O happens.

Window semantics (``core.learn_window``): with fewer than three days of
check-ins the window centres on ``family_default_time`` (here 08:00 SGT) with a
±90-minute half-width, clamped to 05:00–12:00 SGT. So Her_Window is
06:30–09:30 SGT, i.e. 22:30–01:30 UTC. "Before window end" and "past window
end" below are expressed as UTC moments relative to that 01:30 UTC end.

Properties covered:
- Property 1: Missed is not offline (Req 10.4)
- Property 2: Missed check-in starts the ladder at window end, online or offline
  (Req 11.1, 14.2)
- Property 4: START_LADDER alerts exactly family and records them (Req 11.1,
  11.2, 11.3)
- Property 6: RADIO_OFFLINE notifies family only, at most once per episode
  (Req 10.1, 10.2)
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings as hyp_settings
from hypothesis import strategies as st

from core.watcher_escalation import Action
from hub import contacts, db, watcher
from hub.config import Settings

# ---------------------------------------------------------------------------
# Fixed clock anchors (UTC) relative to Her_Window for the default 08:00 SGT
# centre: window is 06:30-09:30 SGT = 22:30 (prev day) - 01:30 UTC.
# ---------------------------------------------------------------------------

_WINDOW_END_UTC = datetime(2026, 1, 18, 1, 30, tzinfo=timezone.utc)  # 09:30 SGT
_BEFORE_END_UTC = datetime(2026, 1, 18, 0, 30, tzinfo=timezone.utc)  # 08:30 SGT (inside)
_PAST_END_UTC = datetime(2026, 1, 18, 2, 0, tzinfo=timezone.utc)     # 10:00 SGT (after)


def _make_settings(db_path: Path, media_dir: Path) -> Settings:
    """A minimal frozen Settings; only ``family_default_time`` matters to core."""
    return Settings(
        radio_token=None,
        station_token=None,
        telegram_bot_token="unused-in-test",
        public_base_url="https://hub.test",
        language="cantonese",
        programme_time=time(8, 0),
        news_rss_url=None,
        invite_family="FAM",
        invite_neighbour="NBR",
        invite_care="CARE",
        aws_region="ap-southeast-1",
        media_dir=media_dir,
        db_path=db_path,
        scam_alerts_path=media_dir / "alerts.json",
        family_default_time=time(8, 0),
    )


class SendSpy:
    """Records every ``watcher`` send as ``(kind, sorted_internal_ids)``.

    Installed via ``watcher.set_send_hook``. The hook receives only a message
    *kind* and the resolved ``Contact`` list (never free text), so the spy sees
    exactly what the privacy-safe send path would hand to Telegram.
    """

    def __init__(self) -> None:
        self.sends: list[tuple[str, list[str]]] = []

    def __call__(self, kind: str, recipients) -> None:  # matches SendHook
        self.sends.append((kind, sorted(c.internal_id for c in recipients)))

    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.sends]

    def of_kind(self, kind: str) -> list[list[str]]:
        return [ids for k, ids in self.sends if k == kind]


@pytest.fixture
def spy():
    """Install a fresh send spy for the duration of a test, then restore."""
    recorder = SendSpy()
    watcher.set_send_hook(recorder)
    yield recorder
    watcher.set_send_hook(None)


@pytest.fixture
def conn(db_path: Path):
    connection = db.init(db_path)
    yield connection
    connection.close()


@pytest.fixture
def hub_settings(db_path: Path, media_dir: Path) -> Settings:
    return _make_settings(db_path, media_dir)


def _seed_contact(conn, internal_id: str, role: str, consent: bool = True) -> None:
    db.upsert_contact(
        conn,
        internal_id=internal_id,
        role=role,
        telegram_chat_id=f"chat-{internal_id}",
        consent=consent,
        consent_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def _seed_family(conn, ids: list[str]) -> None:
    for internal_id in ids:
        _seed_contact(conn, internal_id, "family", True)


def _set_heartbeat(conn, now: datetime, *, minutes_ago: float) -> None:
    db.insert_heartbeat(conn, now - timedelta(minutes=minutes_ago))


# ===========================================================================
# Property 1: Missed is not offline  (Validates: Requirements 10.4)
# ===========================================================================
# For any state where now is at/before window end, no check-in today, and the
# heartbeat is stale or absent, the carried-out action is never START_LADDER;
# it is RADIO_OFFLINE or NOTHING.

# Candidate "now" moments at or before the window end (01:30 UTC).
_BEFORE_OR_AT_END = st.sampled_from([
    datetime(2026, 1, 17, 22, 30, tzinfo=timezone.utc),  # 06:30 SGT (window start)
    datetime(2026, 1, 17, 23, 45, tzinfo=timezone.utc),  # 07:45 SGT
    datetime(2026, 1, 18, 0, 30, tzinfo=timezone.utc),   # 08:30 SGT
    datetime(2026, 1, 18, 1, 0, tzinfo=timezone.utc),    # 09:00 SGT
    _WINDOW_END_UTC,                                      # 09:30 SGT (exactly the end)
])


@hyp_settings(max_examples=60, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    now=_BEFORE_OR_AT_END,
    # heartbeat state: absent, or stale (> 30 min old) -> radio offline either way.
    heartbeat_minutes_ago=st.one_of(st.none(), st.integers(min_value=31, max_value=600)),
    offline_notified=st.booleans(),
    family_count=st.integers(min_value=1, max_value=3),
)
def test_property_1_missed_is_not_offline(
    conn, hub_settings, spy, now, heartbeat_minutes_ago, offline_notified, family_count
):
    """Feature: hub, Property 1 — at/before window end with a stale/absent
    heartbeat and no check-in today, the action is never START_LADDER."""
    # Fresh state each example (function-scoped conn is reused by Hypothesis).
    conn.executescript(
        "DELETE FROM heartbeats; DELETE FROM ladder; DELETE FROM alert_log; "
        "DELETE FROM contacts; DELETE FROM checkins;"
    )
    db.set_flag(conn, "today_checked_in", False)
    db.set_flag(conn, "ladder_done_today", False)
    db.set_flag(conn, "paused", False)
    db.set_flag(conn, "offline_notified", offline_notified)
    spy.sends.clear()

    _seed_family(conn, [f"fam-{i}" for i in range(family_count)])
    if heartbeat_minutes_ago is not None:
        _set_heartbeat(conn, now, minutes_ago=heartbeat_minutes_ago)

    action = watcher.run(conn, hub_settings, now)

    assert action in (Action.RADIO_OFFLINE, Action.NOTHING)
    assert action is not Action.START_LADDER
    # And no ladder episode was opened as a side effect.
    assert db.active_episode(conn) is None
    # No ladder alert was sent (only radio_offline is allowed here).
    assert "ladder_alert" not in spy.kinds()


# ===========================================================================
# Property 2: Missed check-in starts the ladder at window end, online or offline
# (Validates: Requirements 11.1, 14.2)
# ===========================================================================
# now past window end, no check-in today, ladder not started, ladder_done_today
# false -> ladder starts regardless of radio online/offline.

@hyp_settings(max_examples=50, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    radio_online=st.booleans(),
    family_count=st.integers(min_value=1, max_value=4),
)
def test_property_2_missed_checkin_starts_ladder_online_or_offline(
    conn, hub_settings, spy, radio_online, family_count
):
    """Feature: hub, Property 2 — past window end with no check-in starts the
    ladder whether the radio is online or offline.

    The online path starts the ladder directly (core priority 8). The offline
    path first delivers the one-per-episode "radio offline" notice (priority 6),
    and only then starts the ladder on the following tick (priority 7). This
    test exercises both: for the offline case it models that the offline notice
    has already been sent (``offline_notified`` true), which is the real state
    by the time the window ends with the radio still down. Either way, a missed
    check-in past the window end is never forgotten (Req 14.2)."""
    now = _PAST_END_UTC
    conn.executescript(
        "DELETE FROM heartbeats; DELETE FROM ladder; DELETE FROM alert_log; "
        "DELETE FROM contacts; DELETE FROM checkins;"
    )
    db.set_flag(conn, "today_checked_in", False)
    db.set_flag(conn, "ladder_done_today", False)
    db.set_flag(conn, "paused", False)
    spy.sends.clear()

    _seed_family(conn, [f"fam-{i}" for i in range(family_count)])
    if radio_online:
        # Fresh heartbeat -> online; offline notice irrelevant.
        _set_heartbeat(conn, now, minutes_ago=5)
        db.set_flag(conn, "offline_notified", False)
    else:
        # No heartbeat -> offline; the one offline notice already went out, so
        # the ladder is what the next evaluation must start.
        db.set_flag(conn, "offline_notified", True)

    action = watcher.run(conn, hub_settings, now)

    assert action is Action.START_LADDER
    episode = db.active_episode(conn)
    assert episode is not None
    assert int(episode["level"]) == 1


# ===========================================================================
# Property 4: START_LADDER alerts exactly family and records them
# (Validates: Requirements 11.1, 11.2, 11.3)
# ===========================================================================

@hyp_settings(max_examples=50, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    family_ids=st.lists(
        st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=8),
        min_size=1,
        max_size=5,
        unique=True,
    ),
    # Some non-family roster that must NOT be alerted at level 1.
    include_neighbour=st.booleans(),
    include_care=st.booleans(),
    include_unconsented_family=st.booleans(),
)
def test_property_4_start_ladder_alerts_exactly_family_and_records_them(
    conn, hub_settings, spy, family_ids, include_neighbour, include_care,
    include_unconsented_family,
):
    """Feature: hub, Property 4 — START_LADDER alerts exactly the consented
    family set, sets level 1 with UTC-aware entered_at == now, and the alert log
    equals that family set."""
    now = _PAST_END_UTC
    conn.executescript(
        "DELETE FROM heartbeats; DELETE FROM ladder; DELETE FROM alert_log; "
        "DELETE FROM contacts; DELETE FROM checkins;"
    )
    db.set_flag(conn, "today_checked_in", False)
    db.set_flag(conn, "ladder_done_today", False)
    db.set_flag(conn, "paused", False)
    db.set_flag(conn, "offline_notified", False)
    spy.sends.clear()

    # Radio online and past window end -> the core returns START_LADDER directly
    # (core priority 8), so this test exercises carrying out START_LADDER.
    _set_heartbeat(conn, now, minutes_ago=5)

    family_internal_ids = [f"fam-{fid}" for fid in family_ids]
    _seed_family(conn, family_internal_ids)
    if include_neighbour:
        _seed_contact(conn, "nbr-1", "neighbour", True)
    if include_care:
        _seed_contact(conn, "care-1", "care", True)
    if include_unconsented_family:
        _seed_contact(conn, "fam-unconsented", "family", False)

    expected_family = sorted(family_internal_ids)

    action = watcher.run(conn, hub_settings, now)
    assert action is Action.START_LADDER

    # Exactly one ladder_alert send, to exactly the consented family set.
    ladder_sends = spy.of_kind("ladder_alert")
    assert len(ladder_sends) == 1
    assert ladder_sends[0] == expected_family

    # Level 1 with a UTC-aware entered_at equal to now.
    episode = db.active_episode(conn)
    assert episode is not None
    assert int(episode["level"]) == 1
    from hub.timeutil import parse_iso_to_utc

    entered_at = parse_iso_to_utc(episode["entered_at"])
    assert entered_at.tzinfo is not None
    assert entered_at == now

    # Alert log equals exactly the family internal IDs.
    logged = sorted(db.alerted_ids(conn, episode["episode_id"]))
    assert logged == expected_family


# ===========================================================================
# Property 6: RADIO_OFFLINE notifies family only, at most once per episode
# (Validates: Requirements 10.1, 10.2)
# ===========================================================================

@hyp_settings(max_examples=40, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    family_count=st.integers(min_value=1, max_value=4),
    include_neighbour=st.booleans(),
    include_care=st.booleans(),
    extra_ticks=st.integers(min_value=1, max_value=5),
)
def test_property_6_radio_offline_family_only_at_most_once(
    conn, hub_settings, spy, family_count, include_neighbour, include_care, extra_ticks
):
    """Feature: hub, Property 6 — across consecutive offline ticks with no
    heartbeat, the offline notice goes to family only and is sent at most once,
    and offline_notified ends up set."""
    # Evaluate inside the window so the offline path (priority 6) fires without
    # any ladder start (priorities 7/8 need now > window end).
    now = _BEFORE_END_UTC
    conn.executescript(
        "DELETE FROM heartbeats; DELETE FROM ladder; DELETE FROM alert_log; "
        "DELETE FROM contacts; DELETE FROM checkins;"
    )
    db.set_flag(conn, "today_checked_in", False)
    db.set_flag(conn, "ladder_done_today", False)
    db.set_flag(conn, "paused", False)
    db.set_flag(conn, "offline_notified", False)
    spy.sends.clear()

    family_ids = sorted(f"fam-{i}" for i in range(family_count))
    _seed_family(conn, family_ids)
    if include_neighbour:
        _seed_contact(conn, "nbr-1", "neighbour", True)
    if include_care:
        _seed_contact(conn, "care-1", "care", True)
    # No heartbeat at all -> radio offline.

    # First tick: should notify family and set offline_notified.
    first = watcher.run(conn, hub_settings, now)
    assert first is Action.RADIO_OFFLINE
    assert db.get_flag(conn, "offline_notified") is True

    # Any number of further offline ticks (still no heartbeat) send nothing more.
    for i in range(extra_ticks):
        later = now + timedelta(minutes=5 * (i + 1))
        action = watcher.run(conn, hub_settings, later)
        assert action is Action.NOTHING

    # Exactly one offline notice, to exactly the family set, no one else.
    offline_sends = spy.of_kind("radio_offline")
    assert len(offline_sends) == 1
    assert offline_sends[0] == family_ids
    # Only the one radio_offline send happened; no neighbour/care, no ladder.
    assert spy.kinds() == ["radio_offline"]
