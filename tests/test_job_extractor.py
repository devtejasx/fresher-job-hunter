from config.companies import Company
from extraction.job_extractor import ListingEntry, build_posting, choose_apply_url, parse_listing
from scraper.firecrawl_service import ScrapeResult

LISTING_URL = "https://jobs.lever.co/acme"


def listing_page(jobs, links):
    return ScrapeResult(url=LISTING_URL, data={"jobs": jobs}, markdown="", links=links)


def test_only_links_that_exist_on_the_page_are_kept():
    page = listing_page(
        jobs=[
            {"title": "SDE 1", "location": "Bengaluru", "url": "https://jobs.lever.co/acme/1"},
            {"title": "Invented", "location": None, "url": "https://jobs.lever.co/acme/999"},
            {"title": "No link", "location": None, "url": None},
        ],
        links=["https://jobs.lever.co/acme/1"],
    )
    entries = parse_listing(page)
    assert entries == [ListingEntry("SDE 1", "Bengaluru", "https://jobs.lever.co/acme/1")]


def test_relative_links_duplicates_and_self_links():
    page = listing_page(
        jobs=[
            {"title": "A", "url": "/acme/1"},
            {"title": "A again", "url": "https://jobs.lever.co/acme/1/?utm_source=x"},
            {"title": "Self", "url": LISTING_URL},
        ],
        links=["https://jobs.lever.co/acme/1", LISTING_URL],
    )
    assert [e.url for e in parse_listing(page)] == ["https://jobs.lever.co/acme/1"]


def test_missing_or_bad_data_gives_empty_list():
    assert parse_listing(ScrapeResult(url=LISTING_URL, data=None, markdown="")) == []
    assert parse_listing(ScrapeResult(url=LISTING_URL, data={"jobs": "oops"}, markdown="")) == []


def test_build_posting_uses_config_company_and_verified_apply_link():
    entry = ListingEntry("SDE 1", "Bengaluru", "https://jobs.lever.co/acme/1")
    page = ScrapeResult(
        url=entry.url,
        data={"title": "Software Engineer 1", "company": "ACME Inc (AI guess)",
              "experience_required": "0-1 years", "min_experience_years": 0,
              "max_experience_years": 1, "skills": ["Python"],
              "apply_url": "https://evil.example/phish"},
        markdown="Full description",
        links=["https://jobs.lever.co/acme/1/apply"],
    )
    job = build_posting(Company(name="ACME"), entry, page)
    assert job is not None
    assert job.company == "ACME"
    assert job.title == "Software Engineer 1"
    assert job.apply_url == entry.url  # unverifiable apply link replaced
    assert job.experience_text == "0-1 years"
    assert job.description == "Full description"


def test_apply_link_must_extend_the_job_url():
    entry = ListingEntry("SDE", None, "https://jobs.lever.co/acme/1")
    page = ScrapeResult(url=entry.url, data={}, markdown="",
                        links=["https://jobs.lever.co/acme/1/apply", "https://acme.com/careers"])
    assert choose_apply_url(entry, page, "https://jobs.lever.co/acme/1/apply") == \
        "https://jobs.lever.co/acme/1/apply"
    assert choose_apply_url(entry, page, "https://acme.com/careers") == entry.url  # generic page
    assert choose_apply_url(entry, page, None) == entry.url


def test_greenhouse_api_page_ignores_ai_apply_link_and_decodes_description():
    entry = ListingEntry("SDE", None, "https://job-boards.greenhouse.io/acme/jobs/7")
    page = ScrapeResult(
        url="https://boards-api.greenhouse.io/v1/boards/acme/jobs/7",
        data={"title": "SDE", "apply_url": "https://made-up.example/apply"},
        markdown='{"content":"&lt;p&gt;Freshers welcome&lt;/p&gt;"}',
        links=[],
    )
    job = build_posting(Company(name="ACME"), entry, page)
    assert job.apply_url == entry.url
    assert job.description == "Freshers welcome"
