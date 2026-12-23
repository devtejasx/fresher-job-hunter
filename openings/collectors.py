"""Read job openings from three kinds of public job board. No AI, no credits.

Many companies do not build their own careers page; they use a hiring tool
that hosts it for them. Three of those tools publish the openings in a form
that programs may read:

* **Greenhouse** - official public Job Board API (JSON)
* **Lever**      - official public Postings API (JSON)
* **Ashby**      - the public careers pages themselves. Each job page carries
                   schema.org "JobPosting" data, which companies publish so
                   that search engines can read it. (Ashby's API host answers
                   401 for robots.txt, so we do not use the API.)

Every board is read in two steps, like the Firecrawl pipeline:

1. ``list_jobs``: every opening's title and place. Cheap: one request.
2. ``add_description``: the full text of ONE opening. Only called for software
   jobs in India that we have not seen before.

Lever sends the full text already in step 1, so its step 2 does nothing.
"""

from __future__ import annotations

import html
import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from typing import Any

from openings.http_client import FetchError, PoliteClient


@dataclass(frozen=True)
class Board:
    """One company's job board, from config/boards.toml."""

    ats: str      # "greenhouse", "lever" or "ashby"
    token: str    # the company's name in the board's web address
    name: str     # the company name we show

    @property
    def key(self) -> str:
        return f"{self.ats}:{self.token}"


@dataclass(frozen=True)
class RawJob:
    """One opening exactly as the board describes it, before we interpret it."""

    source: str                       # board type, or "firecrawl"
    company: str
    title: str
    url: str                          # the page where a person reads and applies
    locations: tuple[str, ...] = ()   # e.g. ("Bengaluru, India", "Pune, India")
    workplace: str | None = None      # "remote", "hybrid" or "onsite" if stated
    employment: str | None = None     # "Full-time", "Intern" ... if stated
    posted: date | None = None
    deadline: date | None = None
    changed: str = ""                 # changes when the company edits the job
    description: str | None = None    # None = not read yet
    details_url: str | None = None    # where step 2 reads the description


# ---------------------------------------------------------------- helpers

_BLOCK_END = re.compile(r"</(?:p|div|li|h[1-6]|ul|ol|tr|section)>|<br\s*/?>", re.I)
_TAG = re.compile(r"<[^>]+>")
_SPACES = re.compile(r"[ \t\u00a0\u200b]+")


def html_to_lines(fragment: str | None) -> str:
    """HTML -> plain text that keeps one line per paragraph or bullet.

    Line breaks matter: the experience parser reads line by line. NFKC turns
    "styled" letters some recruiters paste (𝗕𝗼𝗹𝗱, ﬁ) into normal ones.
    """
    text = _BLOCK_END.sub("\n", fragment or "")
    text = unicodedata.normalize("NFKC", html.unescape(_TAG.sub("", text)))
    lines = (_SPACES.sub(" ", line).strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def parse_day(value: Any) -> date | None:
    """Accept '2026-12-01', a full ISO timestamp, or milliseconds since 1970."""
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000, tz=timezone.utc).date()
        if isinstance(value, str) and value:
            return date.fromisoformat(value[:10])
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _workplace(value: str | None) -> str | None:
    text = re.sub(r"[^a-z]", "", (value or "").casefold())
    return text if text in {"remote", "hybrid", "onsite"} else None


# ------------------------------------------------------------- greenhouse

GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards"


def list_greenhouse(client: PoliteClient, board: Board) -> list[RawJob]:
    data = client.get_json(f"{GREENHOUSE}/{board.token}/jobs")
    jobs = []
    for item in data.get("jobs", []):
        jobs.append(RawJob(
            source="greenhouse",
            company=board.name,
            title=item["title"].strip(),
            url=item["absolute_url"],
            locations=tuple(filter(None, [(item.get("location") or {}).get("name")])),
            posted=parse_day(item.get("first_published")),
            deadline=parse_day(item.get("application_deadline")),
            changed=str(item.get("updated_at") or ""),
            details_url=f"{GREENHOUSE}/{board.token}/jobs/{item['id']}",
        ))
    return jobs


