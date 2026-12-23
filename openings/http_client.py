"""A small, polite web client for reading public job boards.

Rules it always follows:

* robots.txt is checked before every page; a disallowed page is never read.
* Requests to one site are spaced out. If robots.txt asks for a Crawl-delay
  (Lever asks for 1 second), we wait at least that long.
* Temporary problems (429 "slow down", 5xx, dropped connection) are retried
  after a pause.

The most important rule is about failure. "The site refused to answer" and
"the site has no jobs" are different things. A request that keeps failing
raises ``FetchError``; it never comes back as an empty answer. (Greenhouse
throttled our very first fast scan, and treating that as "no jobs" would have
silently dropped a third of the companies.)
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

import requests

from scraper.robots import RobotsChecker

logger = logging.getLogger(__name__)

ROBOTS_NAME = "fresher-job-hunter"   # the name we look for in robots.txt
USER_AGENT = f"{ROBOTS_NAME}/0.3 (job openings for freshers; reads public job boards)"
DEFAULT_GAP_SECONDS = 0.3
TIMEOUT_SECONDS = 30
MAX_WAIT_SECONDS = 60


class FetchError(Exception):
    """A page could not be read. This does NOT mean the board is empty."""


class PageNotFoundError(FetchError):
    """The page does not exist (404/410): the board was renamed or closed."""


class PoliteClient:
    """Reads pages one site at a time, slowly and with retries.

    It is safe to use from several threads: requests to the SAME site wait for
    each other, requests to different sites do not.
    """

    def __init__(
        self,
        *,
        session: requests.Session | None = None,
        robots: RobotsChecker | None = None,
        gap_seconds: float = DEFAULT_GAP_SECONDS,
        attempts: int = 4,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._session = session or requests.Session()
        self._robots = robots or RobotsChecker(user_agent=ROBOTS_NAME)
        self._gap = gap_seconds
        self._attempts = attempts
        self._sleep = sleep
        self._clock = clock
        self._guard = threading.Lock()
        self._site_locks: dict[str, threading.Lock] = {}
        self._next_allowed: dict[str, float] = {}
        self.requests_made = 0

    # ------------------------------------------------------------- public

    def get_json(self, url: str) -> Any:
        """Read a page and parse it as JSON."""
        response = self._get(url)
        try:
            return response.json()
        except ValueError:
            raise FetchError(f"{url} did not return valid JSON") from None

    def get_text(self, url: str) -> str:
        return self._get(url).text

    # ----------------------------------------------------------- internals

    def _wait_turn(self, url: str) -> None:
        """Wait until this site may be asked again, then reserve the next slot."""
        site = urlparse(url).netloc
        with self._guard:
            lock = self._site_locks.setdefault(site, threading.Lock())
        with lock:
            pause = self._next_allowed.get(site, 0.0) - self._clock()
            if pause > 0:
                self._sleep(pause)
            gap = max(self._gap, self._robots.crawl_delay(url) or 0.0)
            self._next_allowed[site] = self._clock() + gap

    def _get(self, url: str) -> requests.Response:
        if not self._robots.is_allowed(url):
            raise FetchError(f"robots.txt does not allow {url}")
        problem = "unknown problem"
        for attempt in range(1, self._attempts + 1):
            self._wait_turn(url)
            wait = 4.0 * attempt
            try:
                self.requests_made += 1
                response = self._session.get(
                    url, timeout=TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT}
                )
            except requests.RequestException as exc:
                problem = type(exc).__name__
            else:
                if response.status_code == 200:
                    return response
                if response.status_code in (404, 410):
                    raise PageNotFoundError(f"{url} does not exist ({response.status_code})")
                problem = f"HTTP {response.status_code}"
                if response.status_code != 429 and response.status_code < 500:
                    break  # 401/403 etc.: asking again will not help
                retry_after = response.headers.get("Retry-After", "")
                if retry_after.isdigit():
                    wait = min(float(retry_after), MAX_WAIT_SECONDS)
            if attempt < self._attempts:
                logger.info("%s: %s, trying again in %.0fs", url, problem, wait)
                self._sleep(wait)
        raise FetchError(f"could not read {url} ({problem})")
