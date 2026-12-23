from datetime import datetime, timedelta, timezone

import pytest

from config.email_settings import EmailSettings
from database.db import connect
from database.repository import JobRepository
from extraction.models import JobPosting
from filters.job_filter import FilterDecision, Finding, Verdict
from notifications.alerts import send_daily_digest, send_new_job_alerts
from notifications.email_sender import EmailError, build_message
from notifications.templates import render_alert, render_digest
from tests.fakes import RecordingSender

T0 = datetime(2026, 12, 6, 3, 30, tzinfo=timezone.utc)   # 09:00 IST
SETTINGS = EmailSettings(sender="me@gmail.com", recipient="me@gmail.com",
                         app_password="abcdefghijklmnop")


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def repo(clock):
    conn = connect(":memory:")
    yield JobRepository(conn, clock=clock)
    conn.close()


def add(repo, n, verdict=Verdict.ELIGIBLE, title="Software Engineer", seen=T0, **fields):
    job = JobPosting(title=title, company="ACME", location="Pune",
                     apply_url=f"https://jobs.lever.co/acme/{n}",
                     source_url=f"https://jobs.lever.co/acme/{n}", discovered_at=seen, **fields)
    decision = FilterDecision(verdict, (Finding("experience", True, "mentions 'fresher'"),),
                              matched_skills=("python",))
    return repo.save_all([(job, decision)]).new_ids[0]


def html_of(message):
    return message.get_body(("html",)).get_content()


# ---- templates -----------------------------------------------------------

def test_alert_email_content(repo):
    add(repo, 1, experience_text="0-1 years", summary="Build APIs.")
    add(repo, 2, title="Backend Developer")
    email = render_alert(repo.pending_alerts())
    assert email.subject == "[Fresher Jobs] 2 new jobs: Software Engineer @ ACME and 1 more"
    assert "https://jobs.lever.co/acme/1" in email.text and "0-1 years" in email.text
    assert "+ experience: mentions 'fresher'" in email.text
    assert 'href="https://jobs.lever.co/acme/2"' in email.html


def test_web_text_cannot_inject_html_or_headers(repo):
    add(repo, 1, title="<script>alert(1)</script>\nBcc: attacker@evil.com")
    email = render_alert(repo.pending_alerts())
    assert "<script>" not in email.html and "&lt;script&gt;" in email.html
    assert "\n" not in email.subject
    message = build_message(email, SETTINGS, T0)       # would raise on a bad header
    assert message["Bcc"] is None


def test_empty_digest_warns_when_nothing_ran():
    counts = {"total": 0, "eligible": 0, "unknown": 0}
    stats = {"runs": 0, "failed": 0, "credits": 0, "new_jobs": 0}
    email = render_digest([], T0 - timedelta(days=1), T0, counts, stats)
    assert email.subject == "[Fresher Jobs] Daily digest 06 Dec 2026: no new jobs"
    assert "is the scheduler running?" in email.text


# ---- new-job alerts ------------------------------------------------------

def test_nothing_to_alert(repo):
    sender = RecordingSender()
    result = send_new_job_alerts(repo, sender, SETTINGS)
    assert not result.sent and sender.messages == []


def test_alert_is_sent_once_per_job(repo):
    add(repo, 1)
    add(repo, 2, verdict=Verdict.UNKNOWN)
    add(repo, 3, verdict=Verdict.REJECTED)
    sender = RecordingSender()
    result = send_new_job_alerts(repo, sender, SETTINGS)
    assert result.sent and result.job_count == 1           # only "eligible" by default
    assert not send_new_job_alerts(repo, sender, SETTINGS).sent   # already alerted
    assert len(sender.messages) == 1
    assert repo.last_notification_at("alert") == T0


def test_unknown_jobs_can_be_alerted_too(repo):
    add(repo, 1)
    add(repo, 2, verdict=Verdict.UNKNOWN)
    settings = EmailSettings(**{**SETTINGS.__dict__, "alert_verdicts": ("eligible", "unknown")})
    assert send_new_job_alerts(repo, RecordingSender(), settings).job_count == 2


def test_failed_send_leaves_jobs_waiting(repo):
    add(repo, 1)
    with pytest.raises(EmailError):
        send_new_job_alerts(repo, RecordingSender(error=EmailError("offline")), SETTINGS)
    assert len(repo.pending_alerts()) == 1
    assert repo.last_notification_at("alert") is None


def test_dry_run_does_not_mark_jobs(repo):
    add(repo, 1)
    send_new_job_alerts(repo, RecordingSender(), SETTINGS, record=False)
    assert len(repo.pending_alerts()) == 1


def test_big_batches_are_split(repo):
    for n in range(3):
        add(repo, n)
    settings = EmailSettings(**{**SETTINGS.__dict__, "max_jobs_per_email": 2})
    first = send_new_job_alerts(repo, RecordingSender(), settings)
    assert (first.job_count, first.remaining) == (2, 1)
    assert send_new_job_alerts(repo, RecordingSender(), settings).job_count == 1


# ---- daily digest --------------------------------------------------------

def test_digest_lists_new_eligible_and_unknown_jobs(repo):
    add(repo, 1, seen=T0 - timedelta(hours=2))
    add(repo, 2, verdict=Verdict.UNKNOWN, title="Backend Developer", seen=T0 - timedelta(hours=1))
    add(repo, 3, verdict=Verdict.REJECTED, seen=T0)
    add(repo, 4, seen=T0 - timedelta(days=3))              # older than the first period
    sender = RecordingSender()
    result = send_daily_digest(repo, sender, SETTINGS)
    assert result.sent and result.job_count == 2
    html = html_of(sender.messages[0])
    assert "Open to freshers: 1" in html and "experience not stated" in html


def test_second_digest_on_the_same_day_is_refused_unless_forced(repo, clock):
    sender = RecordingSender()
    assert send_daily_digest(repo, sender, SETTINGS).sent
    clock.now = T0 + timedelta(hours=2)
    refused = send_daily_digest(repo, sender, SETTINGS)
    assert not refused.sent and "--force" in refused.note
    assert send_daily_digest(repo, sender, SETTINGS, force=True).sent


def test_next_digest_starts_where_the_last_one_ended(repo, clock):
    add(repo, 1, seen=T0 - timedelta(hours=1))
    send_daily_digest(repo, RecordingSender(), SETTINGS)
    clock.now = T0 + timedelta(days=1)
    add(repo, 2, seen=T0 + timedelta(hours=5))
    result = send_daily_digest(repo, RecordingSender(), SETTINGS)
    assert result.job_count == 1                           # job 1 is not repeated


def test_empty_digest_can_be_switched_off(repo):
    settings = EmailSettings(**{**SETTINGS.__dict__, "digest_when_empty": False})
    sender = RecordingSender()
    assert not send_daily_digest(repo, sender, settings).sent
    assert sender.messages == []
