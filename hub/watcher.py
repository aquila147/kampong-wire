"""Watcher: turn the database into a core decision and carry it out.

This module is the *single* bridge between the reviewed, pure safety logic in
``core/watcher_escalation.py`` and the Hub's durable state. It never modifies
``core/``; it imports it as a library.

Each evaluation does three things (design.md "watcher.run"):

1. ``build_state`` reads the database and builds a :class:`SystemState` with
   UTC-aware datetimes (so ``evaluate`` never sees a naive datetime).
2. ``evaluate(state, now)`` returns the single :class:`Action` to take.
3. ``run`` dispatches that Action to the matching handler and returns it.

``hub/watcher.py`` is the **only writer** of ladder level, ``entered_at``, the
alert log, and the ``offline_notified`` / ``ladder_done_today`` flags that
result from an action. Keeping all mutation here makes the escalation path easy
to audit (design.md; safety rules 4, 5, 6).

Outbound Telegram sends are wired later (task 7.2). For now every send goes
through a small injectable hook (:func:`set_send_hook`) that defaults to a
privacy-safe log line, so the handlers can be driven by a test spy without any
real I/O. The hook receives only a message *kind* and the resolved
:class:`~hub.models.Contact` list, never free text, so logging stays
personal-data free.
"""

from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Callable, List, Optional

from core.watcher_escalation import (
    Action,
    CheckInWindow,  # re-exported for callers/tests  # noqa: F401
    LadderState,
    SystemState,
    evaluate,
    learn_window,  # re-exported for callers/tests  # noqa: F401
)

from . import contacts, db
from .config import Settings
from .logging_setup import get_logger
from .models import Contact
from .timeutil import parse_iso_to_utc, sgt_day

_log = get_logger("watcher")


# ---------------------------------------------------------------------------
# Send hook (injectable; real Telegram wiring lands in task 7.2)
# ---------------------------------------------------------------------------

# A send is described by a *kind* (a short non-personal label such as
# "radio_offline", "ladder_alert", "all_clear") and the resolved recipients.
# The hook returns nothing; it must not raise (handlers also guard against it).
SendHook = Callable[[str, List[Contact]], None]


def _default_send_hook(kind: str, recipients: List[Contact]) -> None:
    """Default send: log the intent by internal ID only, send nothing.

    Replaced in production by the Telegram send helpers (task 7.2) and in tests
    by a spy. Logs only the message kind and each recipient's ``internal_id``;
    no name, phone number, or chat id is ever logged (privacy rule 2).
    """
    for contact in recipients:
        _log.info(
            "send",
            extra={"fields": {"action": kind, "contact": contact.internal_id,
                              "channel": "telegram"}},
        )


_send_hook: SendHook = _default_send_hook


def set_send_hook(hook: SendHook | None) -> None:
    """Install the outbound send hook (or restore the default with ``None``).

    Tests pass a spy here so they can assert exactly who was alerted without
    any real I/O. Task 7.2 installs the real Telegram sender.
    """
    global _send_hook
    _send_hook = hook if hook is not None else _default_send_hook


def notify_family(conn: sqlite3.Connection, kind: str) -> List[Contact]:
    """Send a family-only notice of ``kind`` through the shared send hook.

    Used by the radio API (task 6.2) for the first-check-in-of-the-day line
    ("checkin") and the "back online" notice ("back_online"), so those notices
    travel the *same* injectable, failure-swallowing send path the watcher uses
    for ladder alerts. Resolves every consented family member, sends once, and
    returns the recipients so the caller can log or assert who was told.

    Keeping the send here means tests install one spy (``set_send_hook``) and
    see check-in, offline, and ladder notices through a single channel, and the
    real Telegram wiring (task 7.2) only has to replace that one hook.
    """
    family = contacts.family(conn)
    _send(kind, family)
    return family


def _send(kind: str, recipients: List[Contact]) -> None:
    """Call the send hook, swallowing and logging any failure.

    A Telegram outage (or a buggy hook) must never stop the watcher tick
    (design.md "Telegram failures are contained"; Requirement 27.2). Failures
    are logged by internal ID only.
    """
    try:
        _send_hook(kind, recipients)
    except Exception:  # noqa: BLE001 - deliberately broad; the tick must survive
        for contact in recipients:
            _log.warning(
                "send_failed",
                extra={"fields": {"action": kind, "contact": contact.internal_id,
                                  "channel": "telegram"}},
            )


# ---------------------------------------------------------------------------
# build_state: database rows -> SystemState (design.md "Mapping to core/")
# ---------------------------------------------------------------------------

def _ladder_state(conn: sqlite3.Connection) -> LadderState:
    """Build ``LadderState`` from the active episode row, or the empty ladder.

    When there is no active (unresolved) episode the ladder is
    ``LadderState(0, None, False, False)``.
    """
    row = db.active_episode(conn)
    if row is None:
        return LadderState(level=0, entered_at=None, acknowledged=False, resolved=False)

    entered_at = row["entered_at"]
    entered_dt: Optional[datetime] = (
        parse_iso_to_utc(entered_at) if entered_at else None
    )
    return LadderState(
        level=int(row["level"]),
        entered_at=entered_dt,
        acknowledged=bool(row["acknowledged"]),
        resolved=bool(row["resolved"]),
    )


def build_state(
    conn: sqlite3.Connection, settings: Settings, now: datetime
) -> SystemState:
    """Reconstruct the :class:`SystemState` from the database for ``now``.

    Every datetime is UTC-aware (``db`` parses stored ISO strings back to
    UTC-aware datetimes, and ``family_default_time`` is an SGT time-of-day), so
    ``evaluate`` never receives a naive datetime (design.md "Mapping to core/").
    """
    flags = db.get_flags(conn)
    return SystemState(
        checkins=db.read_checkins(conn),
        ladder=_ladder_state(conn),
        last_heartbeat=db.last_heartbeat(conn),
        paused=flags["paused"],
        family_default_time=settings.family_default_time,
        today_checked_in=flags["today_checked_in"],
        ladder_done_today=flags["ladder_done_today"],
        offline_notified=flags["offline_notified"],
    )


