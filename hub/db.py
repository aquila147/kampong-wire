"""SQLite schema and thin data-access helpers for the Hub.

This is the one place that talks to the database. Everything above it works
with plain Python values (datetimes, ints, strings, dataclasses) and never
sees raw SQL. The design keeps each helper small and obvious so the escalation
and privacy paths are easy to audit.

Storage rules (design.md "Data Models", privacy.md):

- Every timestamp is stored as a UTC ISO-8601 string. SQLite has no native
  datetime, so callers pass UTC-aware ``datetime`` values and read them back
  parsed to UTC-aware datetimes via ``hub.timeutil.parse_iso_to_utc``.
- The database holds only internal IDs and file paths. Never audio bytes,
  never names or phone numbers (those live only in ``contacts.telegram_chat_id``
  for sending and are never logged).

The ladder is modelled as an "active episode" plus history: ``active_episode``
returns the newest unresolved episode (or ``None``), and the watcher is the
only writer of ladder/alert state (see ``hub/watcher.py``).
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .timeutil import parse_iso_to_utc

# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS contacts (
  internal_id      TEXT PRIMARY KEY,
  role             TEXT NOT NULL,            -- 'family' | 'neighbour' | 'care'
  telegram_chat_id TEXT NOT NULL,            -- stored for sending; NEVER logged
  consent          INTEGER NOT NULL,         -- 1 after "I agree"
  consent_at       TEXT NOT NULL             -- UTC ISO-8601
);

CREATE TABLE IF NOT EXISTS checkins (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  ts_utc    TEXT NOT NULL,                   -- UTC ISO-8601
  source    TEXT NOT NULL                    -- 'radio' | 'talkback'
);

CREATE TABLE IF NOT EXISTS heartbeats (
  ts_utc    TEXT NOT NULL                    -- UTC ISO-8601; last row = last_heartbeat
);

CREATE TABLE IF NOT EXISTS ladder (
  episode_id      TEXT PRIMARY KEY,
  level           INTEGER NOT NULL,          -- 0..3
  entered_at      TEXT,                      -- UTC ISO-8601, NULL when level 0
  acknowledged    INTEGER NOT NULL,          -- 0/1
  resolved        INTEGER NOT NULL,          -- 0/1
  acknowledged_by TEXT,                      -- internal_id or NULL
  sgt_day         TEXT NOT NULL              -- SGT calendar day this episode belongs to
);

CREATE TABLE IF NOT EXISTS alert_log (
  episode_id  TEXT NOT NULL,
  internal_id TEXT NOT NULL,
  level       INTEGER NOT NULL,
  alerted_at  TEXT NOT NULL,                 -- UTC ISO-8601
  PRIMARY KEY (episode_id, internal_id)
);

CREATE TABLE IF NOT EXISTS family_messages (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  sender_id   TEXT NOT NULL,                 -- contacts.internal_id (family only)
  kind        TEXT NOT NULL,                 -- 'text' | 'voice'
  text        TEXT,                          -- for kind='text'
  media_path  TEXT,                          -- for kind='voice' (path only)
  created_at  TEXT NOT NULL,                 -- UTC ISO-8601
  played_at   TEXT                           -- UTC ISO-8601, NULL until played
);

CREATE TABLE IF NOT EXISTS talkbacks (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  media_path   TEXT NOT NULL,                -- MEDIA_DIR/talkback/... (path only)
  duration_ms  INTEGER NOT NULL,
  created_at   TEXT NOT NULL,                -- UTC ISO-8601
  delivered_at TEXT                          -- UTC ISO-8601 -> drives 7-day clock
);

CREATE TABLE IF NOT EXISTS programmes (
  id             TEXT PRIMARY KEY,
  path           TEXT NOT NULL,              -- MEDIA_DIR/programmes/<id>.m4a
  scheduled_time TEXT NOT NULL,              -- UTC ISO-8601 of the SGT programme time
  duration       INTEGER NOT NULL,           -- seconds
  language       TEXT NOT NULL,
  created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS flags (
  id                INTEGER PRIMARY KEY CHECK (id = 1),   -- single row
  paused            INTEGER NOT NULL,
  today_checked_in  INTEGER NOT NULL,
  ladder_done_today INTEGER NOT NULL,
  offline_notified  INTEGER NOT NULL
);
"""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _iso(dt: datetime) -> str:
    """Render a UTC-aware datetime as a UTC ISO-8601 string.

    Raises ``ValueError`` on a naive datetime so a mistake surfaces here rather
    than becoming an ambiguous stored time.
    """
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        raise ValueError(f"expected a timezone-aware datetime, got {dt!r}")
    return dt.astimezone(timezone.utc).isoformat()


