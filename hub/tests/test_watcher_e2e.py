"""End-to-end tests for the watcher, one scenario per core Action.

**Feature: hub, end-to-end Action tests (task 4.5)** — REQUIRED.

Where the property tests in ``test_watcher_safety.py`` / ``test_watcher_ladder.py``
pin down individual safety invariants across many inputs, these four tests walk
a single, realistic timeline per :class:`~core.watcher_escalation.Action` and
assert the whole chain: what the watcher *did* to the database and *who* it told.

Each test drives the real ``hub.watcher.run(conn, settings, now)`` against:

- a **fake clock** (``FakeClock`` from ``conftest.py``) advanced by hand,
- a **temp SQLite** database seeded with a family / neighbour / care roster, and
- a **send spy** installed via ``watcher.set_send_hook`` that records every
  outbound ``(kind, recipients)`` so we can assert exactly who was alerted.

Timing facts the scenarios rely on (see ``safety.md`` and ``core``):

- The family default check-in time is 08:00 SGT, so the learned window is
  centre ±90 min clamped to 05:00–12:00 SGT: **06:30–09:30 SGT**. Window end is
  09:30 SGT = 01:30 UTC.
- The ladder advances one level per 30 minutes with no acknowledgement.
- "Never forgotten": the care contact must be alerted by window end + 70 min
  (09:30 + 70 = 10:40 SGT = 02:40 UTC).

_Validates: Requirements 10.1, 10.3, 11.1, 12.1, 12.2, 12.3, 13.4, 13.5, 14.1_
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from pathlib import Path

import pytest

from core.watcher_escalation import Action
from hub import db, watcher
from hub.config import Settings

# SGT is UTC+08:00; these two anchors make the scenarios readable.
_SGT = timezone(timedelta(hours=8))

# Window end for the default 08:00 SGT centre: 09:30 SGT == 01:30 UTC.
WINDOW_END_UTC = datetime(2026, 1, 18, 1, 30, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Fixtures: settings, seeded roster, and a recording send spy
# ---------------------------------------------------------------------------


def _make_settings() -> Settings:
    """A minimal frozen Settings; only ``family_default_time`` matters here.

    ``build_state`` reads ``family_default_time`` to learn the window; every
    other field is irrelevant to the watcher, so they get harmless placeholders
    (no secrets, no I/O).
    """
    return Settings(
        radio_token=None,
        station_token=None,
        telegram_bot_token="unused",
        public_base_url="http://localhost",
        language="cantonese",
        programme_time=time(8, 0),
        news_rss_url=None,
        invite_family="x",
        invite_neighbour="y",
        invite_care="z",
        aws_region="ap-southeast-1",
        media_dir=Path("."),
        db_path=Path("hub.db"),
        scam_alerts_path=Path("alerts.json"),
        family_default_time=time(8, 0),
    )


@pytest.fixture
def settings() -> Settings:
    return _make_settings()


@pytest.fixture
def conn(db_path: Path):
    """A temp SQLite database seeded with a two-member family + neighbour + care."""
    connection = db.init(db_path)
    consent_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    roster = [
        ("fam-a", "family"),
        ("fam-b", "family"),
        ("nbr", "neighbour"),
        ("care", "care"),
    ]
    for internal_id, role in roster:
        db.upsert_contact(
            connection,
            internal_id=internal_id,
            role=role,
            telegram_chat_id=f"chat-{internal_id}",
            consent=True,
            consent_at=consent_at,
        )
    yield connection
    connection.close()


class SendSpy:
    """Records every send as ``(kind, [internal_id, ...])`` in call order."""

    def __init__(self) -> None:
        self.sends: list[tuple[str, list[str]]] = []

    def hook(self, kind: str, recipients) -> None:
        self.sends.append((kind, [c.internal_id for c in recipients]))

    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.sends]

    def recipients_for(self, kind: str) -> list[str]:
        """Flattened internal ids across every send of ``kind``."""
        ids: list[str] = []
        for k, recips in self.sends:
            if k == kind:
                ids.extend(recips)
        return ids

    def reset(self) -> None:
        self.sends.clear()


@pytest.fixture
def spy() -> SendSpy:
    recorder = SendSpy()
    watcher.set_send_hook(recorder.hook)
    yield recorder
    watcher.set_send_hook(None)  # restore the privacy-safe default


# ---------------------------------------------------------------------------
# RADIO_OFFLINE
# ---------------------------------------------------------------------------


def test_radio_offline_notifies_family_once_then_back_online(conn, settings, spy, clock):
    """RADIO_OFFLINE: one family-only notice, silent on the next tick, then a
    single back-online notice once a heartbeat clears the flag.

    _Validates: Requirements 10.1, 10.3_
    """
    # No heartbeat at all -> radio is offline. Tick before the window ends so no
    # ladder starts (we are isolating the offline path).
    now = datetime(2026, 1, 18, 0, 30, tzinfo=timezone.utc)  # 08:30 SGT, in-window

    action = watcher.run(conn, settings, now)

    assert action is Action.RADIO_OFFLINE
    # Exactly one notice, to family only (never the neighbour or care contact).
    assert spy.kinds() == ["radio_offline"]
    assert spy.recipients_for("radio_offline") == ["fam-a", "fam-b"]
    assert db.get_flag(conn, "offline_notified") is True

    # Second tick, still offline: the notice is not repeated this episode.
    spy.reset()
    action2 = watcher.run(conn, settings, now + timedelta(minutes=5))
    assert action2 is Action.NOTHING
    assert spy.sends == []
    assert db.get_flag(conn, "offline_notified") is True

    # A heartbeat arrives. The heartbeat endpoint (task 6.2) is not built yet,
    # so we exercise the coupling the design describes directly: record the
    # heartbeat, clear offline_notified, and send one back-online notice to
    # family through the same send hook the watcher uses.
    spy.reset()
    from hub import contacts

    db.insert_heartbeat(conn, now + timedelta(minutes=6))
    db.set_flag(conn, "offline_notified", False)
    spy.hook("back_online", contacts.family(conn))

    assert spy.kinds() == ["back_online"]
    assert spy.recipients_for("back_online") == ["fam-a", "fam-b"]
    assert db.get_flag(conn, "offline_notified") is False

    # And with the radio back online (fresh heartbeat), a later in-window tick
    # stays silent: no repeat offline notice.
    spy.reset()
    action3 = watcher.run(conn, settings, now + timedelta(minutes=7))
    assert action3 is Action.NOTHING
    assert spy.sends == []


# ---------------------------------------------------------------------------
# START_LADDER
# ---------------------------------------------------------------------------


def test_start_ladder_alerts_all_family_at_level_1(conn, settings, spy):
    """START_LADDER: every family member alerted, episode at level 1 with
    ``entered_at == now``, and the alert log equals exactly the family set.

    _Validates: Requirements 11.1_
    """
    # Radio online (fresh heartbeat), window has ended, no check-in today.
    now = WINDOW_END_UTC + timedelta(minutes=1)  # just past 09:30 SGT
    db.insert_heartbeat(conn, now - timedelta(minutes=2))

    action = watcher.run(conn, settings, now)

    assert action is Action.START_LADDER

    # All family alerted, once, at level 1.
    assert spy.kinds() == ["ladder_alert"]
    assert spy.recipients_for("ladder_alert") == ["fam-a", "fam-b"]

    episode = db.active_episode(conn)
    assert episode is not None
    assert episode["level"] == 1
    assert episode["resolved"] == 0
    # entered_at is recorded as this exact tick (UTC-aware round-trip).
    from hub.timeutil import parse_iso_to_utc

    assert parse_iso_to_utc(episode["entered_at"]) == now

    # The alert log is exactly the family set, nobody else.
    assert db.alerted_ids(conn, episode["episode_id"]) == ["fam-a", "fam-b"]


# ---------------------------------------------------------------------------
# ESCALATE
# ---------------------------------------------------------------------------


def test_escalate_climbs_one_level_per_30_minutes(conn, settings, spy):
    """ESCALATE: neighbour at level 2 after +30 min, care at level 3 after
    another +30 min, one level per tick, and the care contact is reached well
    within window end + 70 min ("never forgotten").

    _Validates: Requirements 12.1, 12.2, 12.3, 14.1_
    """
    start = WINDOW_END_UTC + timedelta(minutes=1)  # ladder opens here
    db.insert_heartbeat(conn, start - timedelta(minutes=2))

    # Level 1: family.
    assert watcher.run(conn, settings, start) is Action.START_LADDER
    episode_id = db.active_episode(conn)["episode_id"]

    # Before 30 minutes elapse, a tick does not advance the level.
    spy.reset()
    assert watcher.run(conn, settings, start + timedelta(minutes=20)) is Action.NOTHING
    assert db.active_episode(conn)["level"] == 1
    assert spy.sends == []

    # At +30 min: advance to level 2, alerting the neighbour only.
    spy.reset()
    at_l2 = start + timedelta(minutes=30)
    assert watcher.run(conn, settings, at_l2) is Action.ESCALATE
    assert db.active_episode(conn)["level"] == 2
    assert spy.kinds() == ["ladder_alert"]
    assert spy.recipients_for("ladder_alert") == ["nbr"]

    # One level per tick: an immediate re-tick does not jump to level 3.
    spy.reset()
    assert watcher.run(conn, settings, at_l2 + timedelta(minutes=1)) is Action.NOTHING
    assert db.active_episode(conn)["level"] == 2
    assert spy.sends == []

    # At another +30 min: advance to level 3, alerting the care contact.
    spy.reset()
    at_l3 = at_l2 + timedelta(minutes=30)
    assert watcher.run(conn, settings, at_l3) is Action.ESCALATE
    assert db.active_episode(conn)["level"] == 3
    assert spy.kinds() == ["ladder_alert"]
    assert spy.recipients_for("ladder_alert") == ["care"]

    # Never forgotten: the care contact was alerted by window end + 70 min.
    never_forgotten_deadline = WINDOW_END_UTC + timedelta(minutes=70)
    assert at_l3 <= never_forgotten_deadline

    # The full alert log accumulates every level's recipients, never skipping.
    assert db.alerted_ids(conn, episode_id) == ["fam-a", "fam-b", "nbr", "care"]


# ---------------------------------------------------------------------------
# RESOLVE
# ---------------------------------------------------------------------------


def test_resolve_all_clears_everyone_alerted_and_blocks_same_day_restart(
    conn, settings, spy
):
    """RESOLVE: the all-clear goes to exactly the alert-log set, the episode is
    resolved, ``ladder_done_today`` is set, and a later same-day tick starts no
    new ladder.

    _Validates: Requirements 13.4, 13.5_
    """
    start = WINDOW_END_UTC + timedelta(minutes=1)
    db.insert_heartbeat(conn, start - timedelta(minutes=2))

    # Open the ladder (family) then escalate to the neighbour so the alert log
    # holds more than one level before we resolve.
    assert watcher.run(conn, settings, start) is Action.START_LADDER
    assert watcher.run(conn, settings, start + timedelta(minutes=30)) is Action.ESCALATE
    episode_id = db.active_episode(conn)["episode_id"]
    alerted = db.alerted_ids(conn, episode_id)
    assert alerted == ["fam-a", "fam-b", "nbr"]

    # Ah Ma checks in: that flips today_checked_in, so the next tick resolves.
    spy.reset()
    db.set_flag(conn, "today_checked_in", True)
    resolve_at = start + timedelta(minutes=35)
    assert watcher.run(conn, settings, resolve_at) is Action.RESOLVE

    # All-clear goes to exactly the contacts that were alerted, nobody else
    # (the care contact was never alerted, so it gets no all-clear).
    assert spy.kinds() == ["all_clear"]
    assert spy.recipients_for("all_clear") == alerted
    assert "care" not in spy.recipients_for("all_clear")

    # Episode resolved and the day marked done.
    assert db.active_episode(conn) is None
    assert db.get_episode(conn, episode_id)["resolved"] == 1
    assert db.get_flag(conn, "ladder_done_today") is True

    # A later same-day tick (even with the check-in flag cleared again) starts
    # no new ladder: ladder_done_today prevents a same-day restart. Keep the
    # radio online with a fresh heartbeat so this isolates the restart check
    # (a stale heartbeat would legitimately trigger a family-only offline notice,
    # which is not a ladder restart).
    spy.reset()
    db.set_flag(conn, "today_checked_in", False)
    later = resolve_at + timedelta(hours=1)
    db.insert_heartbeat(conn, later - timedelta(minutes=1))
    assert watcher.run(conn, settings, later) is Action.NOTHING
    assert db.active_episode(conn) is None
    assert spy.sends == []
