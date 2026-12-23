import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from config.filters import load_filter_config
from database.db import SCHEMA_VERSION, DatabaseError, connect, from_db_time, to_db_time
from database.repository import JobRepository, job_key
from extraction.models import JobPosting
from filters.job_filter import FilterDecision, Finding, Verdict, evaluate_job

CONFIG = load_filter_config()
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


class Clock:
    """A clock the test moves by hand."""

    def __init__(self, now=T0):
        self.now = now

    def __call__(self):
        return self.now


def job(url="https://jobs.lever.co/acme/1", **fields) -> JobPosting:
    base = {"title": "Software Engineer", "company": "ACME", "location": "Bengaluru",
            "apply_url": url, "source_url": url, "discovered_at": T0}
    base.update(fields)
    return JobPosting(**base)


def decision(verdict: Verdict) -> FilterDecision:
    return FilterDecision(verdict, (Finding("experience", verdict is not Verdict.REJECTED, "x"),))


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def repo(clock):
    conn = connect(":memory:")
    yield JobRepository(conn, clock=clock)
    conn.close()


# ---- schema -------------------------------------------------------------

def test_new_database_gets_tables_and_version(tmp_path):
    path = tmp_path / "sub" / "jobs.db"          # parent folder is created too
    conn = connect(path)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"jobs", "runs"} <= tables
    assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    conn.close()
    connect(path).close()                        # opening again is safe


def test_database_from_a_newer_program_is_refused(tmp_path):
    path = tmp_path / "jobs.db"
    raw = sqlite3.connect(path)
    raw.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    raw.close()
    with pytest.raises(DatabaseError, match="only knows"):
        connect(path)


def test_a_file_that_is_not_a_database_is_refused(tmp_path):
    path = tmp_path / "jobs.db"
    path.write_text("this is not sqlite " * 100)
    with pytest.raises(DatabaseError):
        connect(path)


def test_times_are_stored_as_utc_text():
    ist = timezone(timedelta(hours=5, minutes=30))
    text = to_db_time(datetime(2026, 12, 1, 14, 30, tzinfo=ist))
    assert text == "2026-12-01T09:00:00+00:00"
    assert from_db_time(text) == T0


# ---- saving and duplicates ---------------------------------------------

def test_first_save_is_new(repo):
    report = repo.save_all([(job(), decision(Verdict.ELIGIBLE))])
    assert len(report.new_ids) == 1 and report.updated_ids == []
    stored = repo.get(report.new_ids[0])
    assert stored.job.title == "Software Engineer"
    assert stored.first_seen_at == T0 and stored.times_seen == 1
    assert stored.alert_sent_at is None


def test_same_job_with_different_url_spelling_is_a_duplicate(repo, clock):
    first = repo.save_all([(job("https://jobs.lever.co/acme/1"), decision(Verdict.UNKNOWN))])
    clock.now = T0 + timedelta(days=1)
    second = repo.save_all([(job("HTTPS://Jobs.Lever.co/acme/1/?utm_source=x#apply",
                                 discovered_at=clock.now), decision(Verdict.UNKNOWN))])
    assert second.new_ids == [] and second.updated_ids == first.new_ids
    stored = repo.get(first.new_ids[0])
    assert repo.counts()["total"] == 1
    assert stored.times_seen == 2
    assert stored.first_seen_at == T0                    # first sighting is kept
    assert stored.last_seen_at == T0 + timedelta(days=1)


def test_duplicates_inside_one_batch_are_stored_once(repo):
    report = repo.save_all([(job(), decision(Verdict.ELIGIBLE)),
                            (job(), decision(Verdict.ELIGIBLE))])
    assert len(report.new_ids) == 1 and len(report.updated_ids) == 1


class BrokenDecision:
    """Looks like a FilterDecision, but its verdict breaks the table's CHECK rule."""

    verdict = SimpleNamespace(value="bogus")
    matched_skills = ()

    def explain(self):
        return []


def test_a_failed_batch_saves_nothing(repo):
    bad = BrokenDecision()
    with pytest.raises(sqlite3.IntegrityError):
        repo.save_all([(job("https://a.com/1"), decision(Verdict.ELIGIBLE)),
                       (job("https://a.com/2"), bad)])
    assert repo.counts()["total"] == 0                   # the first job was rolled back


