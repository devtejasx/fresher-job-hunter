"""The collection loop shared by every runner script (and, in Phase 6, main.py).

For each company:  find careers page -> read listing -> SCREEN each row ->
open detail pages for the rows that passed (up to a limit) -> JobPosting list.

The "screen" is a function you pass in. It looks at a listing row and returns
``None`` to keep it, or a short reason string to skip it. Screening before
opening detail pages is what keeps credit use low: a detail page costs ~5
credits, a title check costs nothing.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from firecrawl import PaymentRequiredError, UnauthorizedError

from config.companies import Company
from discovery.career_pages import resolve_listing_url
from extraction.job_extractor import JobExtractor, ListingEntry
from extraction.models import JobPosting
from scraper.firecrawl_service import (
    BudgetExceededError,
    FirecrawlService,
    RobotsDisallowedError,
)

logger = logging.getLogger(__name__)

# Takes a listing row; returns None to keep it, or a reason to skip it.
Screen = Callable[[ListingEntry], str | None]


@dataclass
class CollectResult:
    """Everything a collection run produced, plus statistics."""

    jobs: list[JobPosting] = field(default_factory=list)
    companies_checked: int = 0
    listed: int = 0                       # rows found on listing pages
    screened_out: Counter[str] = field(default_factory=Counter)  # reason -> count
    not_opened: int = 0                   # passed screening but over the per-company limit
    failed_companies: list[str] = field(default_factory=list)
    stopped_early: str | None = None      # e.g. credit budget reached


def _collect_company(
    company: Company,
    service: FirecrawlService,
    extractor: JobExtractor,
    screen: Screen,
    max_jobs: int,
    result: CollectResult,
) -> None:
    listing_url = resolve_listing_url(company, service)
    if not listing_url:
        return
    entries = extractor.extract_listing(company, listing_url)
    result.listed += len(entries)

    kept: list[ListingEntry] = []
    for entry in entries:
        reason = screen(entry)
        if reason is None:
            kept.append(entry)
        else:
            result.screened_out[reason] += 1
            logger.debug("Skip %r: %s", entry.title, reason)

    chosen = kept[:max_jobs]
    result.not_opened += len(kept) - len(chosen)
    logger.info("%s: %d listed, %d passed screening, opening %d",
                company.name, len(entries), len(kept), len(chosen))

    for entry in chosen:
        try:
            posting = extractor.extract_job(company, entry)
        except RobotsDisallowedError as exc:
            logger.warning("Skipped: %s", exc)
            continue
        if posting:
            result.jobs.append(posting)


def collect_jobs(
    companies: list[Company],
    service: FirecrawlService,
    extractor: JobExtractor,
    screen: Screen,
    max_jobs_per_company: int,
) -> CollectResult:
    """Run the collection loop over all companies.

    One failing company never stops the others. Only problems that affect
    every company (bad API key, no credits, budget reached) stop the loop.

    Raises:
        UnauthorizedError, PaymentRequiredError: account-level problems.
    """
    result = CollectResult()
    for company in companies:
        result.companies_checked += 1
        try:
            _collect_company(company, service, extractor, screen, max_jobs_per_company, result)
        except BudgetExceededError as exc:
            logger.warning("%s", exc)
            result.stopped_early = "credit budget reached"
            break
        except (UnauthorizedError, PaymentRequiredError):
            raise
        except RobotsDisallowedError as exc:
            logger.warning("%s: skipped (%s)", company.name, exc)
        except Exception:
            logger.exception("%s: failed, moving on to the next company", company.name)
            result.failed_companies.append(company.name)
    return result
