"""One complete scraping cycle: find -> skip known -> screen -> extract -> filter -> store.

Used by ``scripts/phase4_save_jobs.py``, ``main.py`` and the scheduler, so the
logic lives in exactly one place.

Error handling: an account-level Firecrawl problem (bad key, no credits) or any
unexpected error ends the cycle, is recorded in the ``runs`` table, and is
reported back as ``ok=False``. It never crashes the scheduler.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from firecrawl import PaymentRequiredError, UnauthorizedError

from config.companies import Company
from config.filters import FilterConfig
from config.settings import Settings
from database.repository import JobRepository, SaveReport
from extraction.job_extractor import JobExtractor
from extraction.models import JobPosting
from filters.job_filter import evaluate_job
from pipeline.collect import CollectResult, collect_jobs
from pipeline.screens import SkipKnownJobs, filter_screen
from scraper.firecrawl_service import FirecrawlService

logger = logging.getLogger(__name__)


@dataclass
class CycleReport:
    ok: bool
    saved: SaveReport = field(default_factory=SaveReport)
    collect: CollectResult | None = None
    skipped_known: int = 0
    credits_used: int = 0
    error: str | None = None


def save_jobs(repo: JobRepository, jobs: list[JobPosting], config: FilterConfig) -> SaveReport:
    """Filter jobs (Phase 3) and store them (Phase 4) in one transaction."""
    return repo.save_all([(job, evaluate_job(job, config)) for job in jobs])


def scrape_and_store(
    repo: JobRepository,
    settings: Settings,
    config: FilterConfig,
    companies: list[Company],
    *,
    max_jobs_per_company: int | None = None,
    service: FirecrawlService | None = None,
) -> CycleReport:
    """Run one cycle and record it in the ``runs`` table.

    Args:
        service: pass a FirecrawlService built on a fake client in tests.
    """
    service = service or FirecrawlService(settings)
    max_jobs = settings.max_jobs_per_company if max_jobs_per_company is None else max_jobs_per_company
    screen = SkipKnownJobs(repo.known_keys(), filter_screen(config))
    run_id = repo.start_run("live")

    try:
        result = collect_jobs(companies, service, JobExtractor(service), screen, max_jobs)
        repo.touch(screen.seen_keys)
        saved = save_jobs(repo, result.jobs, config)
    except (UnauthorizedError, PaymentRequiredError) as exc:
        # Firecrawl's message never contains the key itself.
        logger.error("Firecrawl account problem, stopping this cycle: %s", exc)
        repo.finish_run(run_id, ok=False, credits_used=service.credits_used,
                        error=type(exc).__name__)
        return CycleReport(ok=False, credits_used=service.credits_used,
                           error=type(exc).__name__)
    except Exception as exc:  # the boundary of one cycle: log it fully, record it, carry on
        logger.exception("Scraping cycle failed")
        repo.finish_run(run_id, ok=False, credits_used=service.credits_used,
                        error=type(exc).__name__)
        return CycleReport(ok=False, credits_used=service.credits_used,
                           error=type(exc).__name__)

    # A cycle where EVERY company failed is a failure (e.g. no internet).
    ok = not (companies and len(result.failed_companies) == len(companies))
    repo.finish_run(run_id, ok=ok, companies_checked=result.companies_checked,
                    jobs_found=len(result.jobs), new_jobs=len(saved.new_ids),
                    credits_used=service.credits_used,
                    error=None if ok else "all companies failed")
    logger.info("Cycle done: %d new jobs, %d known jobs skipped for free, %d credits used",
                len(saved.new_ids), len(screen.seen_keys), service.credits_used)
    return CycleReport(ok=ok, saved=saved, collect=result, skipped_known=len(screen.seen_keys),
                       credits_used=service.credits_used)
