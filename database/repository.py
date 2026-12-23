"""All reading and writing of job data goes through ``JobRepository``.

The rest of the program never writes SQL. It calls methods with clear names
(``save_all``, ``pending_alerts``, ``mark_alerted``), which keeps SQL in one
place and makes it easy to test with an in-memory database.

Duplicate detection
-------------------
A job's identity is its **normalized job-page URL** (``url_key``). These all
become the same key, so the job is stored once::

    https://jobs.lever.co/cred/123/?utm_source=linkedin
    HTTPS://Jobs.Lever.co/cred/123#apply
    https://jobs.lever.co/cred/123

Safety
------
* Every value goes into SQL through ``?`` placeholders, never string
  formatting, so text from web pages can never change a query (no SQL injection).
* Every write runs inside a transaction (``with self._conn:``): it either
  fully succeeds or is fully undone.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from database.db import from_db_time, to_db_time, utc_now
from extraction.models import JobPosting
from filters.job_filter import FilterDecision, Verdict
from utils.urls import normalize_url

logger = logging.getLogger(__name__)

# Verdicts worth an email by default. Phase 5 makes this configurable.
DEFAULT_ALERT_VERDICTS: tuple[Verdict, ...] = (Verdict.ELIGIBLE,)


def job_key(url: str) -> str:
    """The duplicate-detection key for a job-page URL."""
    return normalize_url(url)


@dataclass(frozen=True)
class StoredJob:
    """A job as it is stored in the database."""

    id: int
    url_key: str
    verdict: Verdict
    reasons: tuple[str, ...]
    matched_skills: tuple[str, ...]
    job: JobPosting
    first_seen_at: datetime
    last_seen_at: datetime
    times_seen: int
    alert_sent_at: datetime | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "StoredJob":
        return cls(
            id=row["id"],
            url_key=row["url_key"],
            verdict=Verdict(row["verdict"]),
            reasons=tuple(json.loads(row["reasons"])),
            matched_skills=tuple(json.loads(row["matched_skills"])),
            job=JobPosting.model_validate_json(row["job_json"]),
            first_seen_at=from_db_time(row["first_seen_at"]),
            last_seen_at=from_db_time(row["last_seen_at"]),
            times_seen=row["times_seen"],
            alert_sent_at=from_db_time(row["alert_sent_at"]),
        )


@dataclass
class SaveReport:
    """What ``save_all`` did."""

    new_ids: list[int] = field(default_factory=list)       # jobs never seen before
    updated_ids: list[int] = field(default_factory=list)   # already stored, refreshed


def _placeholders(count: int) -> str:
    """``3`` -> ``"?, ?, ?"`` for ``IN (...)`` lists (values still go in separately)."""
    return ", ".join("?" * count)


class JobRepository:
    """Store, deduplicate and query jobs in SQLite.

    Args:
        conn: an open connection from ``database.db.connect``.
        clock: returns "now"; tests pass a fixed clock.
    """

    def __init__(self, conn: sqlite3.Connection, clock: Callable[[], datetime] = utc_now) -> None:
        self._conn = conn
        self._clock = clock

    def now(self) -> datetime:
        """The current time, from the same clock used for every stored timestamp."""
        return self._clock()

    # ------------------------------------------------------------ dedupe

    def known_keys(self) -> set[str]:
        """Keys of every stored job. Loaded once per run: one query, not hundreds."""
        return {row[0] for row in self._conn.execute("SELECT url_key FROM jobs")}

    def is_known(self, url: str) -> bool:
        row = self._conn.execute("SELECT 1 FROM jobs WHERE url_key = ?", (job_key(url),))
        return row.fetchone() is not None

    def touch(self, url_keys: Iterable[str]) -> int:
        """Record that already-stored jobs are still listed. Returns rows updated."""
        now = to_db_time(self._clock())
        keys = list(dict.fromkeys(url_keys))  # drop repeats, keep order
        with self._conn:
            cursor = self._conn.executemany(
                "UPDATE jobs SET last_seen_at = ?, times_seen = times_seen + 1 "
                "WHERE url_key = ?",
                [(now, key) for key in keys],
            )
        return cursor.rowcount

    # ------------------------------------------------------------- write

    def _save_one(self, job: JobPosting, decision: FilterDecision, now: str) -> tuple[bool, int]:
        """Insert a new job or refresh a stored one. Returns (is_new, job id).

        Must be called inside a transaction.
        """
        key = job_key(job.source_url)
        values = {
            "company": job.company,
            "title": job.title,
            "location": job.location,
            "apply_url": job.apply_url,
            "source_url": job.source_url,
            "verdict": decision.verdict.value,
            "reasons": json.dumps(decision.explain(), ensure_ascii=False),
            "matched_skills": json.dumps(list(decision.matched_skills), ensure_ascii=False),
            "job_json": job.model_dump_json(),
        }
        row = self._conn.execute("SELECT id FROM jobs WHERE url_key = ?", (key,)).fetchone()
        if row is None:
            cursor = self._conn.execute(
                """
                INSERT INTO jobs (url_key, company, title, location, apply_url, source_url,
                                  verdict, reasons, matched_skills, job_json,
                                  first_seen_at, last_seen_at)
                VALUES (:key, :company, :title, :location, :apply_url, :source_url,
                        :verdict, :reasons, :matched_skills, :job_json,
                        :first_seen, :now)
                """,
                {**values, "key": key, "first_seen": to_db_time(job.discovered_at), "now": now},
            )
            return True, cursor.lastrowid
        # Already stored: refresh the data, but KEEP first_seen_at and
        # alert_sent_at, so you are never emailed twice about the same job.
        self._conn.execute(
            """
            UPDATE jobs
               SET company = :company, title = :title, location = :location,
                   apply_url = :apply_url, source_url = :source_url,
                   verdict = :verdict, reasons = :reasons,
                   matched_skills = :matched_skills, job_json = :job_json,
                   last_seen_at = :now, times_seen = times_seen + 1
             WHERE id = :id
            """,
            {**values, "now": now, "id": row["id"]},
        )
        return False, row["id"]

    def save_all(self, results: Iterable[tuple[JobPosting, FilterDecision]]) -> SaveReport:
        """Save many jobs in ONE transaction: all are saved, or none are.

        Raises:
            sqlite3.Error: if any row is invalid; nothing is saved in that case.
        """
        report = SaveReport()
        now = to_db_time(self._clock())
        with self._conn:  # COMMIT on success, ROLLBACK on any exception
            for job, decision in results:
                is_new, job_id = self._save_one(job, decision, now)
                (report.new_ids if is_new else report.updated_ids).append(job_id)
        return report

    def update_verdict(self, job_id: int, decision: FilterDecision) -> None:
        """Store a new verdict for a job (used after editing filters.toml)."""
        with self._conn:
            self._conn.execute(
                "UPDATE jobs SET verdict = ?, reasons = ?, matched_skills = ? WHERE id = ?",
                (decision.verdict.value, json.dumps(decision.explain(), ensure_ascii=False),
                 json.dumps(list(decision.matched_skills), ensure_ascii=False), job_id),
            )

    # ------------------------------------------------------------ alerts

    def pending_alerts(
        self, verdicts: Sequence[Verdict] = DEFAULT_ALERT_VERDICTS
    ) -> list[StoredJob]:
        """Jobs with one of ``verdicts`` that have not been emailed yet, oldest first."""
        if not verdicts:
            return []
        rows = self._conn.execute(
            f"SELECT * FROM jobs WHERE alert_sent_at IS NULL "
            f"AND verdict IN ({_placeholders(len(verdicts))}) ORDER BY first_seen_at, id",
            [v.value for v in verdicts],
        )
        return [StoredJob.from_row(row) for row in rows]

    def _mark_alerted(self, job_ids: Iterable[int], now: str) -> int:
        """Set alert_sent_at for jobs not alerted yet. Call inside a transaction."""
        cursor = self._conn.executemany(
            "UPDATE jobs SET alert_sent_at = ? WHERE id = ? AND alert_sent_at IS NULL",
            [(now, job_id) for job_id in job_ids],
        )
        return cursor.rowcount

    def mark_alerted(self, job_ids: Iterable[int]) -> int:
        """Record that an email was sent. Already-alerted jobs keep their first time."""
        with self._conn:
            return self._mark_alerted(job_ids, to_db_time(self._clock()))

    def record_alert_sent(self, job_ids: Sequence[int], subject: str) -> int:
        """After an alert email is sent: mark its jobs AND log the email, in one transaction."""
        now = to_db_time(self._clock())
        with self._conn:
            marked = self._mark_alerted(job_ids, now)
            self._conn.execute(
                "INSERT INTO notifications (kind, sent_at, job_count, subject) "
                "VALUES ('alert', ?, ?, ?)",
                (now, len(job_ids), subject),
            )
        return marked

    def record_digest_sent(self, job_count: int, subject: str) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO notifications (kind, sent_at, job_count, subject) "
                "VALUES ('digest', ?, ?, ?)",
                (to_db_time(self._clock()), job_count, subject),
            )

    def last_notification_at(self, kind: str) -> datetime | None:
        """When the last email of this kind ('alert' or 'digest') was sent."""
        row = self._conn.execute(
            "SELECT MAX(sent_at) FROM notifications WHERE kind = ?", (kind,)).fetchone()
        return from_db_time(row[0])

    # ------------------------------------------------------------- read

    def get(self, job_id: int) -> StoredJob | None:
        row = self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return StoredJob.from_row(row) if row else None

    def list_jobs(
        self, verdicts: Sequence[Verdict] | None = None, limit: int | None = None
    ) -> list[StoredJob]:
        """Stored jobs, newest first, optionally only some verdicts."""
        sql = "SELECT * FROM jobs"
        params: list[object] = []
        if verdicts:
            sql += f" WHERE verdict IN ({_placeholders(len(verdicts))})"
            params += [v.value for v in verdicts]
        sql += " ORDER BY first_seen_at DESC, id DESC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        return [StoredJob.from_row(row) for row in self._conn.execute(sql, params)]

    def first_seen_since(
        self, since: datetime, verdicts: Sequence[Verdict] = DEFAULT_ALERT_VERDICTS
    ) -> list[StoredJob]:
        """Jobs first found at or after ``since`` (for the daily digest)."""
        if not verdicts:
            return []
        rows = self._conn.execute(
            f"SELECT * FROM jobs WHERE first_seen_at >= ? "
            f"AND verdict IN ({_placeholders(len(verdicts))}) ORDER BY first_seen_at, id",
            [to_db_time(since), *(v.value for v in verdicts)],
        )
        return [StoredJob.from_row(row) for row in rows]

    def counts(self) -> dict[str, int]:
        """Number of stored jobs per verdict, plus 'total' and 'pending_alert'."""
        result = {v.value: 0 for v in Verdict}
        for row in self._conn.execute("SELECT verdict, COUNT(*) FROM jobs GROUP BY verdict"):
            result[row[0]] = row[1]
        result["total"] = sum(result[v.value] for v in Verdict)
        result["pending_alert"] = len(self.pending_alerts())
        return result

    # ------------------------------------------------------------- runs

    def start_run(self, source: str) -> int:
        """Record the start of a run; returns its id."""
        with self._conn:
            cursor = self._conn.execute(
                "INSERT INTO runs (started_at, source) VALUES (?, ?)",
                (to_db_time(self._clock()), source),
            )
        return cursor.lastrowid

    def finish_run(
        self,
        run_id: int,
        *,
        ok: bool,
        companies_checked: int = 0,
        jobs_found: int = 0,
        new_jobs: int = 0,
        credits_used: int = 0,
        error: str | None = None,
    ) -> None:
        """Record how a run ended. ``error`` must never contain secrets."""
        with self._conn:
            self._conn.execute(
                """
                UPDATE runs SET finished_at = ?, status = ?, companies_checked = ?,
                       jobs_found = ?, new_jobs = ?, credits_used = ?, error = ?
                 WHERE id = ?
                """,
                (to_db_time(self._clock()), "ok" if ok else "failed", companies_checked,
                 jobs_found, new_jobs, credits_used, error, run_id),
            )

    def run_stats_since(self, since: datetime) -> dict[str, int]:
        """How many runs started at or after ``since``, failures, credits, new jobs."""
        row = self._conn.execute(
            """
            SELECT COUNT(*) AS runs,
                   COALESCE(SUM(status = 'failed'), 0) AS failed,
                   COALESCE(SUM(credits_used), 0) AS credits,
                   COALESCE(SUM(new_jobs), 0) AS new_jobs
              FROM runs WHERE started_at >= ?
            """,
            (to_db_time(since),),
        ).fetchone()
        return dict(row)

    def last_runs(self, limit: int = 5) -> list[sqlite3.Row]:
        return list(self._conn.execute(
            "SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)))
