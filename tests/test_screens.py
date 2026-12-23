from config.filters import load_filter_config
from database.repository import job_key
from extraction.job_extractor import ListingEntry
from pipeline.screens import ALREADY_STORED, SkipKnownJobs, filter_screen

CONFIG = load_filter_config()


def entry(title="Software Engineer", url="https://jobs.lever.co/acme/1", location="Pune"):
    return ListingEntry(title=title, location=location, url=url)


def test_filter_screen_returns_the_failed_check():
    screen = filter_screen(CONFIG)
    assert screen(entry()) is None
    assert screen(entry(title="Senior Software Engineer")) == "seniority"
    assert screen(entry(location="Singapore")) == "location"


def test_known_jobs_are_skipped_before_any_other_check():
    known = {job_key("https://jobs.lever.co/acme/1")}
    screen = SkipKnownJobs(known, filter_screen(CONFIG))
    assert screen(entry(url="https://jobs.lever.co/acme/1/?utm_source=x")) == ALREADY_STORED
    assert screen.seen_keys == [job_key("https://jobs.lever.co/acme/1")]


def test_unknown_jobs_go_to_the_next_screen():
    screen = SkipKnownJobs(set(), filter_screen(CONFIG))
    assert screen(entry(url="https://a.com/2")) is None
    assert screen(entry(url="https://a.com/3", title="Sales Engineer")) == "role"
    assert screen.seen_keys == []
