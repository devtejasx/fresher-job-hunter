"""Small helpers for checking, resolving and normalizing URLs.

"Normalizing" means turning different spellings of the same link into one
canonical string, for example::

    HTTPS://Jobs.Lever.co/cred/123/?utm_source=linkedin#apply
    https://jobs.lever.co/cred/123

Both point at the same job. Phase 2 uses this to check that a link the AI
extracted really exists on the page; Phase 4 will use it to detect duplicates.
"""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

# Query parameters that only track where a click came from. They never change
# which job a URL points to, so we drop them.
TRACKING_PARAMS: frozenset[str] = frozenset(
    {
        "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
        "gh_src", "lever-source", "lever-origin", "source", "ref", "referrer",
        "fbclid", "gclid",
    }
)


def is_http_url(url: str) -> bool:
    """Return True only for absolute http:// or https:// URLs with a host."""
    parsed = urlparse(url.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def resolve_url(base_url: str, href: str | None) -> str | None:
    """Turn a possibly-relative link into an absolute http(s) URL.

    ``resolve_url("https://a.com/jobs/", "123")`` -> ``"https://a.com/jobs/123"``.
    Returns None for empty links and for non-web links like ``mailto:``.
    """
    if not href or not href.strip():
        return None
    absolute = urljoin(base_url, href.strip())
    return absolute if is_http_url(absolute) else None


def normalize_url(url: str) -> str:
    """Return a canonical form of ``url`` for comparisons and duplicate checks.

    Rules: lowercase scheme and host, drop default ports, drop the ``#fragment``,
    drop tracking parameters, sort the remaining query parameters, and remove a
    trailing slash from the path.
    """
    parsed = urlparse(url.strip())
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if parsed.port and not (
        (scheme == "http" and parsed.port == 80) or (scheme == "https" and parsed.port == 443)
    ):
        host = f"{host}:{parsed.port}"

    path = parsed.path.rstrip("/") or "/"
    query_pairs = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() not in TRACKING_PARAMS
    ]
    query = urlencode(sorted(query_pairs))
    return urlunparse((scheme, host, path, "", query, ""))
