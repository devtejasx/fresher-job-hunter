"""Turn career pages into validated ``JobPosting`` objects.

Two steps, because that is how career sites are built:

1. LISTING page  (e.g. jobs.lever.co/cred) -> short rows: title, location, link
2. DETAIL page   (one job)                 -> full details: experience, skills...

Step 1 costs one AI scrape per company. Step 2 costs one AI scrape per job,
so the caller decides HOW MANY detail pages to open (credit budget).

Anti-hallucination rule: a link the AI extracted is only accepted if that exact
link really appears on the page (Firecrawl's ``links`` list). AI models
sometimes "invent" plausible URLs; this check throws those away.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from pydantic import ValidationError

from config.companies import Company
from extraction.ats import description_from_greenhouse_json, detail_fetch_url, is_greenhouse_api_url
from extraction.models import JobPosting
from extraction.schemas import DETAIL_PROMPT, LISTING_PROMPT, JobDetail, ListingPage
from scraper.firecrawl_service import FirecrawlService, ScrapeResult
from utils.urls import normalize_url, resolve_url

logger = logging.getLogger(__name__)

# On detail pages we read the whole page minus these parts. Application forms
# (name, email, a 240-country phone dropdown...) otherwise drown out the
# job description and confuse the AI.
DETAIL_EXCLUDE_TAGS = ["form", "nav", "header", "footer", "script", "style", "noscript"]


@dataclass(frozen=True)
class ListingEntry:
    """One job row found on a listing page, with a verified link."""

    title: str
    location: str | None
    url: str


def _page_link_set(page: ScrapeResult) -> set[str]:
    """Normalized versions of every link on the page, for quick lookups."""
    return {normalize_url(link) for link in page.links}


def verify_link(page: ScrapeResult, href: str | None, page_links: set[str]) -> str | None:
    """Resolve ``href`` against the page and keep it only if the page contains it.

    If Firecrawl returned no links at all (rare), we cannot verify, so we accept
    any absolute http(s) link rather than lose every job.
    """
    absolute = resolve_url(page.url, href)
    if absolute is None:
        return None
    if not page_links or normalize_url(absolute) in page_links:
        return absolute
    return None


def choose_apply_url(entry: ListingEntry, page: ScrapeResult, ai_apply_href: str | None) -> str:
    """Pick the link we will email you for applying.

    The job's own page (verified on the listing) is always a safe answer. The
    AI's "apply" link is only used when it exists on the page AND extends the
    job's own URL, e.g. Lever's ``.../<job-id>/apply``. Anything else (a
    generic "all jobs" page, another site) is ignored.
    """
    if is_greenhouse_api_url(page.url):
        # API JSON has no links to verify against.
        return entry.url
    candidate = verify_link(page, ai_apply_href, _page_link_set(page))
    if candidate and normalize_url(candidate).startswith(normalize_url(entry.url) + "/"):
        return candidate
    return entry.url


def parse_listing(page: ScrapeResult) -> list[ListingEntry]:
    """Validate the AI's listing answer and return entries with verified links."""
    if page.data is None:
        logger.warning("No structured data returned for listing %s", page.url)
        return []
    try:
        listing = ListingPage.model_validate(page.data)
    except ValidationError as exc:
        logger.warning("Listing data from %s did not match the schema: %s", page.url, exc)
        return []

    page_links = _page_link_set(page)
    listing_key = normalize_url(page.url)
    entries: list[ListingEntry] = []
    seen: set[str] = set()
    rejected = 0
    for item in listing.jobs:
        url = verify_link(page, item.url, page_links)
        title = item.title.strip()
        if url is None or not title:
            rejected += 1
            continue
        key = normalize_url(url)
        if key == listing_key or key in seen:  # self-links and duplicates
            continue
        seen.add(key)
        location = item.location.strip() if item.location and item.location.strip() else None
        entries.append(ListingEntry(title=title, location=location, url=url))

    if rejected:
        logger.info("Dropped %d listing rows with missing or unverifiable links", rejected)
    return entries


def build_posting(company: Company, entry: ListingEntry, page: ScrapeResult) -> JobPosting | None:
    """Combine listing info + detail-page AI output into a validated JobPosting."""
    if page.data is None:
        logger.warning("No structured data returned for job %s", entry.url)
        return None
    try:
        detail = JobDetail.model_validate(page.data)
    except ValidationError as exc:
        logger.warning("Job data from %s did not match the schema: %s", entry.url, exc)
        return None

    apply_url = choose_apply_url(entry, page, detail.apply_url)
    if is_greenhouse_api_url(page.url):
        # The "page" is API JSON, not a web page: decode the description from it.
        description = description_from_greenhouse_json(page.markdown) or (detail.summary or "")
    else:
        description = page.markdown
    try:
        return JobPosting(
            title=detail.title or entry.title,
            # The company name comes from OUR config, which we trust more than the AI.
            company=company.name,
            location=detail.location or entry.location,
            experience_text=detail.experience_required,
            min_experience_years=detail.min_experience_years,
            max_experience_years=detail.max_experience_years,
            employment_type=detail.employment_type,
            skills=detail.skills,
            academic_cutoff=detail.academic_cutoff,
            posted_date=detail.posted_date,
            application_deadline=detail.application_deadline,
            summary=detail.summary,
            description=description,
            apply_url=apply_url,
            source_url=entry.url,
        )
    except ValidationError as exc:
        logger.warning("Rejected job %s: %s", entry.url, exc)
        return None


class JobExtractor:
    """Runs the two extraction steps using a ``FirecrawlService``."""

    def __init__(self, service: FirecrawlService) -> None:
        self._service = service

    def extract_listing(self, company: Company, listing_url: str) -> list[ListingEntry]:
        """Step 1: read a careers listing page."""
        page = self._service.scrape_json(
            listing_url, ListingPage, LISTING_PROMPT, wait_for_ms=company.wait_for_ms
        )
        entries = parse_listing(page)
        logger.info("%s: %d openings found on %s", company.name, len(entries), listing_url)
        return entries

    def extract_job(self, company: Company, entry: ListingEntry) -> JobPosting | None:
        """Step 2: read one job's detail page."""
        page = self._service.scrape_json(
            detail_fetch_url(entry.url),  # same URL, except Greenhouse -> its API
            JobDetail,
            DETAIL_PROMPT,
            wait_for_ms=company.wait_for_ms,
            main_content_only=False,
            exclude_tags=DETAIL_EXCLUDE_TAGS,
        )
        return build_posting(company, entry, page)
