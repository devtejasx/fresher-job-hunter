import logging
from datetime import datetime, timedelta

import pytest
from apscheduler.schedulers.background import BackgroundScheduler

import scheduler.tasks as tasks
from config.schedule_settings import ScheduleSettings, get_schedule_settings
from config.settings import ConfigError
from scheduler.scheduler import build_scheduler, guarded
from scheduler.tasks import RunOptions
from utils.clock import IST

NOW = datetime(2026, 12, 6, 9, 0, tzinfo=IST)


# ---- schedule settings -----------------------------------------------------

@pytest.fixture
def env(monkeypatch, tmp_path):
    for name in ("RUN_EVERY_HOURS", "DIGEST_TIME", "RUN_ON_START"):
        monkeypatch.delenv(name, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("")

    def load(**values):
        for name, value in values.items():
            monkeypatch.setenv(name, value)
        return get_schedule_settings(env_file)

    return load


def test_schedule_defaults(env):
    assert env() == ScheduleSettings(24, 20, 0, True)


def test_custom_schedule(env):
    assert env(RUN_EVERY_HOURS="12", DIGEST_TIME="8:30", RUN_ON_START="false") == \
        ScheduleSettings(12, 8, 30, False)


@pytest.mark.parametrize("name, value", [
    ("RUN_EVERY_HOURS", "0"), ("RUN_EVERY_HOURS", "six"), ("DIGEST_TIME", "25:00"),
    ("DIGEST_TIME", "8pm"), ("RUN_ON_START", "maybe"),
])
def test_bad_schedule_values(env, name, value):
    with pytest.raises(ConfigError, match=name):
        env(**{name: value})


# ---- the scheduler ---------------------------------------------------------

def test_jobs_and_their_timing():
    sched = build_scheduler(ScheduleSettings(6, 20, 0, True), RunOptions(),
                            scheduler_class=BackgroundScheduler, now=NOW)
    jobs = {job.id: job for job in sched.get_jobs()}
    assert set(jobs) == {"openings", "find_jobs", "daily_digest"}
    assert jobs["openings"].trigger.interval == timedelta(hours=6)

    find = jobs["find_jobs"]
    assert find.trigger.interval == timedelta(hours=6)
    assert find.next_run_time == NOW                       # RUN_ON_START: search right away

    digest_at = jobs["daily_digest"].trigger.get_next_fire_time(None, NOW)
    assert (digest_at.hour, digest_at.minute) == (20, 0)   # 20:00 IST
    assert digest_at.utcoffset() == timedelta(hours=5, minutes=30)


def test_no_digest_job_when_email_is_off():
    sched = build_scheduler(ScheduleSettings(), RunOptions(send_email=False),
                            scheduler_class=BackgroundScheduler, now=NOW)
    assert [job.id for job in sched.get_jobs()] == ["openings", "find_jobs"]


def test_a_crashing_task_never_stops_the_scheduler(caplog):
    def explode():
        raise RuntimeError("boom")

    with caplog.at_level(logging.ERROR):
        guarded("find_jobs", explode)()                    # must not raise
    assert "keeps running" in caplog.text


# ---- task composition ------------------------------------------------------

def test_alerts_are_sent_even_if_scraping_failed(monkeypatch):
    calls = []
    monkeypatch.setattr(tasks, "task_openings", lambda: calls.append("openings") or True)
    monkeypatch.setattr(tasks, "task_scrape", lambda opts: calls.append("scrape") or False)
    monkeypatch.setattr(tasks, "task_alerts", lambda opts: calls.append("alerts") or True)
    monkeypatch.setattr(tasks, "task_digest", lambda opts, force=False: calls.append("digest") or True)
    assert tasks.task_daily(RunOptions()) is False          # failure is still reported
    assert calls == ["openings", "scrape", "alerts", "digest"]


def test_no_email_means_scrape_only(monkeypatch):
    calls = []
    monkeypatch.setattr(tasks, "task_scrape", lambda opts: calls.append("scrape") or True)
    monkeypatch.setattr(tasks, "task_alerts", lambda opts: calls.append("alerts") or True)
    assert tasks.task_run(RunOptions(send_email=False)) is True
    assert calls == ["scrape"]
