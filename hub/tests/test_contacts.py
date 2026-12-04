"""Unit tests for roster resolution and ladder-level alert routing.

These cover ``hub/contacts.py`` (task 4.2): the mapping from ladder level to
recipients (level 1 = all family, level 2 = neighbour, level 3 = care), the
consent filter, and the small id-resolution helpers the watcher handlers use.
The safety *property* tests for the ladder itself live in tasks 4.3/4.4.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from hub import contacts, db


def _seed(conn, internal_id: str, role: str, consent: bool) -> None:
    db.upsert_contact(
        conn,
        internal_id=internal_id,
        role=role,
        telegram_chat_id=f"chat-{internal_id}",
        consent=consent,
        consent_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


@pytest.fixture
def conn(db_path: Path):
    connection = db.init(db_path)
    yield connection
    connection.close()


def test_level_1_is_all_consented_family(conn):
    _seed(conn, "fam-a", "family", True)
    _seed(conn, "fam-b", "family", True)
    _seed(conn, "nbr", "neighbour", True)

    recipients = contacts.recipients_for_level(conn, 1)

    assert [c.internal_id for c in recipients] == ["fam-a", "fam-b"]
    assert all(c.role == "family" for c in recipients)


def test_level_2_is_the_neighbour(conn):
    _seed(conn, "fam-a", "family", True)
    _seed(conn, "nbr", "neighbour", True)
    _seed(conn, "care", "care", True)

    recipients = contacts.recipients_for_level(conn, 2)

    assert [c.internal_id for c in recipients] == ["nbr"]


def test_level_3_is_the_care_contact(conn):
    _seed(conn, "nbr", "neighbour", True)
    _seed(conn, "care", "care", True)

    recipients = contacts.recipients_for_level(conn, 3)

    assert [c.internal_id for c in recipients] == ["care"]


def test_unconsented_contacts_are_never_alerted(conn):
    _seed(conn, "fam-yes", "family", True)
    _seed(conn, "fam-no", "family", False)
    _seed(conn, "nbr-no", "neighbour", False)

    assert [c.internal_id for c in contacts.recipients_for_level(conn, 1)] == ["fam-yes"]
    # The only neighbour has not consented, so level 2 reaches no one.
    assert contacts.recipients_for_level(conn, 2) == []


def test_level_0_resolves_to_no_one(conn):
    _seed(conn, "fam-a", "family", True)
    assert contacts.recipients_for_level(conn, 0) == []


def test_invalid_level_raises(conn):
    with pytest.raises(ValueError):
        contacts.recipients_for_level(conn, 4)


def test_empty_role_resolves_to_empty_list(conn):
    # No care contact on the roster at all.
    assert contacts.recipients_for_level(conn, 3) == []


def test_resolve_ids_preserves_order_and_skips_unknown(conn):
    _seed(conn, "fam-a", "family", True)
    _seed(conn, "care", "care", True)

    resolved = contacts.resolve_ids(conn, ["care", "ghost", "fam-a"])

    assert [c.internal_id for c in resolved] == ["care", "fam-a"]


def test_get_contact_returns_none_for_unknown(conn):
    assert contacts.get_contact(conn, "nobody") is None


def test_contact_carries_chat_id_for_sending(conn):
    _seed(conn, "fam-a", "family", True)
    (contact,) = contacts.family(conn)
    assert contact.telegram_chat_id == "chat-fam-a"
    assert contact.consent is True
