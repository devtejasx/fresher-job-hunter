"""Run the job search automatically with APScheduler.

Three timed jobs:

* **openings**: every RUN_EVERY_HOURS hours: refresh the website's list (free).
* **find_jobs**: every RUN_EVERY_HOURS hours: scrape, store, email alerts.
* **daily_digest**: every day at DIGEST_TIME (IST): the summary email.

Settings that keep it robust:

* one worker thread: the jobs never run at the same time;
* ``max_instances=1``: a slow run is never started twice;
* ``coalesce=True`` + ``misfire_grace_time``: if the laptop was asleep and
  three runs were missed, ONE catch-up run happens, not three;
* every task is wrapped so an error is logged and the scheduler keeps going.

The program only runs while your computer is on and this window is open.
For runs while the laptop is off, use GitHub Actions (see docs/DEPLOYMENT.md).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime

from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_EXECUTED, EVENT_SCHEDULER_STARTED
from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.base import BaseScheduler
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from config.schedule_settings import ScheduleSettings
from notifications.templates import ist
from scheduler.tasks import RunOptions, task_digest, task_openings, task_run
from utils.clock import IST

logger = logging.getLogger(__name__)

MISFIRE_GRACE_SECONDS = 3 * 60 * 60   # a run up to 3 hours late still happens


def guarded(name: str, task: Callable[[], bool]) -> Callable[[], None]:
    """Wrap a task so no error can ever stop the scheduler."""

    def job() -> None:
        try:
            if task():
                logger.info("%s finished OK", name)
            else:
                logger.warning("%s finished with problems (see the messages above)", name)
        except Exception:
            logger.exception("%s crashed; the scheduler keeps running", name)

    job.__name__ = name
    return job


def build_scheduler(
    schedule: ScheduleSettings,
    opts: RunOptions,
    *,
    scheduler_class: type[BaseScheduler] = BlockingScheduler,
    now: datetime | None = None,
) -> BaseScheduler:
    """Create (but do not start) the scheduler with its timed jobs."""
    scheduler = scheduler_class(
        timezone=IST,
        executors={"default": ThreadPoolExecutor(max_workers=1)},
        job_defaults={"coalesce": True, "max_instances": 1,
                      "misfire_grace_time": MISFIRE_GRACE_SECONDS},
    )
    extra = {"next_run_time": now or datetime.now(IST)} if schedule.run_on_start else {}
    scheduler.add_job(
        guarded("openings", task_openings),
        IntervalTrigger(hours=schedule.run_every_hours, timezone=IST),
        id="openings", name="Refresh the website's openings", **extra,
    )
    scheduler.add_job(
        guarded("find_jobs", lambda: task_run(opts)),
        IntervalTrigger(hours=schedule.run_every_hours, timezone=IST),
        id="find_jobs", name="Find, store and alert new jobs", **extra,
    )
    if opts.send_email:
        scheduler.add_job(
            guarded("daily_digest", lambda: task_digest(opts)),
            CronTrigger(hour=schedule.digest_hour, minute=schedule.digest_minute, timezone=IST),
            id="daily_digest", name="Daily digest email",
        )
    return scheduler


def log_next_runs(scheduler: BaseScheduler) -> None:
    """Log when each job runs next, so you know the scheduler is alive."""
    for job in scheduler.get_jobs():
        if job.next_run_time is not None:
            logger.info("Next '%s': %s", job.name, ist(job.next_run_time))


def run_forever(schedule: ScheduleSettings, opts: RunOptions) -> None:
    """Start the scheduler and block until Ctrl+C."""
    scheduler = build_scheduler(schedule, opts)
    scheduler.add_listener(lambda event: log_next_runs(scheduler),
                           EVENT_SCHEDULER_STARTED | EVENT_JOB_EXECUTED | EVENT_JOB_ERROR)
    digest = (f", digest daily at {schedule.digest_hour:02d}:{schedule.digest_minute:02d} IST"
              if opts.send_email else ", emails off")
    logger.info("Scheduler started: job search every %d hours%s%s. Press Ctrl+C to stop.",
                schedule.run_every_hours, digest,
                " (first search now)" if schedule.run_on_start else "")
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Scheduler stopped.")
