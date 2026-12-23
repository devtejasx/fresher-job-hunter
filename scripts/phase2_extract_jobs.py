"""Phase 2 runner: discover career pages, extract jobs, print and save them.

Run from the project root::

    python -m scripts.phase2_extract_jobs                      # all enabled companies
    python -m scripts.phase2_extract_jobs --company CRED       # just one company
    python -m scripts.phase2_extract_jobs --company CRED --max-jobs 1
    python -m scripts.phase2_extract_jobs --search "fintech careers India software engineer"

This script shows RAW extraction (only a rough title-word screen). Phase 3's
script (phase3_find_fresher_jobs.py) adds the real fresher filters.
Results are saved to data/phase2_jobs.json.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from firecrawl import FirecrawlError, PaymentRequiredError, UnauthorizedError

from config.companies import load_companies
from config.settings import PROJECT_ROOT, ConfigError, get_settings
from extraction.job_extractor import JobExtractor, ListingEntry
from extraction.models import JobPosting
from pipeline.collect import collect_jobs
from scraper.firecrawl_service import FirecrawlService
from utils.logging_setup import setup_logging

logger = logging.getLogger("phase2")

OUTPUT_FILE = PROJECT_ROOT / "data" / "phase2_jobs.json"

# A rough screen: only open detail pages whose title contains one of these words.
DEFAULT_TITLE_HINTS = ("engineer", "developer", "sde", "software", "intern", "graduate", "trainee")


def title_hint_screen(hints: tuple[str, ...]):
    """Build a screen that keeps titles containing any hint word."""
    lowered = tuple(h.casefold() for h in hints)

    def screen(entry: ListingEntry) -> str | None:
        if not lowered or any(h in entry.title.casefold() for h in lowered):
            return None
        return "title has no hint word"

    return screen


def describe_years(job: JobPosting) -> str:
    """'0-2', '3+' or 'unknown' from the parsed experience numbers."""
    low, high = job.min_experience_years, job.max_experience_years
    if low is None:
        return "unknown"
    return f"{low:g}-{high:g}" if high is not None else f"{low:g}+"


def print_posting(number: int, job: JobPosting) -> None:
    """Show one job in a readable block."""
    print(f"\n[{number}] {job.title}  @ {job.company}")
    print(f"    Location   : {job.location or 'unknown'}")
    print(f"    Experience : {job.experience_text or 'not stated'}  (parsed: {describe_years(job)} yrs)")
    print(f"    Type       : {job.employment_type or 'unknown'}")
    print(f"    CGPA/%     : {job.academic_cutoff or 'none mentioned'}")
    print(f"    Skills     : {', '.join(job.skills[:10]) or 'none listed'}")
    print(f"    Posted     : {job.posted_date or 'unknown'}")
    print(f"    Apply      : {job.apply_url}")
    if job.summary:
        print(f"    Summary    : {job.summary[:300]}")


def run_search(service: FirecrawlService, query: str) -> None:
    """Discovery mode: show search results so you can add companies to the TOML."""
    hits = service.search(query, limit=10)
    print(f"\nSearch results for {query!r}:")
    for number, hit in enumerate(hits, start=1):
        print(f"[{number}] {hit.title}\n    {hit.url}\n    {hit.description[:160]}")


def main() -> int:
    """Entry point. Returns 0 on success, 1 on failure."""
    parser = argparse.ArgumentParser(description="Phase 2: extract jobs with Firecrawl")
    parser.add_argument("--company", action="append", help="Only this company (repeatable)")
    parser.add_argument("--max-jobs", type=int, help="Detail pages per company (overrides .env)")
    parser.add_argument("--all-titles", action="store_true", help="Do not pre-filter by title")
    parser.add_argument("--search", metavar="QUERY", help="Only run a careers-page search")
    args = parser.parse_args()

    try:
        settings = get_settings()
        companies = load_companies()
    except ConfigError as exc:
        print(f"CONFIG ERROR: {exc}", file=sys.stderr)
        return 1

    setup_logging(settings.log_level)
    logger.info("Key %s | budget %d credits", settings.masked_firecrawl_key,
                settings.max_credits_per_run)

    service = FirecrawlService(settings)

    if args.search:
        try:
            run_search(service, args.search)
        except FirecrawlError as exc:
            logger.error("Search failed: %s", exc)
            return 1
        logger.info("Credits used: %d", service.credits_used)
        return 0

    if args.company:
        wanted = {name.casefold() for name in args.company}
        companies = [c for c in companies if c.name.casefold() in wanted]
        if not companies:
            logger.error("No enabled company matches %s", args.company)
            return 1

    max_jobs = args.max_jobs if args.max_jobs is not None else settings.max_jobs_per_company
    screen = title_hint_screen(() if args.all_titles else DEFAULT_TITLE_HINTS)

    try:
        result = collect_jobs(companies, service, JobExtractor(service), screen, max_jobs)
    except (UnauthorizedError, PaymentRequiredError) as exc:
        logger.error("Stopping: %s", exc)
        return 1

    for number, job in enumerate(result.jobs, start=1):
        print_posting(number, job)

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_FILE.write_text(
        json.dumps([job.model_dump(mode="json") for job in result.jobs], indent=2,
                   ensure_ascii=False),
        encoding="utf-8",
    )
    print()
    logger.info(
        "Done: %d jobs extracted from %d companies, %d failed, %d credits used. Saved %s",
        len(result.jobs), result.companies_checked, len(result.failed_companies),
        service.credits_used, OUTPUT_FILE.relative_to(PROJECT_ROOT),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