def _parse_opt(value: Optional[str]) -> Optional[datetime]:
    """Parse an optional stored ISO string back to a UTC-aware datetime."""
    return parse_iso_to_utc(value) if value else None


# ---------------------------------------------------------------------------
# Connect / init
# ---------------------------------------------------------------------------

def connect(db_path: Path | str, *, check_same_thread: bool = True) -> sqlite3.Connection:
    """Open a SQLite connection with row access by name and foreign keys on.

    ``check_same_thread`` defaults to SQLite's own default (True). The app
    wiring (task 12.3) passes ``False`` because FastAPI runs sync endpoints on a
    worker thread while the scheduler/bot run on the event-loop thread, and all
    of them share this one small connection.
    """
    conn = sqlite3.connect(str(db_path), check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init(db_path: Path | str, *, check_same_thread: bool = True) -> sqlite3.Connection:
    """Create the schema if missing, seed the single flags row, and return the
    open connection. Safe to call repeatedly (idempotent)."""
    conn = connect(db_path, check_same_thread=check_same_thread)
    conn.executescript(SCHEMA)
    conn.execute(
        """
        INSERT OR IGNORE INTO flags
            (id, paused, today_checked_in, ladder_done_today, offline_notified)
        VALUES (1, 0, 0, 0, 0)
        """
    )
    conn.commit()
    return conn


# ---------------------------------------------------------------------------
# Check-ins
# ---------------------------------------------------------------------------

def insert_checkin(conn: sqlite3.Connection, ts: datetime, source: str) -> int:
    """Insert a check-in (``source`` is 'radio' or 'talkback') and return its id."""
    cur = conn.execute(
        "INSERT INTO checkins (ts_utc, source) VALUES (?, ?)",
        (_iso(ts), source),
    )
    conn.commit()
    return int(cur.lastrowid)


def read_checkins(conn: sqlite3.Connection) -> list[datetime]:
    """Return all check-in timestamps as UTC-aware datetimes, oldest first."""
    rows = conn.execute("SELECT ts_utc FROM checkins ORDER BY ts_utc ASC").fetchall()
    return [parse_iso_to_utc(r["ts_utc"]) for r in rows]


# ---------------------------------------------------------------------------
# Heartbeats
# ---------------------------------------------------------------------------

def insert_heartbeat(conn: sqlite3.Connection, ts: datetime) -> None:
    """Record a heartbeat timestamp."""
    conn.execute("INSERT INTO heartbeats (ts_utc) VALUES (?)", (_iso(ts),))
    conn.commit()


def last_heartbeat(conn: sqlite3.Connection) -> Optional[datetime]:
    """Return the newest heartbeat as a UTC-aware datetime, or ``None``."""
    row = conn.execute(
        "SELECT ts_utc FROM heartbeats ORDER BY ts_utc DESC LIMIT 1"
    ).fetchone()
    return parse_iso_to_utc(row["ts_utc"]) if row else None


# ---------------------------------------------------------------------------
# Roster (contacts) CRUD by internal_id
# ---------------------------------------------------------------------------

def upsert_contact(
    conn: sqlite3.Connection,
    internal_id: str,
    role: str,
    telegram_chat_id: str,
    consent: bool,
    consent_at: datetime,
) -> None:
    """Insert or replace a contact by internal_id."""
    conn.execute(
        """
        INSERT INTO contacts (internal_id, role, telegram_chat_id, consent, consent_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(internal_id) DO UPDATE SET
            role = excluded.role,
            telegram_chat_id = excluded.telegram_chat_id,
            consent = excluded.consent,
            consent_at = excluded.consent_at
        """,
        (internal_id, role, telegram_chat_id, 1 if consent else 0, _iso(consent_at)),
    )
    conn.commit()


def get_contact(conn: sqlite3.Connection, internal_id: str) -> Optional[sqlite3.Row]:
    """Return a single contact row by internal_id, or ``None``."""
    return conn.execute(
        "SELECT * FROM contacts WHERE internal_id = ?", (internal_id,)
    ).fetchone()


def get_contact_by_chat(
    conn: sqlite3.Connection, telegram_chat_id: str
) -> Optional[sqlite3.Row]:
    """Return a single contact row by Telegram chat id, or ``None``.

    Used by the family-only guard to map an inbound sender to a contact.
    """
    return conn.execute(
        "SELECT * FROM contacts WHERE telegram_chat_id = ?", (str(telegram_chat_id),)
    ).fetchone()


def contacts_by_role(conn: sqlite3.Connection, role: str) -> list[sqlite3.Row]:
    """Return all contacts in a role (e.g. 'family'), ordered by internal_id."""
    return conn.execute(
        "SELECT * FROM contacts WHERE role = ? ORDER BY internal_id ASC", (role,)
    ).fetchall()


def all_contacts(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Return every contact row, ordered by internal_id."""
    return conn.execute(
        "SELECT * FROM contacts ORDER BY internal_id ASC"
    ).fetchall()


def delete_contact(conn: sqlite3.Connection, internal_id: str) -> None:
    """Remove a contact by internal_id."""
    conn.execute("DELETE FROM contacts WHERE internal_id = ?", (internal_id,))
    conn.commit()


# ---------------------------------------------------------------------------
# Ladder (active episode) read/write
# ---------------------------------------------------------------------------

def active_episode(conn: sqlite3.Connection) -> Optional[sqlite3.Row]:
    """Return the newest unresolved ladder episode, or ``None``.

    The watcher builds ``LadderState`` from this row; when absent the state is
    ``LadderState(0, None, False, False)``.
    """
    return conn.execute(
        """
        SELECT * FROM ladder
        WHERE resolved = 0
        ORDER BY entered_at DESC, episode_id DESC
        LIMIT 1
        """
    ).fetchone()


def get_episode(conn: sqlite3.Connection, episode_id: str) -> Optional[sqlite3.Row]:
    """Return a ladder episode by id, or ``None``."""
    return conn.execute(
        "SELECT * FROM ladder WHERE episode_id = ?", (episode_id,)
    ).fetchone()


def create_episode(
    conn: sqlite3.Connection,
    episode_id: str,
    level: int,
    entered_at: Optional[datetime],
    sgt_day: str,
) -> None:
    """Create a new ladder episode (START_LADDER). Starts unresolved and
    unacknowledged."""
    conn.execute(
        """
        INSERT INTO ladder
            (episode_id, level, entered_at, acknowledged, resolved,
             acknowledged_by, sgt_day)
        VALUES (?, ?, ?, 0, 0, NULL, ?)
        """,
        (episode_id, level, _iso(entered_at) if entered_at else None, sgt_day),
    )
    conn.commit()


def update_episode(
    conn: sqlite3.Connection,
    episode_id: str,
    *,
    level: Optional[int] = None,
    entered_at: Optional[datetime] = None,
    acknowledged: Optional[bool] = None,
    resolved: Optional[bool] = None,
    acknowledged_by: Optional[str] = None,
) -> None:
    """Patch the given fields of a ladder episode. Only provided fields change.

    ``entered_at`` and ``acknowledged_by`` are only written when supplied; pass
    them explicitly to set them (they are never cleared implicitly).
    """
    sets: list[str] = []
    params: list[object] = []
    if level is not None:
        sets.append("level = ?")
        params.append(level)
    if entered_at is not None:
        sets.append("entered_at = ?")
        params.append(_iso(entered_at))
    if acknowledged is not None:
        sets.append("acknowledged = ?")
        params.append(1 if acknowledged else 0)
    if resolved is not None:
        sets.append("resolved = ?")
        params.append(1 if resolved else 0)
    if acknowledged_by is not None:
        sets.append("acknowledged_by = ?")
        params.append(acknowledged_by)
    if not sets:
        return
    params.append(episode_id)
    conn.execute(
        f"UPDATE ladder SET {', '.join(sets)} WHERE episode_id = ?", params
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Alert log
# ---------------------------------------------------------------------------

def append_alert(
    conn: sqlite3.Connection,
    episode_id: str,
    internal_id: str,
    level: int,
    alerted_at: datetime,
) -> None:
    """Record that a contact was alerted in this episode.

    The ``(episode_id, internal_id)`` primary key means re-alerting the same
    contact is idempotent and never loses an earlier entry.
    """
    conn.execute(
        """
        INSERT OR IGNORE INTO alert_log
            (episode_id, internal_id, level, alerted_at)
        VALUES (?, ?, ?, ?)
        """,
        (episode_id, internal_id, level, _iso(alerted_at)),
    )
    conn.commit()


def read_alert_log(conn: sqlite3.Connection, episode_id: str) -> list[sqlite3.Row]:
    """Return every alert-log entry for an episode, oldest first."""
    return conn.execute(
        """
        SELECT * FROM alert_log
        WHERE episode_id = ?
        ORDER BY alerted_at ASC, internal_id ASC
        """,
        (episode_id,),
    ).fetchall()


def alerted_ids(conn: sqlite3.Connection, episode_id: str) -> list[str]:
    """Return just the internal IDs alerted in an episode, oldest first."""
    return [r["internal_id"] for r in read_alert_log(conn, episode_id)]


# ---------------------------------------------------------------------------
# Family messages
# ---------------------------------------------------------------------------

def store_family_message(
    conn: sqlite3.Connection,
    sender_id: str,
    kind: str,
    created_at: datetime,
    *,
    text: Optional[str] = None,
    media_path: Optional[str] = None,
) -> int:
    """Store a family message (kind 'text' or 'voice') and return its id.

    For a voice note only the file path is stored, never the audio bytes.
    """
    cur = conn.execute(
        """
        INSERT INTO family_messages (sender_id, kind, text, media_path, created_at, played_at)
        VALUES (?, ?, ?, ?, ?, NULL)
        """,
        (sender_id, kind, text, media_path, _iso(created_at)),
    )
    conn.commit()
    return int(cur.lastrowid)


def pending_family_messages(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Return family messages not yet played, oldest first (programme order)."""
    return conn.execute(
        """
        SELECT * FROM family_messages
        WHERE played_at IS NULL
        ORDER BY created_at ASC, id ASC
        """
    ).fetchall()


def mark_family_message_played(
    conn: sqlite3.Connection, message_id: int, played_at: datetime
) -> None:
    """Record that a family message was played (starts its 7-day clock)."""
    conn.execute(
        "UPDATE family_messages SET played_at = ? WHERE id = ?",
        (_iso(played_at), message_id),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Talk-backs
# ---------------------------------------------------------------------------

def store_talkback(
    conn: sqlite3.Connection,
    media_path: str,
    duration_ms: int,
    created_at: datetime,
) -> int:
    """Store a talk-back note (path only) and return its id. Undelivered until
    ``mark_talkback_delivered`` is called."""
    cur = conn.execute(
        """
        INSERT INTO talkbacks (media_path, duration_ms, created_at, delivered_at)
        VALUES (?, ?, ?, NULL)
        """,
        (media_path, duration_ms, _iso(created_at)),
    )
    conn.commit()
    return int(cur.lastrowid)


def mark_talkback_delivered(
    conn: sqlite3.Connection, talkback_id: int, delivered_at: datetime
) -> None:
    """Record that a talk-back was delivered to family (starts its 7-day clock)."""
    conn.execute(
        "UPDATE talkbacks SET delivered_at = ? WHERE id = ?",
        (_iso(delivered_at), talkback_id),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Programmes
# ---------------------------------------------------------------------------

def insert_programme(
    conn: sqlite3.Connection,
    programme_id: str,
    path: str,
    scheduled_time: datetime,
    duration: int,
    language: str,
    created_at: datetime,
) -> None:
    """Insert (or replace) a produced programme row. Stores the file path only."""
    conn.execute(
        """
        INSERT OR REPLACE INTO programmes
            (id, path, scheduled_time, duration, language, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            programme_id,
            path,
            _iso(scheduled_time),
            duration,
            language,
            _iso(created_at),
        ),
    )
    conn.commit()


def newest_programme(conn: sqlite3.Connection) -> Optional[sqlite3.Row]:
    """Return the most recently created programme row, or ``None``."""
    return conn.execute(
        "SELECT * FROM programmes ORDER BY created_at DESC, id DESC LIMIT 1"
    ).fetchone()


# ---------------------------------------------------------------------------
# Flags (single-row)
# ---------------------------------------------------------------------------

_FLAG_NAMES = frozenset(
    {"paused", "today_checked_in", "ladder_done_today", "offline_notified"}
)


def get_flag(conn: sqlite3.Connection, name: str) -> bool:
    """Return a single flag as a bool. Raises ``KeyError`` on an unknown name."""
    if name not in _FLAG_NAMES:
        raise KeyError(f"unknown flag: {name!r}")
    row = conn.execute(f"SELECT {name} FROM flags WHERE id = 1").fetchone()
    return bool(row[name]) if row else False


def set_flag(conn: sqlite3.Connection, name: str, value: bool) -> None:
    """Set a single flag. Raises ``KeyError`` on an unknown name."""
    if name not in _FLAG_NAMES:
        raise KeyError(f"unknown flag: {name!r}")
    conn.execute(f"UPDATE flags SET {name} = ? WHERE id = 1", (1 if value else 0,))
    conn.commit()


def get_flags(conn: sqlite3.Connection) -> dict[str, bool]:
    """Return all four flags as a dict of bools."""
    row = conn.execute(
        "SELECT paused, today_checked_in, ladder_done_today, offline_notified "
        "FROM flags WHERE id = 1"
    ).fetchone()
    if row is None:
        return {name: False for name in _FLAG_NAMES}
    return {name: bool(row[name]) for name in _FLAG_NAMES}
