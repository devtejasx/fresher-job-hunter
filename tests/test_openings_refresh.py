"""Collecting openings: the web client, the three board types, and the daily refresh."""

import json
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import requests

from config.settings import ConfigError
from openings.boards import load_boards
from openings.collectors import Board, list_ashby, list_greenhouse, list_lever, describe_ashby, describe_greenhouse
from openings.facts import facts_version
from openings.http_client import FetchError, PageNotFoundError, PoliteClient
from openings.models import load_snapshot, opening_id, save_snapshot
from openings.refresh import refresh
from openings.text_cache import TextCache, load_cache, save_cache
from tests.fakes import AllowAllRobots, FakeClock

NOW = datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc)
GROWW = Board("greenhouse", "groww", "Groww")
MEESHO = Board("lever", "meesho", "Meesho")
SARVAM = Board("ashby", "sarvam", "Sarvam")


# ---- the web client --------------------------------------------------------

def answer(status=200, data=None, text="", headers=None):
    def parse():
        if data is None:
            raise ValueError("not JSON")
        return data
    return SimpleNamespace(status_code=status, text=text, headers=headers or {}, json=parse)


class FakeSession:
    """Gives queued answers; an exception in the queue is raised."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.urls = []

    def get(self, url, timeout=None, headers=None):
        self.urls.append(url)
        item = self.answers.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def client_for(session, robots=None):
    clock = FakeClock()
    return PoliteClient(session=session, robots=robots or AllowAllRobots(),
                        sleep=clock.sleep, clock=clock.time, gap_seconds=0.5), clock


def test_requests_to_one_site_are_spaced_out():
    client, clock = client_for(FakeSession(answer(data=1), answer(data=2), answer(data=3)))
    client.get_json("https://a.com/1")
    client.get_json("https://b.com/1")               # another site: no waiting
    client.get_json("https://a.com/2")
    assert clock.sleeps == [0.5]


def test_crawl_delay_from_robots_is_respected():
    class SlowRobots(AllowAllRobots):
        def crawl_delay(self, url):
            return 2.0

    client, clock = client_for(FakeSession(answer(data=1), answer(data=2)), SlowRobots())
    client.get_json("https://a.com/1")
    client.get_json("https://a.com/2")
    assert clock.sleeps == [2.0]


def test_robots_disallow_means_no_request():
    class NoRobots(AllowAllRobots):
        def is_allowed(self, url):
            return False

    session = FakeSession(answer(data=1))
    client, _ = client_for(session, NoRobots())
    with pytest.raises(FetchError, match="robots"):
        client.get_json("https://a.com/1")
    assert session.urls == []


def test_throttling_and_dropped_connections_are_retried():
    client, _ = client_for(FakeSession(answer(429, headers={"Retry-After": "7"}),
                                       requests.ConnectionError("reset"), answer(data={"ok": 1})))
    assert client.get_json("https://a.com/1") == {"ok": 1}


def test_failure_is_an_error_never_an_empty_answer():
    client, _ = client_for(FakeSession(*[answer(503)] * 4))
    with pytest.raises(FetchError, match="503"):
        client.get_json("https://a.com/1")
    client, _ = client_for(FakeSession(answer(404)))
    with pytest.raises(PageNotFoundError):
        client.get_json("https://a.com/gone")


# ---- board types -------------------------------------------------------------

class Pages:
    """Stands in for PoliteClient: url -> JSON data, page text or an error."""

    def __init__(self, pages):
        self.pages = dict(pages)
        self.asked = []

    def _page(self, url):
        self.asked.append(url)
        page = self.pages[url]
        if isinstance(page, Exception):
            raise page
        return page

    get_json = get_text = _page


GH = "https://boards-api.greenhouse.io/v1/boards/groww/jobs"


def gh_job(id_, title="Software Engineer", place="Bengaluru, India", updated="1"):
    return {"id": id_, "title": title, "location": {"name": place}, "updated_at": updated,
            "absolute_url": f"https://job-boards.greenhouse.io/groww/jobs/{id_}",
            "first_published": "2026-12-20T10:00:00-05:00"}


def gh_text(text="0-2 years. Python."):
    return {"content": f"&lt;p&gt;{text}&lt;/p&gt;", "offices": []}


def test_greenhouse_board():
    pages = Pages({GH: {"jobs": [gh_job(1)]}, f"{GH}/1": gh_text("0-2 years &amp;amp; Python")})
    job = list_greenhouse(pages, GROWW)[0]
    assert (job.company, job.title, job.description) == ("Groww", "Software Engineer", None)
    assert job.posted == date(2026, 12, 20)
    assert describe_greenhouse(pages, job).description == "0-2 years & Python"


def test_lever_board_sends_the_text_at_once():
    pages = Pages({"https://api.lever.co/v0/postings/meesho?mode=json": [{
        "text": "SDE I", "hostedUrl": "https://jobs.lever.co/meesho/1", "country": "IN",
        "categories": {"location": "Bangalore", "commitment": "Full-time"},
        "workplaceType": "on-site", "createdAt": 1795675777902,
        "description": "<div>Build things</div>",
        "lists": [{"text": "You need", "content": "<li>0-1 years</li>"}], "additional": "",
    }]})
    job = list_lever(pages, MEESHO)[0]
    assert job.locations == ("Bangalore", "India") and job.workplace == "onsite"
    assert job.description == "Build things\nYou need\n0-1 years"


def ashby_page(jobs, indexing=True):
    data = {"organization": {"name": "Sarvam", "allowJobPostIndexing": indexing},
            "jobBoard": {"jobPostings": jobs}}
    return f"<script>window.__appData = {json.dumps(data)};\n</script>"


def test_ashby_board():
    url = "https://jobs.ashbyhq.com/sarvam"
    details = {"@type": "JobPosting", "description": "<p>0-1 years</p>", "datePosted": "2026-12-03",
               "jobLocation": [{"address": {"addressCountry": "India"}}]}
    pages = Pages({
        url: ashby_page([{"id": "x1", "title": "AI Intern", "locationName": "HQ",
                          "employmentType": "Intern", "secondaryLocations": []}]),
        f"{url}/x1": f'<script type="application/ld+json">{json.dumps(details)}</script>',
    })
    job = describe_ashby(pages, list_ashby(pages, SARVAM)[0])
    assert job.description == "0-1 years" and "India" in job.locations
    assert (job.employment, job.posted) == ("Intern", date(2026, 12, 3))


def test_ashby_company_that_does_not_want_indexing_is_skipped():
    pages = Pages({"https://jobs.ashbyhq.com/sarvam": ashby_page([], indexing=False)})
    with pytest.raises(FetchError, match="does not allow"):
        list_ashby(pages, SARVAM)


# ---- the refresh -------------------------------------------------------------

def test_first_refresh_reads_only_software_jobs_in_india():
    pages = Pages({
        GH: {"jobs": [gh_job(1), gh_job(2, title="Sales Manager"), gh_job(3, place="London")]},
        f"{GH}/1": gh_text(),
    })
    snapshot, report = refresh([GROWW], None, pages, TextCache(), now=NOW)
    assert [o.title for o in snapshot.openings] == ["Software Engineer"]
    assert pages.asked == [GH, f"{GH}/1"]                    # only one job text was needed
    assert (len(report.new), report.texts_read, report.boards_read) == (1, 1, 1)
    assert snapshot.boards["greenhouse:groww"].openings == 1


def first_snapshot(cache=None):
    pages = Pages({GH: {"jobs": [gh_job(1), gh_job(2, title="Data Engineer")]},
                   f"{GH}/1": gh_text(), f"{GH}/2": gh_text("3+ years. SQL.")})
    return refresh([GROWW], None, pages, cache if cache is not None else TextCache(), now=NOW)[0]


def test_next_day_reads_only_new_and_edited_jobs():
    old = first_snapshot()
    pages = Pages({
        GH: {"jobs": [gh_job(1), gh_job(2, title="Data Engineer", updated="2"), gh_job(4, title="SDE 1")]},
        f"{GH}/2": gh_text("1+ years. SQL."), f"{GH}/4": gh_text(),
    })
    new, report = refresh([GROWW], old, pages, TextCache(), now=NOW + timedelta(days=1))
    assert pages.asked == [GH, f"{GH}/2", f"{GH}/4"]          # job 1 did not change
    by_title = {o.title: o for o in new.openings}
    assert by_title["Data Engineer"].min_years == 1           # the edit was noticed
    assert by_title["Data Engineer"].first_seen == NOW.date()  # but it is not "new"
    assert [o.title for o in report.new] == ["SDE 1"]
    assert by_title["SDE 1"].first_seen == NOW.date() + timedelta(days=1)


def test_closed_jobs_disappear():
    old = first_snapshot()
    pages = Pages({GH: {"jobs": [gh_job(1)]}})
    new, report = refresh([GROWW], old, pages, TextCache(), now=NOW + timedelta(days=1))
    assert [o.title for o in new.openings] == ["Software Engineer"] and report.gone == 1


def test_unreadable_board_keeps_its_openings_for_a_few_days():
    old = first_snapshot()
    broken = Pages({GH: FetchError("could not read (HTTP 503)")})
    soon, report = refresh([GROWW], old, broken, TextCache(), now=NOW + timedelta(days=2))
    assert len(soon.openings) == 2 and report.boards_failed == {"Groww": "could not read (HTTP 503)"}
    late, _ = refresh([GROWW], soon, broken, TextCache(), now=NOW + timedelta(days=9))
    assert late.openings == []


def test_a_board_with_unexpected_data_does_not_stop_the_others():
    pages = Pages({GH: {"jobs": [{"no": "title"}]},
                   "https://api.lever.co/v0/postings/meesho?mode=json": []})
    _, report = refresh([GROWW, MEESHO], None, pages, TextCache(), now=NOW)
    assert "unexpected data" in report.boards_failed["Groww"] and report.boards_read == 1


def test_changed_rules_use_the_saved_texts():
    cache = TextCache()
    old = first_snapshot(cache)
    outdated = old.model_copy(update={"facts_version": "0-old"})
    pages = Pages({GH: {"jobs": [gh_job(1), gh_job(2, title="Data Engineer")]}})  # no job pages
    new, report = refresh([GROWW], outdated, pages, cache, now=NOW)
    assert len(new.openings) == 2 and report.texts_read == 0
    assert new.facts_version == facts_version()


def test_the_same_job_posted_twice_is_shown_once():
    pages = Pages({GH: {"jobs": [gh_job(1), gh_job(9)]}, f"{GH}/1": gh_text(), f"{GH}/9": gh_text()})
    snapshot, _ = refresh([GROWW], None, pages, TextCache(), now=NOW)
    assert len(snapshot.openings) == 1


def test_jobs_from_the_firecrawl_pipeline_are_added():
    extra = replace(list_greenhouse(Pages({GH: {"jobs": [gh_job(5)]}}), GROWW)[0],
                    source="firecrawl", company="ACME", url="https://acme.com/jobs/5",
                    description="Freshers can apply")
    snapshot, _ = refresh([], None, Pages({}), TextCache(), now=NOW, extra_jobs=[extra])
    assert snapshot.openings[0].board == "firecrawl:ACME"


# ---- files -------------------------------------------------------------------

def test_snapshot_file_round_trip(tmp_path):
    path = tmp_path / "web" / "openings.json"
    snapshot = first_snapshot()
    save_snapshot(snapshot, path)
    again = load_snapshot(path)
    assert {o.id for o in again.openings} == {o.id for o in snapshot.openings}
    assert again.openings[0] in snapshot.openings
    assert len(path.read_text(encoding="utf-8").splitlines()) < 25   # one line per opening


def test_missing_or_damaged_snapshot_is_not_a_crash(tmp_path):
    assert load_snapshot(tmp_path / "none.json") is None
    (tmp_path / "bad.json").write_text("{half a file")
    assert load_snapshot(tmp_path / "bad.json") is None


def test_text_cache_round_trip(tmp_path):
    job = replace(list_greenhouse(Pages({GH: {"jobs": [gh_job(1)]}}), GROWW)[0], description="₹ text")
    cache = TextCache({opening_id(job.url): job})
    save_cache(cache, tmp_path / "texts.json.gz")
    again = load_cache(tmp_path / "texts.json.gz")
    assert again.get(opening_id(job.url), job.changed) == job
    assert again.get(opening_id(job.url), "edited") is None
    (tmp_path / "bad.gz").write_bytes(b"nonsense")
    assert len(load_cache(tmp_path / "bad.gz")) == 0


# ---- config/boards.toml --------------------------------------------------------

def test_the_real_boards_file_is_valid():
    boards = load_boards()
    assert len(boards) > 200 and len({b.key for b in boards}) == len(boards)


@pytest.mark.parametrize("text, message", [
    ("[workday]\na = 'A'", "unknown board type"),
    ("[lever]\nmeesho = 5", "needs a company name"),
    ("[lever]\n'a b/c' = 'A'", "not a valid board name"),
    ("[lever", "not valid TOML"),
])
def test_mistakes_in_the_boards_file_are_explained(tmp_path, text, message):
    path = tmp_path / "boards.toml"
    path.write_text(text)
    with pytest.raises(ConfigError, match=message):
        load_boards(path)
