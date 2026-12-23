"""Tasks and main.py, end to end, with a temporary database and a fake Gmail."""

import logging

import pytest

import main
import scheduler.tasks as tasks
from config.email_settings import EmailSettings
from config.settings import ConfigError
from database.db import connect
from database.repository import JobRepository
from extraction.models import JobPosting
from filters.job_filter import FilterDecision, Finding, Verdict
from notifications.email_sender import OutboxSender, SmtpSender
from scheduler.tasks import RunOptions, open_repository
from tests.fakes import FakeSmtpServer

REAL = EmailSettings(sender="me@gmail.com", recipient="me@gmail.com",
                     app_password="abcdefghijklmnop")


@pytest.fixture
def db(tmp_path):
    """A database file holding one eligible job."""
    path = tmp_path / "jobs.db"
    conn = connect(path)
    job = JobPosting(title="SDE Intern", company="ACME", location="Pune",
                     apply_url="https://jobs.lever.co/acme/1",
                     source_url="https://jobs.lever.co/acme/1")
    JobRepository(conn).save_all([(job, FilterDecision(Verdict.ELIGIBLE,
                                                       (Finding("experience", True, "intern"),)))])
    conn.close()
    return path


@pytest.fixture
def use_db(monkeypatch, db):
    monkeypatch.setattr(tasks, "resolve_database_path", lambda: db)
    return db


def pending(db):
    with open_repository(db) as repo:
        return len(repo.pending_alerts())


def test_alert_preview_saves_a_file_and_marks_nothing(monkeypatch, tmp_path, use_db):
    monkeypatch.setattr(tasks, "OutboxSender", lambda: OutboxSender(tmp_path / "outbox"))
    assert tasks.task_alerts(RunOptions(dry_run=True))
    assert len(list((tmp_path / "outbox").glob("*.html"))) == 1
    assert pending(use_db) == 1


def test_real_alert_is_sent_once(monkeypatch, use_db):
    server = FakeSmtpServer()
    monkeypatch.setattr(tasks, "get_email_settings", lambda require_credentials: REAL)
    monkeypatch.setattr(tasks, "SmtpSender",
                        lambda settings: SmtpSender(settings, smtp_ssl_factory=server.factory))
    assert tasks.task_alerts(RunOptions())
    assert tasks.task_alerts(RunOptions())                 # second run: nothing new
    assert len(server.sent) == 1 and pending(use_db) == 0
    assert "SDE Intern" in server.sent[0]["Subject"]


def test_missing_email_settings_fail_with_help(monkeypatch, caplog, use_db):
    def not_set(require_credentials):
        raise ConfigError("GMAIL_ADDRESS is not set in .env")

    monkeypatch.setattr(tasks, "get_email_settings", not_set)
    with caplog.at_level(logging.ERROR):
        assert tasks.task_alerts(RunOptions()) is False
    assert "--dry-run" in caplog.text


def test_status_command(monkeypatch, capsys, db):
    monkeypatch.setattr(main, "resolve_database_path", lambda: db)
    monkeypatch.setattr(main, "setup_logging", lambda level: None)
    assert main.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "Jobs stored: 1 (1 eligible" in out and "SDE Intern @ ACME" in out


def test_unknown_command_is_rejected():
    with pytest.raises(SystemExit):
        main.main(["fly"])


# ---- the website's refresh -------------------------------------------------

def test_openings_refresh_saves_the_list(monkeypatch, tmp_path, use_db):
    from openings.models import Snapshot, load_snapshot, save_snapshot
    from openings.refresh import RefreshReport
    from tests.test_openings_refresh import NOW, first_snapshot

    path = tmp_path / "openings.json"
    monkeypatch.setattr(tasks, "load_boards", lambda: ["a", "b"])
    monkeypatch.setattr(tasks, "load_cache", lambda: None)
    monkeypatch.setattr(tasks, "save_cache", lambda texts: None)
    monkeypatch.setattr(tasks, "load_snapshot", lambda: load_snapshot(path))
    monkeypatch.setattr(tasks, "save_snapshot", lambda snapshot: save_snapshot(snapshot, path))
    monkeypatch.setattr(tasks, "refresh",
                        lambda *a, **k: (first_snapshot(), RefreshReport(boards_read=2)))
    assert tasks.task_openings() and len(load_snapshot(path).openings) == 2

    # Most boards failing means our side is broken: the good list is kept.
    empty = Snapshot(facts_version="x", refreshed_at=NOW)
    monkeypatch.setattr(tasks, "refresh", lambda *a, **k: (empty, RefreshReport(boards_read=0)))
    assert tasks.task_openings() is False and len(load_snapshot(path).openings) == 2
