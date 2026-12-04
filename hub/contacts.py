"""Roster resolution and ladder-level alert routing for the Hub.

This module turns raw ``contacts`` rows (see ``hub/db.py``) into
:class:`~hub.models.Contact` records and answers one question the watcher
handlers ask on every escalation step: *who should be alerted at this ladder
level?*

The ladder has three levels (safety rule 4, design.md "ESCALATE"):

- **level 1** — every family member
- **level 2** — the neighbour
- **level 3** — the care contact

Only **consented** contacts ever count. A row is written only after the person
presses "I agree" (``consent = 1``), but this module filters on consent anyway
so an un-consented row can never receive an alert.

Privacy (privacy.md rule 2): a :class:`Contact` carries ``telegram_chat_id`` so
the Telegram layer can send to it, but that value is never logged. Callers log
by ``internal_id`` only. Nothing here writes to a log.
"""

from __future__ import annotations

import sqlite3

from .models import Contact

# Ladder level -> the single role alerted at that level (design.md "ESCALATE").
# Level 1 alerts *all* family; levels 2 and 3 alert the neighbour and the care
# contact respectively.
_LEVEL_ROLE: dict[int, str] = {1: "family", 2: "neighbour", 3: "care"}


def _to_contact(row: sqlite3.Row) -> Contact:
    """Build a :class:`Contact` from a ``contacts`` table row."""
    return Contact(
        internal_id=row["internal_id"],
        role=row["role"],
        telegram_chat_id=str(row["telegram_chat_id"]),
        consent=bool(row["consent"]),
    )


def consented_by_role(conn: sqlite3.Connection, role: str) -> list[Contact]:
    """Return every consented contact in ``role``, ordered by internal id.

    Un-consented rows are filtered out so they can never be alerted. The order
    is stable (by ``internal_id``) so the alert log is deterministic.
    """
    from . import db

    return [
        _to_contact(row)
        for row in db.contacts_by_role(conn, role)
        if bool(row["consent"])
    ]


def family(conn: sqlite3.Connection) -> list[Contact]:
    """Return every consented family member (the level-1 recipients)."""
    return consented_by_role(conn, "family")


def recipients_for_level(conn: sqlite3.Connection, level: int) -> list[Contact]:
    """Resolve the contacts to alert for a given ladder ``level``.

    - level 1 -> all consented family members
    - level 2 -> the consented neighbour(s)
    - level 3 -> the consented care contact(s)

    Returns an empty list for level 0 (ladder not started) or any level with no
    consented contact in its role, so a handler alerts no one rather than
    raising. A role may hold more than one consented contact; all are returned.

    Raises ``ValueError`` for a structurally impossible level (outside 0..3).
    """
    if level == 0:
        return []
    if level not in _LEVEL_ROLE:
        raise ValueError(f"ladder level must be 0, 1, 2, or 3; got {level!r}")
    return consented_by_role(conn, _LEVEL_ROLE[level])


def get_contact(conn: sqlite3.Connection, internal_id: str) -> Contact | None:
    """Resolve a single contact by internal id, or ``None`` if unknown."""
    from . import db

    row = db.get_contact(conn, internal_id)
    return _to_contact(row) if row is not None else None


def resolve_ids(conn: sqlite3.Connection, internal_ids: list[str]) -> list[Contact]:
    """Resolve a list of internal ids to contacts, preserving order.

    Unknown ids are skipped. Used by ``RESOLVE`` to turn the episode alert log
    (a list of internal ids) back into the contacts that get the all-clear.
    """
    resolved: list[Contact] = []
    for internal_id in internal_ids:
        contact = get_contact(conn, internal_id)
        if contact is not None:
            resolved.append(contact)
    return resolved
