import requests

from scraper.robots import RobotsChecker

ROBOTS = """
User-agent: *
Disallow: /private/
Crawl-delay: 2
"""


def fake_fetch(status, body="", calls=None):
    def fetch(url):
        if calls is not None:
            calls.append(url)
        return status, body
    return fetch


def test_rules_are_followed_and_cached():
    calls = []
    checker = RobotsChecker(fetch=fake_fetch(200, ROBOTS, calls))
    assert checker.is_allowed("https://site.com/jobs/1")
    assert not checker.is_allowed("https://site.com/private/x")
    assert checker.crawl_delay("https://site.com/jobs/1") == 2.0
    assert calls == ["https://site.com/robots.txt"]  # downloaded only once


def test_missing_robots_txt_allows_everything():
    assert RobotsChecker(fetch=fake_fetch(404)).is_allowed("https://site.com/any")


def test_forbidden_robots_txt_blocks_everything():
    assert not RobotsChecker(fetch=fake_fetch(403)).is_allowed("https://site.com/any")


def test_network_error_blocks_the_site_for_this_run():
    def broken(url):
        raise requests.ConnectionError("offline")
    assert not RobotsChecker(fetch=broken).is_allowed("https://site.com/any")