# ---------------------------------------------------------------------------
# Action handlers (the only writers of ladder / alert / flag state)
# ---------------------------------------------------------------------------

def _do_radio_offline(
    conn: sqlite3.Connection, settings: Settings, now: datetime
) -> None:
    """Carry out ``RADIO_OFFLINE``: notify family only, once per episode.

    Sends the "radio offline" notice to the family members and sets
    ``offline_notified`` so the notice is not repeated until a heartbeat clears
    the flag (safety rule 1). No ladder state changes.
    """
    family = contacts.family(conn)
    _send("radio_offline", family)
    db.set_flag(conn, "offline_notified", True)


def _do_start_ladder(
    conn: sqlite3.Connection, settings: Settings, now: datetime
) -> None:
    """Carry out ``START_LADDER``: open an episode at level 1 and alert family.

    Creates a new episode for today's SGT day, sets level 1 with
    ``entered_at = now`` (UTC-aware), alerts every family member, and records
    each alerted family ``internal_id`` in the alert log (safety rule 4;
    design.md "START_LADDER").
    """
    episode_id = uuid.uuid4().hex
    day = sgt_day(now).isoformat()
    db.create_episode(conn, episode_id, level=1, entered_at=now, sgt_day=day)

    family = contacts.recipients_for_level(conn, 1)
    for contact in family:
        db.append_alert(conn, episode_id, contact.internal_id, level=1, alerted_at=now)
    _send("ladder_alert", family)


def _do_escalate(
    conn: sqlite3.Connection, settings: Settings, now: datetime
) -> None:
    """Carry out ``ESCALATE``: advance exactly one ladder level.

    Level 1 -> 2 alerts the neighbour; level 2 -> 3 alerts the care contact.
    The level is only ever incremented by one and the core returns at most one
    ``ESCALATE`` per call, so a level is never skipped (safety rule 4;
    design.md "ESCALATE"). ``entered_at`` is reset to ``now`` so the next
    30-minute timer starts from this step.
    """
    row = db.active_episode(conn)
    if row is None:
        # No active episode to advance. Should not happen because the core only
        # returns ESCALATE for an active ladder, but guard rather than crash.
        _log.warning("escalate_no_episode", extra={"fields": {"action": "escalate"}})
        return

    episode_id = row["episode_id"]
    next_level = int(row["level"]) + 1
    if next_level > 3:
        _log.warning(
            "escalate_past_top",
            extra={"fields": {"action": "escalate", "level": next_level}},
        )
        return

    db.update_episode(conn, episode_id, level=next_level, entered_at=now)

    recipients = contacts.recipients_for_level(conn, next_level)
    for contact in recipients:
        db.append_alert(
            conn, episode_id, contact.internal_id, level=next_level, alerted_at=now
        )
    _send("ladder_alert", recipients)


def _do_resolve(
    conn: sqlite3.Connection, settings: Settings, now: datetime
) -> None:
    """Carry out ``RESOLVE``: stop the ladder and tell everyone alerted.

    Marks the active episode resolved, sets ``ladder_done_today`` so the ladder
    does not restart on the same SGT day, and sends the all-clear to exactly the
    contacts recorded in the episode alert log (safety rule 5; design.md
    "RESOLVE").
    """
    row = db.active_episode(conn)
    if row is None:
        # Nothing active to resolve; still mark the day done defensively.
        db.set_flag(conn, "ladder_done_today", True)
        return

    episode_id = row["episode_id"]
    alerted = db.alerted_ids(conn, episode_id)
    recipients = contacts.resolve_ids(conn, alerted)

    db.update_episode(conn, episode_id, resolved=True)
    db.set_flag(conn, "ladder_done_today", True)
    _send("all_clear", recipients)


# Maps each Action to its handler. ``NOTHING`` deliberately has no entry: it is
# a no-op that changes nothing and sends nothing (safety: Property 10).
_HANDLERS: dict[Action, Callable[[sqlite3.Connection, Settings, datetime], None]] = {
    Action.RADIO_OFFLINE: _do_radio_offline,
    Action.START_LADDER: _do_start_ladder,
    Action.ESCALATE: _do_escalate,
    Action.RESOLVE: _do_resolve,
}


# ---------------------------------------------------------------------------
# run: the single evaluation entry point
# ---------------------------------------------------------------------------

def run(
    conn: sqlite3.Connection, settings: Settings, now: Optional[datetime] = None
) -> Action:
    """Evaluate the current state and carry out the single returned Action.

    Called by the 5-minute tick, immediately after a check-in (Requirement
    2.3), and after an acknowledgement (Requirement 13.3). Returns the Action
    that was carried out, which the Station evaluate endpoint and tests use.

    The handler dispatch is wrapped so that a side-effect failure is logged and
    never crashes the tick; the next evaluation still runs (design.md "The tick
    never raises"). ``NOTHING`` is a genuine no-op.
    """
    if now is None:
        now = datetime.now(timezone.utc)

    state = build_state(conn, settings, now)
    action = evaluate(state, now)

    handler = _HANDLERS.get(action)
    if handler is not None:
        try:
            handler(conn, settings, now)
        except Exception:  # noqa: BLE001 - a side-effect failure must not crash the tick
            _log.exception(
                "handler_failed", extra={"fields": {"action": action.name}}
            )

    return action
