"""Phase 3 runner: collect jobs and keep only fresher SDE roles in India.

Run from the project root::

    # Live: scrape, screen titles BEFORE opening detail pages, then filter
    python -m scripts.phase3_find_fresher_jobs
    python -m scripts.phase3_find_fresher_jobs --company Meesho --max-jobs 3

    # Offline (0 credits): re-run the filters on jobs saved by an earlier run.
    # Perfect for experimenting with config/filters.toml.
    python -m scripts.phase3_find_fresher_jobs --from-file data/phase2_jobs.json

Results are saved to data/phase3_results.json.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from firecrawl import PaymentRequiredError, UnauthorizedError
from pydantic import ValidationError

from config.companies import load_companies
from config.filters import FilterConfig, load_filter_config
from config.settings import PROJECT_ROOT, ConfigError, get_settings
from extraction.job_extractor import JobExtractor
from extraction.models import JobPosting
from filters.job_filter import FilterDecision, Verdict, evaluate_job
from pipeline.collect import CollectResult, collect_jobs
from pipeline.screens import filter_screen
from scraper.firecrawl_service import FirecrawlService
from utils.logging_setup import setup_logging

logger = logging.getLogger("phase3")

OUTPUT_FILE = PROJECT_ROOT / "data" / "phase3_results.json"


def load_jobs_from_file(path: Path) -> list[JobPosting]:
    """Read jobs saved by an earlier run (a JSON list of JobPosting objects)."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    jobs: list[JobPosting] = []
    for item in raw:
        if isinstance(item, dict) and "job" in item:  # phase3_results.json format
            item = item["job"]
        try:
            jobs.append(JobPosting.model_validate(item))
        except ValidationError as exc:
            logger.warning("Skipping an invalid saved job: %s", exc)
    return jobs


def print_report(results: list[tuple[JobPosting, FilterDecision]]) -> None:
    """Print eligible jobs first (best skill match first), then unknown, then rejected."""
    def by_skills(pair: tuple[JobPosting, FilterDecision]) -> int:
        return -len(pair[1].matched_skills)

    for verdict, heading in ((Verdict.ELIGIBLE, "ELIGIBLE - open to freshers"),
                             (Verdict.UNKNOWN, "UNKNOWN - right role, experience not stated")):
        group = sorted((r for r in results if r[1].verdict is verdict), key=by_skills)
        print(f"\n=== {heading}: {len(group)} ===")
        for number, (job, decision) in enumerate(group, start=1):
            print(f"\n[{number}] {job.title}  @ {job.company}  ({job.location or 'location unknown'})")
            print(f"    Experience : {job.experience_text or 'not stated'}")
            print(f"    Your skills: {', '.join(decision.matched_skills) or 'none matched'}")
            print(f"    Apply      : {job.apply_url}")
            for line in decision.explain():
                print(f"      {line}")

    rejected = [r for r in results if r[1].verdict is Verdict.REJECTED]
    print(f"\n=== REJECTED: {len(rejected)} ===")
    for job, decision in rejected:
        reasons = "; ".join(f.detail for f in decision.rejections)
        print(f"  - {job.title} @ {job.company}: {reasons}")


def print_collect_stats(result: CollectResult) -> None:
    screened = ", ".join(f"{k} {v}" for k, v in result.screened_out.most_common()) or "none"
    print(f"\nListing rows: {result.listed} | screened out before opening: "
          f"{sum(result.screened_out.values())} ({screened}) | "
          f"passed but over per-company limit: {result.not_opened}")
    if result.failed_companies:
        print(f"Failed companies: {', '.join(result.failed_companies)}")
    if result.stopped_early:
        print(f"Stopped early: {result.stopped_early}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 3: find fresher SDE jobs")
    parser.add_argument("--company", action="append", help="Only this company (repeatable)")
    parser.add_argument("--max-jobs", type=int, help="Detail pages per company (overrides .env)")
    parser.add_argument("--from-file", type=Path, help="Filter saved jobs instead of scraping")
    args = parser.parse_args()

    try:
        filter_config = load_filter_config()
        settings = get_settings() if args.from_file is None else None
        companies = load_companies() if args.from_file is None else []
    except ConfigError as exc:
        print(f"CONFIG ERROR: {exc}", file=sys.stderr)
        return 1

    setup_logging(settings.log_level if settings else "INFO")

    if args.from_file:
        if not args.from_file.exists():
            logger.error("File not found: %s", args.from_file)
            return 1
        jobs = load_jobs_from_file(args.from_file)
        logger.info("Loaded %d saved jobs from %s (no credits used)", len(jobs), args.from_file)
        collect_result = None
        service = None
    else:
        assert settings is not None
        if args.company:
            wanted = {name.casefold() for name in args.company}
            companies = [c for c in companies if c.name.casefold() in wanted]
            if not companies:
                logger.error("No enabled company matches %s", args.company)
                return 1
        service = FirecrawlService(settings)
        max_jobs = args.max_jobs if args.max_jobs is not None else settings.max_jobs_per_company
        try:
            collect_result = collect_jobs(companies, service, JobExtractor(service),
                                          filter_screen(filter_config), max_jobs)
        except (UnauthorizedError, PaymentRequiredError) as exc:
            logger.error("Stopping: %s", exc)
            return 1
        jobs = collect_result.jobs

    results = [(job, evaluate_job(job, filter_config)) for job in jobs]
    print_report(results)
    if collect_result:
        print_collect_stats(collect_result)

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_FILE.write_text(json.dumps([
        {
            "verdict": decision.verdict.value,
            "reasons": decision.explain(),
            "matched_skills": list(decision.matched_skills),
            "job": job.model_dump(mode="json"),
        }
        for job, decision in results
    ], indent=2, ensure_ascii=False), encoding="utf-8")

    counts = {v: sum(1 for _, d in results if d.verdict is v) for v in Verdict}
    logger.info("Done: %d eligible, %d unknown, %d rejected%s. Saved %s",
                counts[Verdict.ELIGIBLE], counts[Verdict.UNKNOWN], counts[Verdict.REJECTED],
                f", {service.credits_used} credits used" if service else "",
                OUTPUT_FILE.relative_to(PROJECT_ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
