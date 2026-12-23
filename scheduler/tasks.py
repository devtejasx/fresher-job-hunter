"""The jobs the program can do, each as one function that returns True on success.

    task_scrape   find new jobs and store them        (uses Firecrawl credits)
    task_alerts   email jobs not alerted yet          (free)
    task_digest   email the daily summary             (free)
    task_openings refresh the website's list of openings (free: public job boards)
    task_run      scrape, then alerts
    task_daily    openings, scrape, alerts, digest    (one call per day)

``main.py`` calls these for one-off commands; the scheduler calls them on a
timer; GitHub Actions calls ``task_daily`` once a day.

Each task loads only the settings it needs, so for example ``alerts`` works
without a Firecrawl key. Expected problems (bad config, email refused,
database unusable) are logged as one clear line and the task returns False.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from config.companies import Company, load_companies
from config.email_settings import EmailSettings, get_email_settings
from config.filters import load_filter_config
from config.settings import ConfigError, get_settings, resolve_database_path
from database.db import DatabaseError, connect, utc_now
from database.repository import JobRepository
from notifications.alerts import send_daily_digest, send_new_job_alerts
from notifications.email_sender import EmailError, OutboxSender, Sender, SmtpSender
from openings.boards import load_boards
from openings.from_database import jobs_from_database
from openings.http_client import PoliteClient
from openings.models import load_snapshot, save_snapshot
from openings.refresh import refresh
from openings.text_cache import load_cache, save_cache
from pipeline.run import scrape_and_store

logger = logging.getLogger(__name__)

EMAIL_HELP = ("Fill in GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env, or run with "
              "--dry-run (preview only) or --no-email.")


@dataclass(frozen=True)
class RunOptions:
    dry_run: bool = False                 # save emails to data/outbox/ instead of sending
    send_email: bool = True               # False = scrape and store only
    companies: tuple[str, ...] = ()       # empty = every enabled company
    max_jobs: int | None = None           # NEW detail pages per company (None = .env value)


@contextmanager
def open_repository(path: Path) -> Iterator[JobRepository]:
    """Open the database for one task and always close it afterwards."""
    conn = connect(path)
    try:
        yield JobRepository(conn)
    finally:
        conn.close()


def select_companies(names: tuple[str, ...]) -> list[Company]:
    companies = load_companies()
    if not names:
        return companies
    wanted = {name.casefold() for name in names}
    chosen = [c for c in companies if c.name.casefold() in wanted]
    if not chosen:
        raise ConfigError(f"no enabled company in config/companies.toml matches {list(names)}")
    return chosen


def _email_setup(opts: RunOptions) -> tuple[EmailSettings, Sender]:
    settings = get_email_settings(require_credentials=not opts.dry_run)
    sender: Sender = OutboxSender() if opts.dry_run else SmtpSender(settings)
    return settings, sender


# ------------------------------------------------------------------ tasks

def task_scrape(opts: RunOptions) -> bool:
    try:
        settings = get_settings()
        config = load_filter_config()
        companies = select_companies(opts.companies)
        with open_repository(settings.database_path) as repo:
            report = scrape_and_store(repo, settings, config, companies,
                                      max_jobs_per_company=opts.max_jobs)
    except ConfigError as exc:
        logger.error("Configuration problem: %s", exc)
        return False
    except DatabaseError as exc:
        logger.error("%s", exc)
        return False
    return report.ok


def task_openings() -> bool:
    """Refresh the website's list (web/data/openings.json). Uses 0 credits."""
    try:
        boards = load_boards()
    except ConfigError as exc:
        logger.error("Configuration problem: %s", exc)
        return False
    now = utc_now()
    try:
        with open_repository(resolve_database_path()) as repo:
            extra = jobs_from_database(repo, now)
    except DatabaseError as exc:
        # The website does not depend on the alert database.
        logger.warning("Skipping jobs from the alert database: %s", exc)
        extra = []

    logger.info("Reading %d company job boards (first run: ~8 minutes, later: ~2)...", len(boards))
    texts = load_cache()
    snapshot, report = refresh(boards, load_snapshot(), PoliteClient(), texts,
                               now=now, extra_jobs=extra)
    for name, problem in sorted(report.boards_failed.items()):
        logger.warning("Not read today: %s (%s)", name, problem)
    # Most boards failing means OUR side is broken (no internet, blocked):
    # keep yesterday's file rather than publish a half-empty one.
    if report.boards_read < len(boards) / 2:
        logger.error("Only %d of %d boards could be read, so the old list is kept",
                     report.boards_read, len(boards))
        return False
    save_snapshot(snapshot)
    save_cache(texts)
    logger.info("Openings on the site: %d (%d new, %d gone) from %d of %d boards; %d job texts read",
                len(snapshot.openings), len(report.new), report.gone, report.boards_read,
                len(boards), report.texts_read)
    return True


def task_alerts(opts: RunOptions) -> bool:
    try:
        settings, sender = _email_setup(opts)
        with open_repository(resolve_database_path()) as repo:
            while True:
                result = send_new_job_alerts(repo, sender, settings, record=not opts.dry_run)
                if not result.sent:
                    logger.info("No alert email: %s", result.note)
                    break
                # A preview never marks jobs, so stop after one; real sends repeat
                # until every waiting job has been emailed.
                if opts.dry_run or result.remaining == 0:
                    break
    except ConfigError as exc:
        logger.error("Email is not set up: %s %s", exc, EMAIL_HELP)
        return False
    except (EmailError, DatabaseError) as exc:
        logger.error("%s", exc)
        return False
    return True


def task_digest(opts: RunOptions, force: bool = False) -> bool:
    try:
        settings, sender = _email_setup(opts)
        with open_repository(resolve_database_path()) as repo:
            result = send_daily_digest(repo, sender, settings, record=not opts.dry_run,
                                       force=force)
        if not result.sent:
            logger.info("No digest: %s", result.note)
    except ConfigError as exc:
        logger.error("Email is not set up: %s %s", exc, EMAIL_HELP)
        return False
    except (EmailError, DatabaseError) as exc:
        logger.error("%s", exc)
        return False
    return True


def task_run(opts: RunOptions) -> bool:
    """Scrape, then email alerts. Alerts are sent even if scraping failed,
    so jobs found earlier are never stuck waiting."""
    ok = task_scrape(opts)
    if opts.send_email:
        ok = task_alerts(opts) and ok
    return ok


def task_daily(opts: RunOptions, force_digest: bool = False) -> bool:
    """Everything for one day: the website's openings, scrape, alerts, digest."""
    ok = task_openings()
    ok = task_run(opts) and ok
    if opts.send_email:
        ok = task_digest(opts, force=force_digest) and ok
    return ok
