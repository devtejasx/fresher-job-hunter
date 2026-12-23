"""Special handling for specific ATS (applicant tracking system) job boards.

Greenhouse
----------
Greenhouse's newer job pages (job-boards.greenhouse.io/<company>/jobs/<id>)
draw the job description with JavaScript after the page loads. In Firecrawl's
browser that step does not finish, so the page text contains only the
application form. (Checked 2026-12-06.)

Greenhouse also publishes the same job through its official, public Job Board
API (boards-api.greenhouse.io), which is meant for exactly this kind of reuse
and is allowed by its robots.txt. So for Greenhouse DETAIL pages we point
Firecrawl at the API address instead. The job link we store and email is still
the normal page, because that is where a human applies.

The ``/embed/`` pages would also work, but Greenhouse's robots.txt disallows
them, so we do not use them.
"""

from __future__ import annotations

import html
import json
import re
from urllib.parse import urlparse

GREENHOUSE_PAGE_HOSTS = {"job-boards.greenhouse.io", "boards.greenhouse.io"}
GREENHOUSE_API_HOST = "boards-api.greenhouse.io"
_GREENHOUSE_JOB_PATH = re.compile(r"^/(?P<board>[\w-]+)/jobs/(?P<job_id>\d+)/?$")
_CONTENT_FIELD = re.compile(r'"content"\s*:\s*"((?:[^"\\]|\\.)*)"')
_HTML_TAG = re.compile(r"<[^>]+>")
_BLANK_LINES = re.compile(r"\n\s*\n+")


def detail_fetch_url(job_url: str) -> str:
    """Return the URL Firecrawl should read to get this job's details.

    Greenhouse job pages are swapped for their public API equivalent; every
    other URL is returned unchanged.
    """
    parsed = urlparse(job_url)
    if (parsed.hostname or "").lower() in GREENHOUSE_PAGE_HOSTS:
        match = _GREENHOUSE_JOB_PATH.match(parsed.path)
        if match:
            return (f"https://{GREENHOUSE_API_HOST}/v1/boards/"
                    f"{match['board']}/jobs/{match['job_id']}")
    return job_url


def is_greenhouse_api_url(url: str) -> bool:
    return (urlparse(url).hostname or "").lower() == GREENHOUSE_API_HOST


def html_to_text(fragment: str) -> str:
    """Very small HTML-to-text converter: tags become line breaks."""
    text = _HTML_TAG.sub("\n", html.unescape(fragment))
    lines = (line.strip() for line in text.splitlines())
    return _BLANK_LINES.sub("\n\n", "\n".join(lines)).strip()


def description_from_greenhouse_json(page_text: str) -> str:
    """Pull the readable job description out of a Greenhouse API response.

    The API returns JSON whose "content" field is HTML (escaped twice: once as
    JSON, once as HTML entities). Firecrawl may cut very long responses short,
    so we search for the field instead of parsing the whole JSON. Returns ""
    if the field is not there.
    """
    match = _CONTENT_FIELD.search(page_text)
    if not match:
        return ""
    try:
        content_html = json.loads(f'"{match.group(1)}"')  # undo JSON escaping
    except json.JSONDecodeError:
        return ""
    return html_to_text(content_html)
