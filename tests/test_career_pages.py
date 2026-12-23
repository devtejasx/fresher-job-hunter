from discovery.career_pages import pick_listing_url
from scraper.firecrawl_service import SearchHit


def hit(url):
    return SearchHit(url=url, title="", description="")


def test_ats_board_beats_marketing_page_and_aggregators():
    hits = [
        hit("https://www.linkedin.com/company/acme/jobs"),
        hit("https://acme.com/careers"),
        hit("https://jobs.lever.co/acme"),
    ]
    assert pick_listing_url(hits) == "https://jobs.lever.co/acme"


def test_career_page_is_used_when_no_ats():
    assert pick_listing_url([hit("https://acme.com/about"), hit("https://acme.com/careers")]) \
        == "https://acme.com/careers"


def test_lookalike_domain_is_not_trusted():
    assert pick_listing_url([hit("https://notlever.co/acme")]) is None


def test_nothing_suitable_returns_none():
    assert pick_listing_url([hit("https://www.naukri.com/acme-jobs")]) is None
