"""Phase 1 smoke test: prove that Python can talk to Firecrawl with your key.

Run it from the project root (the folder that contains ``main.py``)::

    python -m scripts.phase1_scrape_test
    python -m scripts.phase1_scrape_test https://www.firecrawl.dev

It scrapes ONE public page (1 Firecrawl credit) and prints the page title,
status code and the first part of the page as Markdown.
"""

from __future__ import annotations

import argparse
import logging
import sys
from urllib.parse import urlparse

from firecrawl import (
    Firecrawl,
    FirecrawlError,
    PaymentRequiredError,
    RateLimitError,
    UnauthorizedError,
    WebsiteNotSupportedError,
)

from config.settings import ConfigError, get_settings

DEFAULT_URL = "https://example.com"
PREVIEW_CHARS = 500
SCRAPE_TIMEOUT_MS = 30_000  # Firecrawl expects milliseconds

logger = logging.getLogger("phase1")


def is_valid_http_url(url: str) -> bool:
    """Return True only for absolute http:// or https:// URLs with a host."""
    parsed = urlparse(url)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def scrape_page(client: Firecrawl, url: str) -> None:
    """Scrape one page and print a short, readable summary of the result."""
    logger.info("Scraping %s ...", url)
    doc = client.scrape(
        url,
        formats=["markdown"],      # we only need clean text for now
        only_main_content=True,    # drop navbars, footers, cookie banners
        timeout=SCRAPE_TIMEOUT_MS,
    )

    meta = doc.metadata
    markdown = doc.markdown or ""

    print()
    print("=" * 60)
    print("SCRAPE SUCCESSFUL")
    print("=" * 60)
    print(f"Title       : {meta.title if meta else 'n/a'}")
    print(f"Source URL  : {meta.source_url if meta else url}")
    print(f"Status code : {meta.status_code if meta else 'n/a'}")
    print(f"Credits used: {meta.credits_used if meta else 'n/a'}")
    print(f"Markdown    : {len(markdown)} characters")
    print("-" * 60)
    print(markdown[:PREVIEW_CHARS])
    if len(markdown) > PREVIEW_CHARS:
        print("... (truncated)")
    print("=" * 60)


def main() -> int:
    """Entry point. Returns a process exit code (0 = success, 1 = failure)."""
    parser = argparse.ArgumentParser(description="Phase 1 Firecrawl scrape test")
    parser.add_argument("url", nargs="?", default=DEFAULT_URL, help="Page to scrape")
    args = parser.parse_args()

    try:
        settings = get_settings()
    except ConfigError as exc:
        # No logging setup yet at this point, so print straight to stderr.
        print(f"CONFIG ERROR: {exc}", file=sys.stderr)
        return 1

    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    )
    logger.info("Loaded Firecrawl key %s", settings.masked_firecrawl_key)

    if not is_valid_http_url(args.url):
        logger.error("Not a valid http(s) URL: %r", args.url)
        return 1

    client = Firecrawl(api_key=settings.firecrawl_api_key)

    # Most specific errors first; FirecrawlError is the parent of all of them.
    try:
        scrape_page(client, args.url)
    except UnauthorizedError:
        logger.error("Firecrawl rejected the API key. Re-copy it into .env.")
        return 1
    except PaymentRequiredError:
        logger.error("Out of Firecrawl credits. Check https://www.firecrawl.dev/app")
        return 1
    except RateLimitError:
        logger.error("Rate limited by Firecrawl. Wait a minute and try again.")
        return 1
    except WebsiteNotSupportedError as exc:
        logger.error("Firecrawl will not scrape this site: %s", exc)
        return 1
    except FirecrawlError as exc:
        logger.error("Firecrawl error: %s", exc)
        return 1
    except Exception:  # network down, DNS failure, etc. - log the full traceback
        logger.exception("Unexpected error while scraping %s", args.url)
        return 1

    logger.info("Phase 1 test passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
