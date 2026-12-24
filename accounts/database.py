"""The accounts database: a SQLite file on this computer, Postgres online.

What people save lives here: their account, profile, saved jobs and followed
companies. The openings and companies themselves stay in files, because they
are the same for everyone.

The same SQL runs on both databases. One ``with database.open() as db:`` block
is one transaction: either everything in it is saved, or nothing is.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from config.settings import PROJECT_ROOT

logger = logging.getLogger(__name__)

LOCAL_FILE: Path = PROJECT_ROOT / "data" / "accounts.db"

# To change the tables, add a new list at the end. Never edit an old one: a
# database that already exists only runs the lists it has not seen yet.
CHANGES: list[list[str]] = [[
    """CREATE TABLE users (
        id TEXT PRIMARY KEY,
        email TEXT NOT NULL,
        email_key TEXT NOT NULL UNIQUE,      -- in small letters: one account per address
        name TEXT NOT NULL,
        password TEXT NOT NULL,              -- a scrypt hash, never the password itself
        recovery TEXT NOT NULL,              -- a hash of the recovery code
        created_at TEXT NOT NULL,
        visited_on TEXT,                     -- the day of the latest visit ...
        visited_before TEXT                  -- ... and of the one before, to mark new openings
    )""",
    """CREATE TABLE sessions (                -- one row per browser that is logged in
        token TEXT PRIMARY KEY,              -- a hash of the cookie
        user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        device TEXT NOT NULL,                -- "Chrome on Windows"
        created_at TEXT NOT NULL,
        seen_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    )""",
    "CREATE INDEX sessions_by_user ON sessions (user_id)",
    """CREATE TABLE profiles (
        user_id TEXT PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
        details TEXT NOT NULL,               -- JSON, see accounts/profile.py
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE tracked_jobs (            -- saved and applied openings
        user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        job_id TEXT NOT NULL,
        stage TEXT NOT NULL,                 -- see accounts/lists.py
        title TEXT NOT NULL,                 -- kept, because openings disappear when filled
        company TEXT NOT NULL,
        place TEXT NOT NULL,
        url TEXT NOT NULL,
        note TEXT NOT NULL,
        added_at TEXT NOT NULL,
        changed_at TEXT NOT NULL,
        PRIMARY KEY (user_id, job_id)
    )""",
    """CREATE TABLE followed_companies (
        user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        company TEXT NOT NULL,
        added_at TEXT NOT NULL,
        PRIMARY KEY (user_id, company)
    )""",
    """CREATE TABLE attempts (                -- how often something was tried, see accounts/limits.py
        key TEXT PRIMARY KEY,
        tries INTEGER NOT NULL,
        since TEXT NOT NULL
    )""",
]]


class DatabaseDown(Exception):
    """The database cannot be reached right now."""


def moment(*, minutes: float = 0, days: float = 0) -> str:
    """Now, or some time from now, as text that sorts in the right order."""
    then = datetime.now(timezone.utc) + timedelta(days=days, minutes=minutes)
    return then.isoformat(timespec="seconds")


class Connection:
    """Runs SQL written with ``?`` on either database. Rows come back as dicts."""

    def __init__(self, raw: Any, mark: str) -> None:
        self._raw = raw
        self._mark = mark

    def run(self, sql: str, *values: Any) -> int:
        """Change something. Returns how many rows were changed."""
        return self._raw.execute(sql.replace("?", self._mark), values).rowcount

    def one(self, sql: str, *values: Any) -> dict[str, Any] | None:
        row = self._raw.execute(sql.replace("?", self._mark), values).fetchone()
        return dict(row) if row is not None else None

    def all(self, sql: str, *values: Any) -> list[dict[str, Any]]:
        return [dict(row) for row in self._raw.execute(sql.replace("?", self._mark), values)]


def _prefer_wal(raw: sqlite3.Connection) -> None:
    """Lets people read while somebody saves. The file remembers it, so one switch is enough.

    Unlike everything else in SQLite, this switch does not wait for its turn: when
    several programs open a new file at once, it fails for all but one. That does no
    harm, because the one that made it did it for all.
    """
    try:
        if raw.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
            raw.execute("PRAGMA journal_mode = WAL")
    except sqlite3.OperationalError:
        pass


class Database:
    """Opens connections, and creates the tables the first time."""

    def __init__(self, place: str | Path) -> None:
        self._place = str(place)
        self.is_postgres = self._place.startswith(("postgres://", "postgresql://"))
        self._ready = False
        self._lock = threading.Lock()

    def __repr__(self) -> str:                 # the address holds a password: never show it
        return f"Database({'postgres' if self.is_postgres else 'sqlite'})"

    @contextmanager
    def open(self) -> Iterator[Connection]:
        """One transaction.

        Raises:
            DatabaseDown: the database cannot be reached or stopped answering.
        """
        if not self._ready:
            with self._lock:
                if not self._ready:
                    with self._transaction() as db:
                        self._create_tables(db)
                    self._ready = True
        with self._transaction() as db:
            yield db

    def _transaction(self) -> Any:
        return self._postgres() if self.is_postgres else self._sqlite()

    @contextmanager
    def _sqlite(self) -> Iterator[Connection]:
        Path(self._place).parent.mkdir(parents=True, exist_ok=True)
        try:
            raw = sqlite3.connect(self._place, timeout=10, isolation_level=None)
        except sqlite3.OperationalError as exc:
            raise DatabaseDown(str(exc)) from exc
        try:
            raw.row_factory = sqlite3.Row
            raw.execute("PRAGMA foreign_keys = ON")
            _prefer_wal(raw)
            raw.execute("BEGIN IMMEDIATE")
            yield Connection(raw, "?")
            raw.execute("COMMIT")
        except sqlite3.OperationalError as exc:
            raise DatabaseDown(str(exc)) from exc
        finally:
            raw.close()                        # without COMMIT this undoes everything

    @contextmanager
    def _postgres(self) -> Iterator[Connection]:
        import psycopg                         # only online, so the rest starts faster
        from psycopg.rows import dict_row

        try:
            # Hosted databases share connections between visitors, and then
            # prepared statements do not work: prepare_threshold=None.
            with psycopg.connect(self._place, row_factory=dict_row, connect_timeout=8,
                                 prepare_threshold=None) as raw:
                yield Connection(raw, "%s")    # leaving the block saves, an error undoes
        except psycopg.OperationalError as exc:
            # The message can name the server: keep it out of the visitor's page.
            logger.error("The accounts database did not answer: %s", type(exc).__name__)
            raise DatabaseDown("no answer") from exc

    def _create_tables(self, db: Connection) -> None:
        if self.is_postgres:                   # two servers starting at once take turns
            db.one("SELECT pg_advisory_xact_lock(?)", 741_192_701)
        db.run("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
        row = db.one("SELECT version FROM schema_version")
        done = row["version"] if row else 0
        for statements in CHANGES[done:]:
            for statement in statements:
                db.run(statement)
        if row is None:
            db.run("INSERT INTO schema_version (version) VALUES (?)", len(CHANGES))
        elif done < len(CHANGES):
            db.run("UPDATE schema_version SET version = ?", len(CHANGES))


def find_database() -> Database | None:
    """The database to use, or None when accounts are not set up.

    Online, the hosting service passes the address in ``DATABASE_URL``. On this
    computer a file in ``data/`` is enough.
    """
    address = (os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL") or "").strip()
    if address:
        return Database(address)
    if os.getenv("VERCEL"):                    # files do not survive there
        return None
    return Database(LOCAL_FILE)
