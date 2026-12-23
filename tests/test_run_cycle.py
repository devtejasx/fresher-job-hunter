"""The whole scrape -> filter -> store cycle, with a fake Firecrawl (no credits)."""

import pytest
from firecrawl import UnauthorizedError

from config.companies import Company
from config.filters import load_filter_config
from database.db import connect
from database.repository import JobRepository
from filters.job_filter import Verdict
from pipeline.run import scrape_and_store
from scraper.firecrawl_service import FirecrawlService
from tests.fakes import AllowAllRobots, FakeClock, FakeFirecrawl, fake_document, make_settings

CONFIG = load_filter_config()
LISTING = "https://jobs.lever.co/acme"
SDE_URL = "https://jobs.lever.co/acme/1"
SENIOR_URL = "https://jobs.lever.co/acme/2"
COMPANY = Company(name="ACME", careers_url=LISTING)


def listing_doc():
    return fake_document(
        json_data={"jobs": [
            {"title": "Software Engineer - New Grad", "location": "Pune, India", "url": SDE_URL},
            {"title": "Senior Software Engineer", "location": "Pune, India", "url": SENIOR_URL},
        ]},
        links=[SDE_URL, SENIOR_URL], url=LISTING)


def detail_doc():
    return fake_document(
        json_data={"title": "Software Engineer - New Grad", "location": "Pune, India",
                   "experience_required": "0-1 years", "min_experience_years": 0,
                   "max_experience_years": 1, "skills": ["Python", "SQL"]},
        links=[f"{SDE_URL}/apply"], markdown="Job description", url=SDE_URL)


def service_for(client, settings):
    clock = FakeClock()
    return FirecrawlService(settings, client=client, robots=AllowAllRobots(),
                            sleep=clock.sleep, clock=clock.time)


@pytest.fixture
def repo():
    conn = connect(":memory:")
    yield JobRepository(conn)
    conn.close()


def test_first_run_opens_new_jobs_and_second_run_skips_them(repo):
    settings = make_settings(max_credits_per_run=50)

    first_client = FakeFirecrawl([listing_doc(), detail_doc()])
    first = scrape_and_store(repo, settings, CONFIG, [COMPANY],
                             service=service_for(first_client, settings))
    assert first.ok and len(first.saved.new_ids) == 1
    assert first_client.scrape_calls == [LISTING, SDE_URL]       # senior job never opened
    stored = repo.get(first.saved.new_ids[0])
    assert stored.verdict is Verdict.ELIGIBLE
    assert stored.matched_skills == ("python", "sql")

    second_client = FakeFirecrawl([listing_doc()])               # only the listing this time
    second = scrape_and_store(repo, settings, CONFIG, [COMPANY],
                              service=service_for(second_client, settings))
    assert second.ok and second.saved.new_ids == []
    assert second.skipped_known == 1 and second_client.scrape_calls == [LISTING]
    assert second.credits_used == 5                              # listing page only
    assert repo.get(first.saved.new_ids[0]).times_seen == 2

    runs = repo.last_runs(2)
    assert [r["status"] for r in runs] == ["ok", "ok"]
    assert [r["new_jobs"] for r in runs] == [0, 1]


class BrokenKeyFirecrawl(FakeFirecrawl):
    def scrape(self, url, **kwargs):
        raise UnauthorizedError("Unauthorized: Invalid token", status_code=401)


def test_bad_api_key_is_recorded_as_a_failed_run(repo):
    settings = make_settings()
    report = scrape_and_store(repo, settings, CONFIG, [COMPANY],
                              service=service_for(BrokenKeyFirecrawl(), settings))
    assert not report.ok and report.error == "UnauthorizedError"
    run = repo.last_runs(1)[0]
    assert (run["status"], run["error"]) == ("failed", "UnauthorizedError")


class OfflineFirecrawl(FakeFirecrawl):
    def scrape(self, url, **kwargs):
        raise ConnectionError("no internet")


def test_every_company_failing_counts_as_a_failed_run(repo):
    settings = make_settings()
    report = scrape_and_store(repo, settings, CONFIG, [COMPANY],
                              service=service_for(OfflineFirecrawl(), settings))
    assert not report.ok
    assert repo.last_runs(1)[0]["error"] == "all companies failed"
