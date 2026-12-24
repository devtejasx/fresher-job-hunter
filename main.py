"""Job Hunter: the one command you run day to day.

The website:

    python main.py openings    refresh the list of openings (free, no credits)
    python main.py web         open the website on this computer
    python main.py world       build the list of companies all over the world again
                               (once or twice a year; --fresh asks Wikidata again)

Your own email alerts:

    python main.py run         find new jobs, store them, email alerts
    python main.py daily       openings + run + daily digest (for Task Scheduler)
    python main.py schedule    keep running: refresh and search every N hours
    python main.py alerts      only email jobs that are waiting for an alert
    python main.py digest      only send the daily digest
    python main.py status      what is in the database, recent runs and emails

Common options:
    --dry-run      save emails to data/outbox/ instead of sending them
    --no-email     find and store jobs only
    --company X    only this company (repeatable)
    --max-jobs N   NEW job pages to open per company

Exit code 0 = everything worked, 1 = something failed (see the log).
"""

from __future__ import annotations

import argparse
import logging
import os
import sys

from dotenv import load_dotenv

from config.schedule_settings import get_schedule_settings
from config.settings import PROJECT_ROOT, VALID_LOG_LEVELS, ConfigError, resolve_database_path
from database.db import DatabaseError
from notifications.templates import ist
from openings.models import load_snapshot
from scheduler.scheduler import run_forever
from scheduler.tasks import (
    RunOptions,
    open_repository,
    task_alerts,
    task_daily,
    task_digest,
    task_openings,
    task_run,
)
from utils.logging_setup import setup_logging

logger = logging.getLogger("main")


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--dry-run", action="store_true",
                        help="save emails to data/outbox/ instead of sending them")
    common.add_argument("--no-email", action="store_true", help="do not send any email")
    common.add_argument("--company", action="append", default=[],
                        help="only this company (repeatable)")
    common.add_argument("--max-jobs", type=int, help="NEW job pages to open per company")

    parser = argparse.ArgumentParser(description="Find fresher SDE jobs and email alerts.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    commands.add_parser("run", parents=[common], help="find, store and alert new jobs")
    daily = commands.add_parser("daily", parents=[common], help="openings + run + daily digest")
    daily.add_argument("--force", action="store_true", help="send the digest even if one went out today")
    commands.add_parser("schedule", parents=[common], help="keep running on a timer")
    commands.add_parser("alerts", parents=[common], help="email jobs waiting for an alert")
    digest = commands.add_parser("digest", parents=[common], help="send the daily digest")
    digest.add_argument("--force", action="store_true", help="send even if one went out today")
    commands.add_parser("status", help="show what is stored")
    commands.add_parser("openings", help="refresh the website's openings (0 credits)")
    world = commands.add_parser("world", help="build the website's list of companies all over the world")
    world.add_argument("--fresh", action="store_true", help="ask Wikidata and Wikipedia again (12 minutes)")
    web = commands.add_parser("web", help="run the website on this computer")
    web.add_argument("--port", type=int, default=8000, help="default 8000")
    return parser


def show_status() -> bool:
    snapshot = load_snapshot()
    if snapshot:
        print(f"Website: {len(snapshot.openings)} openings, refreshed {ist(snapshot.refreshed_at)}")
        for board in snapshot.boards.values():
            if board.problem:
                print(f"  not read last time: {board.name} ({board.problem})")
    else:
        print("Website: no openings yet. Run: python main.py openings")
    print()
    with open_repository(resolve_database_path()) as repo:
        counts = repo.counts()
        print(f"Jobs stored: {counts['total']} ({counts['eligible']} eligible, "
              f"{counts['unknown']} unknown, {counts['rejected']} rejected)")
        pending = repo.pending_alerts()
        print(f"Waiting for an alert email: {len(pending)}")
        for stored in pending[:10]:
            print(f"  - {stored.job.title} @ {stored.job.company}")
        for kind in ("alert", "digest"):
            last = repo.last_notification_at(kind)
            print(f"Last {kind} email: {ist(last) if last else 'never'}")
        print("\nRecent runs:")
        runs = repo.last_runs(5)
        if not runs:
            print("  none yet")
        for row in runs:
            print(f"  #{row['id']} {row['started_at'][:16].replace('T', ' ')} UTC  "
                  f"{row['source']:4}  {row['status']:7}  new jobs {row['new_jobs']}, "
                  f"credits {row['credits_used']}"
                  + (f"  ({row['error']})" if row["error"] else ""))
    return True


def build_world(fresh: bool) -> bool:
    """Write web/data/world.sqlite, the "Company list" of the website."""
    from world import build, sources  # only this command needs them

    logger.info("Building the company list. The first time takes about 12 minutes, because "
                "Wikipedia wants us to go slowly.")
    try:
        found = sources.collect(ask_again=fresh)
        countries = sources.country_names(ask_again=fresh)
    except sources.SourceError as exc:
        logger.error("%s. The list on the website stays as it is.", exc)
        return False
    try:
        build.write(build.build(found), countries)
    except build.FileInUse as exc:
        logger.error("%s.", exc)
        return False
    logger.info("Saved in %s", build.WORLD_FILE)
    return True


def run_website(port: int) -> bool:
    """Serve the website at http://127.0.0.1:<port> until Ctrl+C."""
    import uvicorn  # only this command needs it

    print(f"Open http://127.0.0.1:{port} in your browser. Press Ctrl+C to stop.")
    uvicorn.run("web.app:app", host="127.0.0.1", port=port, log_level="warning")
    return True


def main(argv: list[str] | None = None) -> int:
    # Job titles contain signs (₹, –) that old Windows consoles cannot print.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)

    load_dotenv(PROJECT_ROOT / ".env")
    level = os.getenv("LOG_LEVEL", "INFO").strip().upper()
    setup_logging(level if level in VALID_LOG_LEVELS else "INFO")

    opts = RunOptions(
        dry_run=getattr(args, "dry_run", False),
        send_email=not getattr(args, "no_email", False),
        companies=tuple(getattr(args, "company", [])),
        max_jobs=getattr(args, "max_jobs", None),
    )
    if opts.dry_run and opts.send_email:
        logger.info("Dry run: emails are saved to data/outbox/ and NOT sent.")

    try:
        if args.command == "run":
            ok = task_run(opts)
        elif args.command == "daily":
            ok = task_daily(opts, force_digest=args.force)
        elif args.command == "alerts":
            ok = task_alerts(opts)
        elif args.command == "digest":
            ok = task_digest(opts, force=args.force)
        elif args.command == "status":
            ok = show_status()
        elif args.command == "openings":
            ok = task_openings()
        elif args.command == "world":
            ok = build_world(args.fresh)
        elif args.command == "web":
            ok = run_website(args.port)
        else:  # schedule
            run_forever(get_schedule_settings(), opts)
            ok = True
    except ConfigError as exc:
        logger.error("Configuration problem: %s", exc)
        return 1
    except DatabaseError as exc:
        logger.error("%s", exc)
        return 1
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
