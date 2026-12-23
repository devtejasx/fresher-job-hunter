"""The ONLY module that talks to Firecrawl.

Every Firecrawl call in the project goes through ``FirecrawlService``, which adds
four safety rules on top of the SDK:

1. robots.txt check  - never ask for a page the site disallows.
2. Rate limiting      - wait between requests (and honour a site's Crawl-delay).
3. Credit budget      - stop before spending more than MAX_CREDITS_PER_RUN.
4. Plain return types - the rest of the code gets simple dataclasses, not SDK
                        objects, so a future SDK change only affects this file.

Retries for temporary network errors are already done inside the SDK
(``max_retries`` / ``backoff_factor``), so we do not add a second retry loop.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from firecrawl import Firecrawl
from pydantic import BaseModel

from config.settings import Settings
from scraper.robots import RobotsChecker

logger = logging.getLogger(__name__)

# Credit prices from https://docs.firecrawl.dev (checked 2026-12-06):
#   scrape = 1 credit, JSON extraction adds 4  -> 5 per page
#   search = 2 credits per 10 results
JSON_SCRAPE_CREDITS = 5
SEARCH_CREDITS_PER_10 = 2

SCRAPE_TIMEOUT_MS = 90_000  # AI extraction on a long page can take a while


class BudgetExceededError(Exception):
    """Raised when the next request would go over the per-run credit budget."""


class RobotsDisallowedError(Exception):
    """Raised when robots.txt does not allow fetching a URL."""


@dataclass(frozen=True)
class ScrapeResult:
    """What one AI-extraction scrape returns."""

    url: str                          # the final URL Firecrawl actually loaded
    data: dict[str, Any] | None       # extracted JSON, or None if extraction failed
    markdown: str                     # the page as clean text
    links: list[str] = field(default_factory=list)  # every link found on the page
    credits_used: int = 0


@dataclass(frozen=True)
class SearchHit:
    """One web search result."""

    url: str
    title: str
    description: str


class FirecrawlService:
    """A polite, budget-aware wrapper around the Firecrawl SDK."""

    def __init__(
        self,
        settings: Settings,
        client: Firecrawl | None = None,
        robots: RobotsChecker | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        # client/robots/sleep/clock can be replaced by fakes in unit tests.
        self._client = client or Firecrawl(api_key=settings.firecrawl_api_key)
        self._robots = robots or RobotsChecker()
        self._sleep = sleep
        self._clock = clock
        self._delay = settings.request_delay_seconds
        self._budget = settings.max_credits_per_run
        self._credits_used = 0
        self._last_request_at: float | None = None

    @property
    def credits_used(self) -> int:
        """Credits spent so far in this run."""
        return self._credits_used

    @property
    def credits_remaining(self) -> int:
        """Credits left in this run's budget."""
        return max(self._budget - self._credits_used, 0)

    # ------------------------------------------------------------------ public

    def scrape_json(
        self,
        url: str,
        schema: type[BaseModel],
        prompt: str,
        wait_for_ms: int | None = None,
        main_content_only: bool = True,
        exclude_tags: list[str] | None = None,
    ) -> ScrapeResult:
        """Load ``url`` and let Firecrawl's AI fill in ``schema``.

        We also request ``markdown`` and ``links`` - they cost nothing extra and
        let us double-check the AI's answer against the real page.

        ``main_content_only`` lets Firecrawl guess the "main" part of the page.
        That guess is wrong on some job pages (it keeps the application form and
        drops the description), so detail pages turn it off and remove the noisy
        parts themselves with ``exclude_tags`` (HTML tags such as "form").

        Raises:
            RobotsDisallowedError: robots.txt forbids this URL.
            BudgetExceededError: not enough credits left in this run.
            firecrawl.FirecrawlError (and subclasses): the API call failed.
        """
        if not self._robots.is_allowed(url):
            raise RobotsDisallowedError(f"robots.txt disallows {url}")
        self._reserve(JSON_SCRAPE_CREDITS)
        self._wait_turn(self._robots.crawl_delay(url))

        logger.info("Firecrawl scrape (AI extraction): %s", url)
        doc = self._client.scrape(
            url,
            formats=["markdown", "links", {"type": "json", "schema": schema, "prompt": prompt}],
            only_main_content=main_content_only,
            exclude_tags=exclude_tags,
            wait_for=wait_for_ms,
            timeout=SCRAPE_TIMEOUT_MS,
        )
        meta = doc.metadata
        credits = (meta.credits_used if meta and meta.credits_used is not None
                   else JSON_SCRAPE_CREDITS)
        self._credits_used += credits
        if doc.warning:
            logger.warning("Firecrawl warning for %s: %s", url, doc.warning)
        if meta and meta.status_code and meta.status_code >= 400:
            logger.warning("%s returned HTTP %s", url, meta.status_code)

        data = doc.json if isinstance(doc.json, dict) else None
        return ScrapeResult(
            url=(meta.source_url if meta and meta.source_url else url),
            data=data,
            markdown=doc.markdown or "",
            links=list(doc.links or []),
            credits_used=credits,
        )

    def search(self, query: str, limit: int = 5) -> list[SearchHit]:
        """Run a web search through Firecrawl and return the web results."""
        if not 1 <= limit <= 20:
            raise ValueError("limit must be between 1 and 20")
        cost = SEARCH_CREDITS_PER_10 * math.ceil(limit / 10)
        self._reserve(cost)
        self._wait_turn(None)

        logger.info("Firecrawl search: %r (limit %d)", query, limit)
        results = self._client.search(query, limit=limit)
        self._credits_used += cost

        hits: list[SearchHit] = []
        for item in results.web or []:
            url = getattr(item, "url", None)
            if url:
                hits.append(SearchHit(
                    url=url,
                    title=getattr(item, "title", None) or "",
                    description=getattr(item, "description", None) or "",
                ))
        return hits

    # ----------------------------------------------------------------- helpers

    def _reserve(self, estimated_credits: int) -> None:
        """Refuse a request that could push us over the credit budget."""
        if self._credits_used + estimated_credits > self._budget:
            raise BudgetExceededError(
                f"Credit budget reached: used {self._credits_used} of "
                f"{self._budget}, next request needs ~{estimated_credits}. "
                "Raise MAX_CREDITS_PER_RUN in .env if you really want more."
            )

    def _wait_turn(self, site_crawl_delay: float | None) -> None:
        """Sleep until enough time has passed since the previous request."""
        delay = max(self._delay, site_crawl_delay or 0.0)
        if self._last_request_at is not None:
            remaining = delay - (self._clock() - self._last_request_at)
            if remaining > 0:
                logger.debug("Waiting %.1fs before the next request", remaining)
                self._sleep(remaining)
        self._last_request_at = self._clock()
