"""Find a company's careers listing page.

If ``companies.toml`` gives a ``careers_url`` we simply use it (free, reliable).
Otherwise we use Firecrawl Search and pick the most job-board-like result.

Why prefer ATS hosts?  Greenhouse, Lever, Ashby, Workday etc. host the real,
up-to-date job lists. A company's marketing "Careers" page often only says
"see our openings" and links to one of these.
"""

from __future__ import annotations

import logging
from urllib.parse import urlparse

from config.companies import Company
from scraper.firecrawl_service import FirecrawlService, SearchHit

logger = logging.getLogger(__name__)

KNOWN_ATS_HOSTS: tuple[str, ...] = (
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "myworkdayjobs.com",
    "smartrecruiters.com",
    "workable.com",
    "keka.com",
    "darwinbox.in",
)
CAREER_WORDS: tuple[str, ...] = ("career", "careers", "jobs", "job", "openings", "join-us")

# Job aggregators list other companies' jobs and often restrict scraping in
# their terms, so we never pick them as a company's own careers page.
AGGREGATOR_HOSTS: tuple[str, ...] = (
    "linkedin.com", "naukri.com", "indeed.com", "glassdoor.com", "glassdoor.co.in",
    "instahyre.com", "wellfound.com", "foundit.in", "ambitionbox.com",
)


def build_search_query(company_name: str) -> str:
    """The search we run to find a company's careers page."""
    return f"{company_name} careers software engineer jobs India"


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def _host_matches(host: str, domains: tuple[str, ...]) -> bool:
    """True if ``host`` is one of ``domains`` or a subdomain of one.

    "jobs.lever.co" matches "lever.co"; "notlever.co" does not.
    """
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def score_hit(hit: SearchHit) -> int:
    """Higher score = more likely to be the company's real job list. 0 = reject."""
    host = _host(hit.url)
    if not host or _host_matches(host, AGGREGATOR_HOSTS):
        return 0
    if _host_matches(host, KNOWN_ATS_HOSTS):
        return 3
    path = urlparse(hit.url).path.lower()
    if any(word in host or word in path for word in CAREER_WORDS):
        return 2
    return 0


def pick_listing_url(hits: list[SearchHit]) -> str | None:
    """Choose the best search result, keeping search order to break ties."""
    best: SearchHit | None = None
    best_score = 0
    for hit in hits:
        score = score_hit(hit)
        if score > best_score:
            best, best_score = hit, score
    return best.url if best else None


def resolve_listing_url(company: Company, service: FirecrawlService) -> str | None:
    """Return the careers listing URL for ``company``, searching if needed."""
    if company.careers_url:
        return company.careers_url
    hits = service.search(build_search_query(company.name), limit=5)
    url = pick_listing_url(hits)
    if url:
        logger.info("%s: discovered careers page %s (add it to companies.toml)", company.name, url)
    else:
        logger.warning("%s: search found no careers page", company.name)
    return url
