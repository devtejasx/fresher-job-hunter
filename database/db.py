"""Open the SQLite database and create (or upgrade) its tables.

Why SQLite?
-----------
SQLite is a whole SQL database stored in ONE file (``data/jobs.db``). It ships
with Python (``import sqlite3``), needs no server, no password and no install,
and handles far more data than this project will ever produce.

Schema versions
---------------
SQLite keeps a free integer in every database file called ``user_version``.
We use it to remember which version of our tables the file contains:

    0  -> brand-new empty file: create everything
    1  -> Phase 4 tables: add the Phase 5 "notifications" table
    2  -> current version: nothing to do
    3+ -> made by a NEWER version of this program: refuse to touch it

When a phase needs a new table or column, we add ``MIGRATIONS[n]`` and bump
``SCHEMA_VERSION``; existing databases are upgraded automatically and no
saved jobs are lost. Phase 5 did exactly this with ``MIGRATIONS[2]``.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 2

# Each entry upgrades the database from version (n - 1) to version n.
MIGRATIONS: dict[int, str] = {
    1: """
    -- One row per job opening. The same job is NEVER stored twice: url_key is
    -- the normalized job-page URL and has a UNIQUE constraint.
    CREATE TABLE jobs (
        id              INTEGER PRIMARY KEY,
        url_key         TEXT    NOT NULL UNIQUE,
        company         TEXT    NOT NULL,
        title           TEXT    NOT NULL,
        location        TEXT,
        apply_url       TEXT    NOT NULL,
        source_url      TEXT    NOT NULL,
        verdict         TEXT    NOT NULL
                        CHECK (verdict IN ('eligible', 'unknown', 'rejected')),
        reasons         TEXT    NOT NULL DEFAULT '[]',   -- JSON list of strings
        matched_skills  TEXT    NOT NULL DEFAULT '[]',   -- JSON list of strings
        job_json        TEXT    NOT NULL,                -- the full JobPosting
        first_seen_at   TEXT    NOT NULL,                -- when we first found it
        last_seen_at    TEXT    NOT NULL,                -- last time it was still listed
        times_seen      INTEGER NOT NULL DEFAULT 1 CHECK (times_seen >= 1),
        alert_sent_at   TEXT                             -- NULL = no email sent yet
    );

    -- Speeds up "which jobs still need an email?" (Phase 5).
    CREATE INDEX idx_jobs_pending_alert ON jobs (verdict, alert_sent_at);
    -- Speeds up "which jobs did we find in the last 24 hours?" (daily digest).
    CREATE INDEX idx_jobs_first_seen ON jobs (first_seen_at);

    -- One row per run of the program: useful for debugging and monitoring.
    CREATE TABLE runs (
        id                INTEGER PRIMARY KEY,
        started_at        TEXT    NOT NULL,
        finished_at       TEXT,
        source            TEXT    NOT NULL,              -- 'live' or 'file'
        status            TEXT    NOT NULL DEFAULT 'running'
                          CHECK (status IN ('running', 'ok', 'failed')),
        companies_checked INTEGER NOT NULL DEFAULT 0,
        jobs_found        INTEGER NOT NULL DEFAULT 0,
        new_jobs          INTEGER NOT NULL DEFAULT 0,
        credits_used      INTEGER NOT NULL DEFAULT 0,
        error             TEXT
    );
    """,
    2: """
    -- One row per email actually sent (Phase 5). The daily digest uses the
    -- time of the previous digest, so no job is ever missed or listed twice.
    CREATE TABLE notifications (
        id          INTEGER PRIMARY KEY,
        kind        TEXT    NOT NULL CHECK (kind IN ('alert', 'digest')),
        sent_at     TEXT    NOT NULL,
        job_count   INTEGER NOT NULL DEFAULT 0,
        subject     TEXT    NOT NULL
    );
    CREATE INDEX idx_notifications_kind ON notifications (kind, sent_at);
    """,
}


class DatabaseError(Exception):
    """Raised when the database file cannot be used safely."""


# ------------------------------------------------------------------ time

def to_db_time(moment: datetime) -> str:
    """Store times as UTC ISO-8601 text, e.g. ``2026-12-06T09:30:00+00:00``.

    Every value uses the same timezone and format, so comparing the TEXT
    values in SQL (``first_seen_at >= ?``) gives the right time order.
    A time without a timezone is assumed to be UTC already.
    """
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def from_db_time(text: str | None) -> datetime | None:
    """Read a time stored by ``to_db_time``; NULL stays None."""
    return datetime.fromisoformat(text) if text else None


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------- connection

def connect(path: Path | str) -> sqlite3.Connection:
    """Open (or create) the database at ``path`` and make sure tables exist.

    Pass ``":memory:"`` for a throw-away database that lives only in RAM
    (the unit tests do this).

    Raises:
        DatabaseError: if the file is not a database, or is from a newer version.
    """
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = sqlite3.connect(path, timeout=10)  # wait up to 10 s if the file is busy
        conn.row_factory = sqlite3.Row            # rows behave like dicts: row["title"]
        conn.execute("PRAGMA foreign_keys = ON")
        apply_migrations(conn)
    except sqlite3.DatabaseError as exc:
        raise DatabaseError(f"Cannot open database {path}: {exc}") from exc
    return conn


def apply_migrations(conn: sqlite3.Connection) -> None:
    """Bring the database up to ``SCHEMA_VERSION``, one step at a time.

    Each step runs inside a transaction: if anything fails, the step is rolled
    back and the file is left exactly as it was.
    """
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    if current > SCHEMA_VERSION:
        raise DatabaseError(
            f"database schema is version {current}, but this program only knows "
            f"version {SCHEMA_VERSION}. Update the program or use another DATABASE_PATH."
        )
    for version in range(current + 1, SCHEMA_VERSION + 1):
        logger.info("Upgrading database schema to version %d", version)
        try:
            conn.executescript(
                "BEGIN;\n"
                f"{MIGRATIONS[version]}\n"
                f"PRAGMA user_version = {version};\n"
                "COMMIT;"
            )
        except sqlite3.Error:
            if conn.in_transaction:
                conn.rollback()
            raise
