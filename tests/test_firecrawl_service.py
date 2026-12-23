import pytest

from extraction.schemas import ListingPage
from scraper.firecrawl_service import (
    BudgetExceededError,
    FirecrawlService,
    RobotsDisallowedError,
)
from tests.fakes import AllowAllRobots, FakeClock, FakeFirecrawl, fake_document, make_settings


def make_service(client, robots=None, **settings):
    clock = FakeClock()
    service = FirecrawlService(make_settings(**settings), client=client,
                               robots=robots or AllowAllRobots(),
                               sleep=clock.sleep, clock=clock.time)
    return service, clock


def test_scrape_returns_plain_result_and_counts_credits():
    client = FakeFirecrawl([fake_document({"jobs": []}, links=["https://x.com/a"], credits=5)])
    service, _ = make_service(client)
    result = service.scrape_json("https://x.com", ListingPage, "prompt")
    assert result.data == {"jobs": []}
    assert result.links == ["https://x.com/a"]
    assert service.credits_used == 5


def test_requests_are_spaced_out():
    client = FakeFirecrawl([fake_document(), fake_document()])
    service, clock = make_service(client, request_delay_seconds=3.0)
    service.scrape_json("https://x.com/1", ListingPage, "p")
    service.scrape_json("https://x.com/2", ListingPage, "p")
    assert clock.sleeps == [3.0]


def test_budget_stops_before_overspending():
    client = FakeFirecrawl([fake_document(), fake_document()])
    service, _ = make_service(client, max_credits_per_run=8)
    service.scrape_json("https://x.com/1", ListingPage, "p")      # 5 of 8 used
    with pytest.raises(BudgetExceededError):
        service.scrape_json("https://x.com/2", ListingPage, "p")  # would be 10
    assert client.scrape_calls == ["https://x.com/1"]


def test_robots_disallow_means_no_request():
    class DenyRobots(AllowAllRobots):
        def is_allowed(self, url):
            return False

    client = FakeFirecrawl([fake_document()])
    service, _ = make_service(client, robots=DenyRobots())
    with pytest.raises(RobotsDisallowedError):
        service.scrape_json("https://x.com", ListingPage, "p")
    assert client.scrape_calls == []
    assert service.credits_used == 0
