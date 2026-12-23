"""Phase 4 runner: find jobs, filter them, and remember them in SQLite.

Run from the project root::

    # Live: skips jobs already in the database BEFORE paying for their pages
    python -m scripts.phase4_save_jobs
    python -m scripts.phase4_save_jobs --company HackerRank --max-jobs 2

    # Offline, 0 credits
    python -m scripts.phase4_save_jobs --from-file data/phase3_results.json   # import
    python -m scripts.phase4_save_jobs --list                 # what is stored
    python -m scripts.phase4_save_jobs --refilter             # re-apply filters.toml

The database file is DATABASE_PATH in .env (default data/jobs.db).
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from config.companies import load_companies
from config.filters import FilterConfig, load_filter_config
from config.settings import PROJECT_ROOT, ConfigError, Settings, get_settings, resolve_database_path
from database.db import DatabaseError, connect
from database.repository import JobRepository, SaveReport
from filters.job_filter import Verdict, evaluate_job
from pipeline.run import save_jobs, scrape_and_store
from scripts.phase3_find_fresher_jobs import load_jobs_from_file, print_collect_stats
from utils.logging_setup import setup_logging

logger = logging.getLogger("phase4")


def show_path(path: Path) -> str:
    """Print paths inside the project as short relative paths."""
    try:
        return str(path.relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


# ------------------------------------------------------------------ output

def print_saved(repo: JobRepository, report: SaveReport) -> None:
    """Show the jobs that are NEW in this run; already-stored ones are only counted."""
    new_jobs = [repo.get(job_id) for job_id in report.new_ids]
    print(f"\n=== NEW jobs saved: {len(new_jobs)} ===")
    for stored in new_jobs:
        if stored is None:
            continue
        job = stored.job
        print(f"  [{stored.verdict.value:8}] {job.title} @ {job.company} "
              f"({job.location or 'location unknown'})")
        if stored.verdict is not Verdict.REJECTED:
            print(f"             apply: {job.apply_url}")
    if report.updated_ids:
        print(f"Already stored (refreshed, not new): {len(report.updated_ids)}")


def print_database_summary(repo: JobRepository, db_path: Path) -> None:
    counts = repo.counts()
    print(f"\nDatabase {show_path(db_path)}: {counts['total']} jobs "
          f"({counts['eligible']} eligible, {counts['unknown']} unknown, "
          f"{counts['rejected']} rejected) | waiting for an email alert: "
          f"{counts['pending_alert']}")


def print_job_list(repo: JobRepository, limit: int) -> None:
    jobs = repo.list_jobs(limit=limit)
    if not jobs:
        print("The database is empty. Run with --from-file or a live run first.")
        return
    print(f"\n{'ID':>4}  {'VERDICT':8}  {'FIRST SEEN':10}  {'SEEN':>4}  {'ALERT':10}  JOB")
    for stored in jobs:
        alert = stored.alert_sent_at.date().isoformat() if stored.alert_sent_at else "not sent"
        print(f"{stored.id:>4}  {stored.verdict.value:8}  "
              f"{stored.first_seen_at.date().isoformat():10}  {stored.times_seen:>4}  "
              f"{alert:10}  {stored.job.title} @ {stored.job.company}")


# ------------------------------------------------------------------ modes

def run_live(args: argparse.Namespace, settings: Settings, config: FilterConfig,
             repo: JobRepository) -> int:
    companies = load_companies()
    if args.company:
        wanted = {name.casefold() for name in args.company}
        companies = [c for c in companies if c.name.casefold() in wanted]
        if not companies:
            logger.error("No enabled company matches %s", args.company)
            return 1

    report = scrape_and_store(repo, settings, config, companies,
                              max_jobs_per_company=args.max_jobs)
    print_saved(repo, report.saved)
    if report.collect:
        print_collect_stats(report.collect)
    return 0 if report.ok else 1


def run_from_file(path: Path, config: FilterConfig, repo: JobRepository) -> int:
    if not path.exists():
        logger.error("File not found: %s", path)
        return 1
    jobs = load_jobs_from_file(path)
    run_id = repo.start_run("file")
    report = save_jobs(repo, jobs, config)
    repo.finish_run(run_id, ok=True, jobs_found=len(jobs), new_jobs=len(report.new_ids))
    print_saved(repo, report)
    logger.info("Imported %d jobs from %s: %d new, %d already stored (0 credits)",
                len(jobs), path, len(report.new_ids), len(report.updated_ids))
    return 0


def run_refilter(config: FilterConfig, repo: JobRepository) -> int:
    """Re-apply filters.toml to every stored job without scraping anything."""
    changed = 0
    for stored in repo.list_jobs():
        decision = evaluate_job(stored.job, config)
        if decision.verdict is not stored.verdict:
            repo.update_verdict(stored.id, decision)
            changed += 1
            print(f"  {stored.verdict.value} -> {decision.verdict.value}: "
                  f"{stored.job.title} @ {stored.job.company}")
    logger.info("Re-filtered stored jobs: %d verdicts changed (0 credits)", changed)
    return 0


# ------------------------------------------------------------------- main

def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 4: find jobs and store them in SQLite")
    parser.add_argument("--company", action="append", help="Only this company (repeatable)")
    parser.add_argument("--max-jobs", type=int, help="NEW detail pages per company")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--from-file", type=Path, help="Import saved jobs (0 credits)")
    mode.add_argument("--list", action="store_true", help="Show stored jobs and exit")
    mode.add_argument("--refilter", action="store_true",
                      help="Re-apply config/filters.toml to stored jobs (0 credits)")
    parser.add_argument("--limit", type=int, default=30, help="Rows shown by --list")
    args = parser.parse_args()

    offline = bool(args.from_file or args.list or args.refilter)
    try:
        config = load_filter_config()
        settings = None if offline else get_settings()
        db_path = resolve_database_path() if settings is None else settings.database_path
    except ConfigError as exc:
        print(f"CONFIG ERROR: {exc}", file=sys.stderr)
        return 1

    setup_logging(settings.log_level if settings else "INFO")

    try:
        conn = connect(db_path)
    except DatabaseError as exc:
        logger.error("%s", exc)
        return 1

    try:
        repo = JobRepository(conn)
        if args.list:
            print_job_list(repo, args.limit)
            code = 0
        elif args.refilter:
            code = run_refilter(config, repo)
        elif args.from_file:
            code = run_from_file(args.from_file, config, repo)
        else:
            assert settings is not None
            code = run_live(args, settings, config, repo)
        print_database_summary(repo, db_path)
        return code
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
