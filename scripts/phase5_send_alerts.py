"""Phase 5 runner: email new-job alerts and the daily digest.

Run from the project root::

    # Preview only: saves the email to data/outbox/ (no password, nothing sent)
    python -m scripts.phase5_send_alerts --dry-run
    python -m scripts.phase5_send_alerts --digest --dry-run

    # Real emails (needs GMAIL_ADDRESS + GMAIL_APP_PASSWORD in .env)
    python -m scripts.phase5_send_alerts --test-email     # check your settings
    python -m scripts.phase5_send_alerts                  # alert for new jobs
    python -m scripts.phase5_send_alerts --digest         # daily summary

Uses no Firecrawl credits: it only reads the database filled by Phase 4.
"""

from __future__ import annotations

import argparse
import logging
import sys

from config.email_settings import get_email_settings
from config.settings import ConfigError, resolve_database_path
from database.db import DatabaseError, connect, utc_now
from database.repository import JobRepository
from notifications.alerts import NotifyResult, send_daily_digest, send_new_job_alerts
from notifications.email_sender import EmailError, OutboxSender, SmtpSender, build_message
from notifications.templates import render_test
from utils.logging_setup import setup_logging

logger = logging.getLogger("phase5")


def report(result: NotifyResult, what: str, recipient: str, dry_run: bool) -> None:
    if not result.sent:
        print(f"No {what} sent: {result.note}.")
        return
    verb = "Preview saved for" if dry_run else f"Sent to {recipient}:"
    print(f"{verb} {what} - {result.subject}")
    if result.remaining:
        print(f"{result.remaining} more jobs are waiting; run again to send them.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 5: email job alerts")
    kind = parser.add_mutually_exclusive_group()
    kind.add_argument("--test-email", action="store_true", help="Send a test email")
    kind.add_argument("--digest", action="store_true", help="Send the daily digest")
    parser.add_argument("--dry-run", action="store_true",
                        help="Save the email to data/outbox/ instead of sending it")
    parser.add_argument("--force", action="store_true",
                        help="Send a digest even if one was sent in the last 20 hours")
    args = parser.parse_args()

    try:
        settings = get_email_settings(require_credentials=not args.dry_run)
        db_path = resolve_database_path()
    except ConfigError as exc:
        print(f"CONFIG ERROR: {exc}", file=sys.stderr)
        return 1
    setup_logging("INFO")

    outbox = OutboxSender() if args.dry_run else None
    try:
        sender = outbox or SmtpSender(settings)
        if args.test_email:
            rendered = render_test(utc_now())
            sender.send(build_message(rendered, settings, utc_now()))
            report(NotifyResult(True, subject=rendered.subject), "test email",
                   settings.recipient, args.dry_run)
        else:
            conn = connect(db_path)
            try:
                repo = JobRepository(conn)
                if args.digest:
                    result = send_daily_digest(repo, sender, settings, record=not args.dry_run,
                                               force=args.force)
                    report(result, "daily digest", settings.recipient, args.dry_run)
                else:
                    result = send_new_job_alerts(repo, sender, settings, record=not args.dry_run)
                    report(result, "job alert", settings.recipient, args.dry_run)
            finally:
                conn.close()
    except (EmailError, DatabaseError) as exc:
        logger.error("%s", exc)
        return 1

    if outbox and outbox.saved:
        print(f"Open the preview in your browser:  start {outbox.saved[-1].with_suffix('.html')}")
        print("(Dry run: nothing was sent and no job was marked as alerted.)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
