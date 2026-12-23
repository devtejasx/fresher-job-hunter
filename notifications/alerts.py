"""Decide WHAT to email and WHEN, then record what was sent.

Two kinds of email:

* **New-job alert**: every job whose ``alert_sent_at`` is still empty and whose
  verdict is in ALERT_VERDICTS. After a successful send the jobs are marked,
  so the same job is never alerted twice.
* **Daily digest**: everything first seen since the previous digest (eligible
  AND unknown), plus health numbers: runs, failures, credits used.

Order matters: we SEND first and RECORD second. If the program crashed
between the two, the worst case is one repeated email, never a missed job.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from config.email_settings import EmailSettings
from database.repository import JobRepository
from filters.job_filter import Verdict
from notifications.email_sender import Sender, build_message
from notifications.templates import ist, render_alert, render_digest

logger = logging.getLogger(__name__)

# The digest always shows both kinds; "unknown" jobs are worth a manual look.
DIGEST_VERDICTS = (Verdict.ELIGIBLE, Verdict.UNKNOWN)
# The first digest ever covers the last day.
FIRST_DIGEST_PERIOD = timedelta(days=1)
# Refuse a second digest within this time (e.g. the scheduler restarted).
MIN_DIGEST_GAP = timedelta(hours=20)


@dataclass(frozen=True)
class NotifyResult:
    sent: bool
    job_count: int = 0
    subject: str | None = None
    remaining: int = 0          # alert jobs left for the next email
    note: str = ""              # why nothing was sent


def send_new_job_alerts(
    repo: JobRepository,
    sender: Sender,
    settings: EmailSettings,
    *,
    record: bool = True,
    now: datetime | None = None,
) -> NotifyResult:
    """Email the jobs that have not been alerted yet (at most MAX_JOBS_PER_EMAIL).

    Args:
        record: False for previews: the jobs stay "not alerted".
    """
    verdicts = tuple(Verdict(v) for v in settings.alert_verdicts)
    pending = repo.pending_alerts(verdicts)
    if not pending:
        return NotifyResult(False, note="no jobs waiting for an alert")

    batch = pending[: settings.max_jobs_per_email]
    rendered = render_alert(batch)
    sender.send(build_message(rendered, settings, now or repo.now()))  # raises on failure
    if record:
        repo.record_alert_sent([job.id for job in batch], rendered.subject)
    logger.info("Alert email: %d jobs (%d still waiting)", len(batch), len(pending) - len(batch))
    return NotifyResult(True, len(batch), rendered.subject, remaining=len(pending) - len(batch))


def send_daily_digest(
    repo: JobRepository,
    sender: Sender,
    settings: EmailSettings,
    *,
    record: bool = True,
    force: bool = False,
    now: datetime | None = None,
) -> NotifyResult:
    """Email a summary of everything found since the previous digest.

    Args:
        force: send even if a digest went out less than 20 hours ago.
    """
    now = now or repo.now()
    last = repo.last_notification_at("digest")
    if last is not None and now - last < MIN_DIGEST_GAP and not force:
        return NotifyResult(False, note=f"a digest was already sent at {ist(last)} "
                                         "(use --force to send another)")

    start = last or now - FIRST_DIGEST_PERIOD
    new_jobs = repo.first_seen_since(start, DIGEST_VERDICTS)
    if not new_jobs and not settings.digest_when_empty:
        return NotifyResult(False, note="no new jobs and DIGEST_WHEN_EMPTY=false")

    rendered = render_digest(new_jobs, start, now, repo.counts(), repo.run_stats_since(start))
    sender.send(build_message(rendered, settings, now))
    if record:
        repo.record_digest_sent(len(new_jobs), rendered.subject)
    logger.info("Digest email: %d new jobs since %s", len(new_jobs), ist(start))
    return NotifyResult(True, len(new_jobs), rendered.subject)