def test_text_from_web_pages_cannot_break_sql(repo):
    nasty = "Robert'); DROP TABLE jobs;--"
    report = repo.save_all([(job(title=nasty), decision(Verdict.REJECTED))])
    assert repo.get(report.new_ids[0]).job.title == nasty
    assert repo.counts()["total"] == 1


def test_known_keys_and_is_known_use_normalized_urls(repo):
    repo.save_all([(job("https://jobs.lever.co/acme/1/"), decision(Verdict.REJECTED))])
    assert repo.known_keys() == {job_key("https://jobs.lever.co/acme/1")}
    assert repo.is_known("https://JOBS.lever.co/acme/1?utm_campaign=z")
    assert not repo.is_known("https://jobs.lever.co/acme/2")


def test_touch_records_that_a_job_is_still_listed(repo, clock):
    repo.save_all([(job(), decision(Verdict.ELIGIBLE))])
    clock.now = T0 + timedelta(hours=6)
    assert repo.touch([job_key(job().source_url)] * 2) == 1   # repeats count once
    stored = repo.list_jobs()[0]
    assert stored.times_seen == 2 and stored.last_seen_at == clock.now


# ---- alerts --------------------------------------------------------------

def test_pending_alerts_and_mark_alerted(repo, clock):
    repo.save_all([(job("https://a.com/1"), decision(Verdict.ELIGIBLE)),
                   (job("https://a.com/2"), decision(Verdict.UNKNOWN)),
                   (job("https://a.com/3"), decision(Verdict.REJECTED))])
    pending = repo.pending_alerts()
    assert [s.job.source_url for s in pending] == ["https://a.com/1"]
    both = repo.pending_alerts([Verdict.ELIGIBLE, Verdict.UNKNOWN])
    assert len(both) == 2

    clock.now = T0 + timedelta(hours=1)
    assert repo.mark_alerted([pending[0].id]) == 1
    assert repo.pending_alerts() == []
    assert repo.get(pending[0].id).alert_sent_at == clock.now
    assert repo.mark_alerted([pending[0].id]) == 0       # first send time is kept


def test_seeing_an_alerted_job_again_does_not_alert_again(repo):
    ids = repo.save_all([(job(), decision(Verdict.ELIGIBLE))]).new_ids
    repo.mark_alerted(ids)
    repo.save_all([(job(), decision(Verdict.ELIGIBLE))])
    assert repo.pending_alerts() == []


def test_a_job_that_becomes_eligible_is_alerted(repo):
    ids = repo.save_all([(job(), decision(Verdict.REJECTED))]).new_ids
    assert repo.pending_alerts() == []
    repo.update_verdict(ids[0], evaluate_job(job(experience_text="0-1 years"), CONFIG))
    assert [s.id for s in repo.pending_alerts()] == ids


def test_first_seen_since_for_the_daily_digest(repo):
    repo.save_all([(job("https://a.com/old", discovered_at=T0 - timedelta(days=2)),
                    decision(Verdict.ELIGIBLE)),
                   (job("https://a.com/new"), decision(Verdict.ELIGIBLE))])
    recent = repo.first_seen_since(T0 - timedelta(days=1))
    assert [s.job.source_url for s in recent] == ["https://a.com/new"]


# ---- runs ----------------------------------------------------------------

def test_runs_are_recorded(repo, clock):
    run_id = repo.start_run("live")
    clock.now = T0 + timedelta(minutes=3)
    repo.finish_run(run_id, ok=True, companies_checked=6, jobs_found=2, new_jobs=1,
                    credits_used=12)
    row = repo.last_runs(1)[0]
    assert (row["status"], row["new_jobs"], row["credits_used"]) == ("ok", 1, 12)
    assert row["finished_at"] == to_db_time(clock.now)


def test_phase4_database_is_upgraded_without_losing_jobs(tmp_path):
    from database.db import MIGRATIONS

    path = tmp_path / "jobs.db"
    old = sqlite3.connect(path)                      # build a version-1 file by hand
    old.executescript(MIGRATIONS[1] + "PRAGMA user_version = 1;")
    old.execute("INSERT INTO jobs (url_key, company, title, apply_url, source_url, verdict, "
                "job_json, first_seen_at, last_seen_at) VALUES "
                "('k', 'ACME', 'SDE', 'https://a.com', 'https://a.com', 'eligible', '{}', 't', 't')")
    old.commit()
    old.close()

    conn = connect(path)                             # upgrades to the current version
    assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM notifications").fetchone()[0] == 0
    conn.close()
