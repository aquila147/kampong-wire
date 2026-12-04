"""REQUIRED safety property tests for the escalation ladder (task 4.4).

Feature: hub. These property-based tests guard safety rules 4, 5, 6 and 7 by
driving ``hub.watcher.run`` against the *unmodified* pure core in
``core/watcher_escalation.py``. Each test is hermetic: a fake UTC clock
(``FakeClock`` from ``conftest.py``), a temporary SQLite database, a seeded
roster (family / neighbour / care), and a send spy installed via
``watcher.set_send_hook`` so exactly who was alerted can be asserted with no
real I/O.

Properties covered (see hub/design.md "Correctness Properties"):

- Property 3  — Ladder advances by exactly one level and never skips.
- Property 5  — Alert log accumulates every alerted contact.
- Property 8  — Resolve stops and sends the all-clear to everyone alerted.
- Property 9  — Resolve prevents same-day restart.
- Property 10 — NOTHING changes nothing.
- Property 11 — Never forgotten within the bounded time (window end + 70 min).
- Property 12 — Paused suppresses every alert.

The core's timing is fixed at 30 minutes per ladder level. ``Her_Window`` is
learned by ``learn_window``; with fewer than three days of check-ins it is
centred on ``family_default_time`` with a +/-90-minute half-width, clamped to
05:00-12:00 SGT. These tests seed no historical check-ins, so the window is
deterministic from ``family_default_time``.

Hypothesis note: each example builds a brand-new in-memory database via
``_fresh_db`` so no ladder, flag, or heartbeat state leaks between examples
(the shared function-scoped ``conn`` fixture would otherwise be reused across
every example in one test).
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import List

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from core.watcher_escalation import Action, learn_window
from hub import config, db, watcher
from hub.models import Contact
from hub.timeutil import SGT, sgt_day

from .conftest import FakeClock

# A per-level timing step equal to the core's 30-minute escalation threshold,
# so each tick that should escalate actually does.
_LEVEL_STEP = timedelta(minutes=30)


# ---------------------------------------------------------------------------
# Test settings, fresh DB, and roster seeding
# ---------------------------------------------------------------------------


def _settings(family_time: time = time(8, 0)) -> config.Settings:
    """A minimal, fully-populated :class:`config.Settings` for the watcher.

    Only ``family_default_time`` affects the window the watcher reasons over in
    these tests; every other field is a harmless placeholder so no environment
    or network is touched.
    """
    return config.Settings(
        radio_token=None,
        station_token=None,
        telegram_bot_token="x",
        public_base_url="https://hub.example",
        language="cantonese",
        programme_time=time(8, 0),
        news_rss_url=None,
        invite_family="f",
        invite_neighbour="n",
        invite_care="c",
        aws_region="ap-southeast-1",
        media_dir=Path("."),
        db_path=Path("hub.db"),
        scam_alerts_path=Path("alerts.json"),
        family_default_time=family_time,
    )


def _fresh_db():
    """A brand-new in-memory, schema-initialised SQLite connection.

    Used once per Hypothesis example so no state leaks between examples.
    """
    return db.init(":memory:")


def _seed(conn, internal_id: str, role: str, consent: bool = True) -> None:
    db.upsert_contact(
        conn,
        internal_id=internal_id,
        role=role,
        telegram_chat_id=f"chat-{internal_id}",
        consent=consent,
        consent_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def _seed_roster(conn, *, families: List[str], neighbour: str, care: str) -> None:
    """Seed a full ladder roster: one or more family, one neighbour, one care."""
    for fam in families:
        _seed(conn, fam, "family")
    _seed(conn, neighbour, "neighbour")
    _seed(conn, care, "care")


class SendSpy:
    """Records every ``(kind, [internal_id, ...])`` the watcher would send."""

    def __init__(self) -> None:
        self.sends: list[tuple[str, list[str]]] = []

    def hook(self, kind: str, recipients: list[Contact]) -> None:
        self.sends.append((kind, [c.internal_id for c in recipients]))

    def reset(self) -> None:
        self.sends.clear()

    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.sends]

    def ids_for(self, kind: str) -> list[str]:
        """Flatten every recipient id across all sends of one kind."""
        out: list[str] = []
        for k, ids in self.sends:
            if k == kind:
                out.extend(ids)
        return out


@pytest.fixture
def spy():
    """Install a send spy on the watcher and restore the default afterwards."""
    recorder = SendSpy()
    watcher.set_send_hook(recorder.hook)
    yield recorder
    watcher.set_send_hook(None)


# ---------------------------------------------------------------------------
# Window helpers
# ---------------------------------------------------------------------------


def _window_end(settings_obj: config.Settings, now: datetime) -> datetime:
    """The UTC end of Her_Window for the SGT day containing ``now``.

    With no seeded check-ins the window is centred on ``family_default_time``.
    """
    return learn_window([], settings_obj.family_default_time, sgt_day(now)).end


def _sgt_midnight_utc(day_sgt) -> datetime:
    """UTC instant of 00:00 SGT on the given SGT calendar day."""
    return datetime(day_sgt.year, day_sgt.month, day_sgt.day, tzinfo=SGT).astimezone(
        timezone.utc
    )


def _snapshot(conn):
    """Capture ladder level, entered_at, and the alert-log id set for asserts."""
    episode = db.active_episode(conn)
    if episode is None:
        return (0, None, frozenset())
    ids = frozenset(db.alerted_ids(conn, episode["episode_id"]))
    return (int(episode["level"]), episode["entered_at"], ids)


# ---------------------------------------------------------------------------
# Property 3: Ladder advances by exactly one level and never skips
# ---------------------------------------------------------------------------


@settings(max_examples=50, deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(start_level=st.sampled_from([1, 2]))
def test_property_3_escalate_advances_exactly_one_level(spy, start_level: int):
    """Feature: hub, Property 3.

    From ladder level 1 or 2, an ESCALATE advances the level by exactly one and
    alerts exactly the next-level contact (2 = neighbour, 3 = care).

    **Validates: Requirements 12.1, 12.2, 12.3**
    """
    conn = _fresh_db()
    _seed_roster(conn, families=["fam-a", "fam-b"], neighbour="nbr", care="care")
    settings_obj = _settings()

    # Start an episode already at ``start_level`` whose timer is past 30 min so
    # the next tick must ESCALATE. No check-in, no acknowledgement, radio online.
    entered = _window_end(settings_obj, FakeClock().now()) + timedelta(minutes=1)
    db.create_episode(
        conn, "ep-1", level=start_level, entered_at=entered,
        sgt_day=sgt_day(entered).isoformat(),
    )

    now = entered + _LEVEL_STEP
    db.insert_heartbeat(conn, now)  # radio online at evaluation time
    spy.reset()

    action = watcher.run(conn, settings_obj, now)

    assert action is Action.ESCALATE
    episode = db.active_episode(conn)
    assert int(episode["level"]) == start_level + 1

    expected_contact = {2: "nbr", 3: "care"}[start_level + 1]
    assert spy.kinds() == ["ladder_alert"]
    assert spy.ids_for("ladder_alert") == [expected_contact]


# ---------------------------------------------------------------------------
# Property 5: Alert log accumulates every alerted contact
# ---------------------------------------------------------------------------


@settings(max_examples=30, deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    families=st.lists(
        st.text(alphabet="abcdefghijklmnop", min_size=1, max_size=4),
        min_size=1, max_size=3, unique=True,
    )
)
def test_property_5_alert_log_accumulates_every_contact(spy, families):
    """Feature: hub, Property 5.

    Across a START_LADDER then ESCALATE then ESCALATE sequence in one episode,
    the alert log contains exactly every contact alerted so far and never loses
    an earlier entry.

    **Validates: Requirements 12.4**
    """
    conn = _fresh_db()
    family_ids = [f"fam-{name}" for name in families]
    _seed_roster(conn, families=family_ids, neighbour="nbr", care="care")
    settings_obj = _settings()

    now = _window_end(settings_obj, FakeClock().now()) + timedelta(minutes=1)
    db.insert_heartbeat(conn, now)  # radio online: window-end start path
    spy.reset()

    # START_LADDER: level 1 alerts every family member.
    action = watcher.run(conn, settings_obj, now)
    assert action is Action.START_LADDER
    episode_id = db.active_episode(conn)["episode_id"]
    expected = set(family_ids)
    assert set(db.alerted_ids(conn, episode_id)) == expected

    # ESCALATE -> level 2 adds the neighbour.
    now = now + _LEVEL_STEP
    db.insert_heartbeat(conn, now)
    assert watcher.run(conn, settings_obj, now) is Action.ESCALATE
    expected |= {"nbr"}
    assert set(db.alerted_ids(conn, episode_id)) == expected

    # ESCALATE -> level 3 adds the care contact; earlier entries are retained.
    now = now + _LEVEL_STEP
    db.insert_heartbeat(conn, now)
    assert watcher.run(conn, settings_obj, now) is Action.ESCALATE
    expected |= {"care"}
    assert set(db.alerted_ids(conn, episode_id)) == expected
    # Every family id still present: no earlier entry was lost.
    assert expected.issuperset(family_ids)


# ---------------------------------------------------------------------------
# Property 8: Resolve stops and sends the all-clear to everyone alerted
# ---------------------------------------------------------------------------


@settings(max_examples=40, deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(reached_level=st.sampled_from([1, 2, 3]))
def test_property_8_resolve_all_clear_to_everyone_alerted(spy, reached_level: int):
    """Feature: hub, Property 8.

    Carrying out RESOLVE sends the all-clear to exactly the set of contacts in
    the episode alert log and marks the episode resolved.

    **Validates: Requirements 13.4**
    """
    conn = _fresh_db()
    _seed_roster(conn, families=["fam-a", "fam-b"], neighbour="nbr", care="care")
    settings_obj = _settings()

    # Build an episode whose alert log holds everyone alerted up to reached_level.
    now = _window_end(settings_obj, FakeClock().now()) + timedelta(minutes=1)
    db.insert_heartbeat(conn, now)
    assert watcher.run(conn, settings_obj, now) is Action.START_LADDER
    episode_id = db.active_episode(conn)["episode_id"]

    for _ in range(reached_level - 1):
        now = now + _LEVEL_STEP
        db.insert_heartbeat(conn, now)
        assert watcher.run(conn, settings_obj, now) is Action.ESCALATE

    alerted = set(db.alerted_ids(conn, episode_id))
    spy.reset()

    # A contact acknowledges -> the next evaluation resolves.
    db.update_episode(conn, episode_id, acknowledged=True, acknowledged_by="nbr")
    action = watcher.run(conn, settings_obj, now)

    assert action is Action.RESOLVE
    assert bool(db.get_episode(conn, episode_id)["resolved"]) is True
    assert spy.kinds() == ["all_clear"]
    # All-clear goes to exactly the alert-log set, no more and no fewer.
    assert set(spy.ids_for("all_clear")) == alerted


# ---------------------------------------------------------------------------
# Property 9: Resolve prevents same-day restart
# ---------------------------------------------------------------------------


@settings(max_examples=30, deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(later_minutes=st.integers(min_value=1, max_value=120))
def test_property_9_resolve_prevents_same_day_restart(spy, later_minutes):
    """Feature: hub, Property 9.

    After an episode resolves on an SGT day, every later evaluation on that same
    SGT day carries out no new START_LADDER.

    **Validates: Requirements 13.5, 13.6**
    """
    conn = _fresh_db()
    _seed_roster(conn, families=["fam-a"], neighbour="nbr", care="care")
    settings_obj = _settings()

    now = _window_end(settings_obj, FakeClock().now()) + timedelta(minutes=1)
    db.insert_heartbeat(conn, now)
    assert watcher.run(conn, settings_obj, now) is Action.START_LADDER

    # Ah Ma checks in -> RESOLVE, which sets ladder_done_today.
    db.set_flag(conn, "today_checked_in", True)
    assert watcher.run(conn, settings_obj, now) is Action.RESOLVE
    assert db.get_flag(conn, "ladder_done_today") is True

    # Simulate the check-in flag clearing (it does not change ladder_done_today),
    # so the only thing preventing a restart is ladder_done_today itself.
    db.set_flag(conn, "today_checked_in", False)
    spy.reset()

    # A later evaluation the same SGT day must not start a new ladder.
    later = now + timedelta(minutes=later_minutes)
    assert sgt_day(later) == sgt_day(now)  # still the same SGT day
    db.insert_heartbeat(conn, later)
    action = watcher.run(conn, settings_obj, later)

    assert action is not Action.START_LADDER
    assert "ladder_alert" not in spy.kinds()


# ---------------------------------------------------------------------------
# Property 10: NOTHING changes nothing
# ---------------------------------------------------------------------------


@settings(max_examples=40, deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(minutes_before_end=st.integers(min_value=5, max_value=120))
def test_property_10_nothing_changes_nothing(spy, minutes_before_end):
    """Feature: hub, Property 10.

    When ``evaluate`` returns NOTHING, the Hub sends no message and makes no
    change to ladder level, ``entered_at``, or the alert log.

    A state that yields NOTHING: before the window ends, with a fresh online
    heartbeat (so neither RADIO_OFFLINE nor START_LADDER fires) and no active
    ladder.

    **Validates: Requirements 9.3**
    """
    conn = _fresh_db()
    _seed_roster(conn, families=["fam-a"], neighbour="nbr", care="care")
    settings_obj = _settings()

    end = _window_end(settings_obj, FakeClock().now())
    now = end - timedelta(minutes=minutes_before_end)
    db.insert_heartbeat(conn, now)  # radio online, so no RADIO_OFFLINE

    before = _snapshot(conn)
    spy.reset()

    action = watcher.run(conn, settings_obj, now)

    assert action is Action.NOTHING
    assert spy.sends == []
    assert _snapshot(conn) == before


# ---------------------------------------------------------------------------
# Property 11: Never forgotten within the bounded time (window end + 70 min)
# ---------------------------------------------------------------------------


@settings(max_examples=20, deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(radio_online=st.booleans())
def test_property_11_never_forgotten_within_bound(spy, radio_online):
    """Feature: hub, Property 11.

    With no check-in and no acknowledgement, stepping the clock forward in
    5-minute ticks causes an alert to reach the care contact no later than the
    end of Her_Window plus 70 minutes, whether the radio is online or offline.

    **Validates: Requirements 14.1, 14.2**
    """
    conn = _fresh_db()
    _seed_roster(conn, families=["fam-a"], neighbour="nbr", care="care")
    settings_obj = _settings()

    end = _window_end(settings_obj, FakeClock().now())
    deadline = end + timedelta(minutes=70)

    # Start just after SGT midnight and tick every 5 minutes up to the deadline.
    day = sgt_day(end)
    clock = FakeClock(_sgt_midnight_utc(day))

    care_alerted_at: datetime | None = None
    now = clock.now()
    while now <= deadline + timedelta(minutes=5):
        if radio_online:
            # A fresh heartbeat each tick keeps the radio online.
            db.insert_heartbeat(conn, now)
        # else: never send a heartbeat, so the radio is offline the whole time.

        spy.reset()
        watcher.run(conn, settings_obj, now)
        if "care" in spy.ids_for("ladder_alert") and care_alerted_at is None:
            care_alerted_at = now
            break
        now = clock.advance(minutes=5)

    assert care_alerted_at is not None, "care contact was never alerted"
    assert care_alerted_at <= deadline, (
        f"care alerted at {care_alerted_at.isoformat()} "
        f"after deadline {deadline.isoformat()}"
    )


# ---------------------------------------------------------------------------
# Property 12: Paused suppresses every alert
# ---------------------------------------------------------------------------


@settings(max_examples=40, deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    minutes_past_end=st.integers(min_value=1, max_value=120),
    radio_online=st.booleans(),
)
def test_property_12_paused_suppresses_every_alert(
    spy, minutes_past_end, radio_online
):
    """Feature: hub, Property 12.

    Any state that would otherwise alert, with ``paused`` set, yields NOTHING
    and sends no message.

    **Validates: Requirements 15.3**
    """
    conn = _fresh_db()
    _seed_roster(conn, families=["fam-a"], neighbour="nbr", care="care")
    settings_obj = _settings()

    now = _window_end(settings_obj, FakeClock().now()) + timedelta(
        minutes=minutes_past_end
    )
    if radio_online:
        db.insert_heartbeat(conn, now)
    # No check-in, window has ended: without pause this would START_LADDER (or
    # RADIO_OFFLINE when offline). With pause it must do nothing.
    db.set_flag(conn, "paused", True)

    before = _snapshot(conn)
    spy.reset()

    action = watcher.run(conn, settings_obj, now)

    assert action is Action.NOTHING
    assert spy.sends == []
    assert _snapshot(conn) == before