def describe_greenhouse(client: PoliteClient, job: RawJob) -> RawJob:
    data = client.get_json(job.details_url or "")
    offices = [o.get("location") or o.get("name") for o in data.get("offices") or []]
    return replace(
        job,
        # The content is HTML that was escaped once more to fit into JSON.
        description=html_to_lines(html.unescape(data.get("content") or "")),
        locations=job.locations or tuple(filter(None, offices)),
    )


# ------------------------------------------------------------------ lever

LEVER = "https://api.lever.co/v0/postings"


def list_lever(client: PoliteClient, board: Board) -> list[RawJob]:
    data = client.get_json(f"{LEVER}/{board.token}?mode=json")
    if not isinstance(data, list):
        raise FetchError(f"unexpected answer from Lever for {board.token}")
    jobs = []
    for item in data:
        categories = item.get("categories") or {}
        places = [categories.get("location"), *(categories.get("allLocations") or [])]
        if item.get("country") == "IN":
            places.append("India")
        parts = [html_to_lines(item.get("description"))]
        for block in item.get("lists") or []:
            parts += [block.get("text") or "", html_to_lines(block.get("content"))]
        parts.append(html_to_lines(item.get("additional")))
        jobs.append(RawJob(
            source="lever",
            company=board.name,
            title=item["text"].strip(),
            url=item["hostedUrl"],
            locations=tuple(dict.fromkeys(filter(None, places))),
            workplace=_workplace(item.get("workplaceType")),
            employment=categories.get("commitment"),
            posted=parse_day(item.get("createdAt")),
            description="\n".join(filter(None, parts)),
        ))
    return jobs


# ------------------------------------------------------------------ ashby

ASHBY = "https://jobs.ashbyhq.com"
_APP_DATA = re.compile(r"window\.__appData\s*=\s*(\{.*?\});\s*\n", re.S)
_JSON_LD = re.compile(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', re.S)


def list_ashby(client: PoliteClient, board: Board) -> list[RawJob]:
    page = client.get_text(f"{ASHBY}/{board.token}")
    match = _APP_DATA.search(page)
    try:
        data = json.loads(match.group(1)) if match else {}
    except json.JSONDecodeError:
        data = {}
    organization, job_board = data.get("organization"), data.get("jobBoard")
    if not organization or job_board is None:
        raise FetchError(f"the Ashby page for {board.token} has no job data")
    if organization.get("allowJobPostIndexing") is False:
        raise FetchError(f"{board.name} does not allow its openings to be indexed")
    jobs = []
    for item in job_board.get("jobPostings") or []:
        places = [item.get("locationName")]
        places += [x.get("locationName") for x in item.get("secondaryLocations") or []]
        url = f"{ASHBY}/{board.token}/{item['id']}"
        jobs.append(RawJob(
            source="ashby",
            company=board.name,
            title=item["title"].strip(),
            url=url,
            locations=tuple(dict.fromkeys(filter(None, places))),
            workplace=_workplace(item.get("workplaceType")),
            employment=item.get("employmentType"),
            details_url=url,
        ))
    return jobs


def describe_ashby(client: PoliteClient, job: RawJob) -> RawJob:
    page = client.get_text(job.details_url or "")
    for block in _JSON_LD.findall(page):
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict) or data.get("@type") != "JobPosting":
            continue
        places = data.get("jobLocation") or []
        places = places if isinstance(places, list) else [places]
        countries = {str((p.get("address") or {}).get("addressCountry") or "")
                     for p in places if isinstance(p, dict)}
        locations = job.locations
        if countries & {"India", "IN"} and "India" not in locations:
            locations = (*locations, "India")
        return replace(job, description=html_to_lines(data.get("description")),
                       posted=parse_day(data.get("datePosted")),
                       deadline=parse_day(data.get("validThrough")), locations=locations)
    raise FetchError(f"no job data on {job.details_url}")


# ---------------------------------------------------------------- registry

@dataclass(frozen=True)
class Collector:
    list_jobs: Callable[[PoliteClient, Board], list[RawJob]]
    add_description: Callable[[PoliteClient, RawJob], RawJob]


COLLECTORS: dict[str, Collector] = {
    "greenhouse": Collector(list_greenhouse, describe_greenhouse),
    "lever": Collector(list_lever, lambda client, job: job),
    "ashby": Collector(list_ashby, describe_ashby),
}
