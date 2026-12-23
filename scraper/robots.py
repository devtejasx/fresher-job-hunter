"""Check a website's robots.txt before we ask Firecrawl to read a page.

robots.txt is a public file (e.g. https://jobs.lever.co/robots.txt) where a
website states which pages automated tools may visit. Respecting it is both
polite and part of using websites responsibly.

Python ships a parser for it (``urllib.robotparser``); this module adds:
  * downloading with a timeout and a clear User-Agent,
  * a cache, so each site's robots.txt is downloaded once per run,
  * conservative handling of errors (see ``_load_parser``).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests

logger = logging.getLogger(__name__)

# Firecrawl fetches the page for us, so we check the rules that apply to it.
# Sites rarely name it, so in practice the generic "User-agent: *" rules apply.
ROBOTS_USER_AGENT = "FirecrawlAgent"
HTTP_USER_AGENT = "fresher-job-hunter/0.2 (personal job-alert tool)"

# A function that downloads a URL and returns (status_code, body_text).
# Tests pass in a fake one so they never touch the network.
Fetcher = Callable[[str], tuple[int, str]]


def _default_fetch(url: str, timeout: float = 15.0) -> tuple[int, str]:
    response = requests.get(url, timeout=timeout, headers={"User-Agent": HTTP_USER_AGENT})
    return response.status_code, response.text


class RobotsChecker:
    """Answers "may we fetch this URL?" using each site's robots.txt."""

    def __init__(self, fetch: Fetcher | None = None, user_agent: str = ROBOTS_USER_AGENT):
        self._fetch = fetch or _default_fetch
        self._user_agent = user_agent
        self._cache: dict[str, RobotFileParser] = {}

    def is_allowed(self, url: str) -> bool:
        """Return True if robots.txt permits fetching ``url``."""
        return self._parser_for(url).can_fetch(self._user_agent, url)

    def crawl_delay(self, url: str) -> float | None:
        """Return the site's requested Crawl-delay in seconds, if it set one."""
        delay = self._parser_for(url).crawl_delay(self._user_agent)
        return float(delay) if delay is not None else None

    def _parser_for(self, url: str) -> RobotFileParser:
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._cache:
            self._cache[origin] = self._load_parser(origin)
        return self._cache[origin]

    def _load_parser(self, origin: str) -> RobotFileParser:
        """Download and parse ``<origin>/robots.txt``.

        Rules (the same ones Python's own RobotFileParser.read() uses for 4xx):
          * 200            -> follow the file's rules
          * 401 / 403      -> the site denies robots access: treat as "disallow all"
          * other 4xx      -> no robots.txt exists: everything is allowed
          * 5xx / network  -> we cannot know the rules: skip the site this run
        """
        robots_url = f"{origin}/robots.txt"
        parser = RobotFileParser(robots_url)
        try:
            status, body = self._fetch(robots_url)
        except requests.RequestException as exc:
            logger.warning("Could not download %s (%s); skipping this site", robots_url, exc)
            parser.disallow_all = True
            return parser

        if status == 200:
            parser.parse(body.splitlines())
        elif status in (401, 403):
            logger.warning("%s answered %s; treating the site as off-limits", robots_url, status)
            parser.disallow_all = True
        elif 400 <= status < 500:
            parser.allow_all = True
        else:
            logger.warning("%s answered %s; skipping this site for now", robots_url, status)
            parser.disallow_all = True
        return parser
