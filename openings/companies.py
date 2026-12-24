"""The company database: every company the site knows, and what it is hiring for.

It is put together from two files whenever the openings are refreshed:

* ``config/company_facts.toml``: what the company does, and its field
* ``web/data/openings.json``: its openings today, and where they came from
"""

from __future__ import annotations

import re
import tomllib
import unicodedata
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from config.settings import PROJECT_ROOT, ConfigError
from openings.models import Opening, Snapshot

FACTS_FILE: Path = PROJECT_ROOT / "config" / "company_facts.toml"
SITES_FILE: Path = PROJECT_ROOT / "config" / "company_sites.toml"
JUNIOR_YEARS = 1              # "for freshers": asks for less than this
TOP_SKILLS = 10

_BOARD_PAGES = {
    "greenhouse": "https://boards.greenhouse.io/{}",
    "lever": "https://jobs.lever.co/{}",
    "ashby": "https://jobs.ashbyhq.com/{}",
}


@dataclass(frozen=True)
class Company:
    slug: str                        # its address on the site: /companies/<slug>
    name: str
    field: str                       # "Cybersecurity", or "" if we have no line about it
    about: str
    site: str                        # "stripe.com", or "" when we do not know it
    page: str                        # its own list of openings
    openings: tuple[Opening, ...]    # newest first
    cities: tuple[str, ...]          # busiest first
    remote: bool
    skills: tuple[str, ...]          # asked for most often
    internships: int
    junior: int                      # openings a fresher can meet, or that do not say


@lru_cache(maxsize=2)
def load_facts(path: Path = FACTS_FILE) -> dict[str, tuple[str, str]]:
    """Company name -> (field, one line about it).

    Raises:
        ConfigError: the file is missing or not valid TOML.
    """
    try:
        with path.open("rb") as file:
            fields = tomllib.load(file)
    except FileNotFoundError:
        raise ConfigError(f"Company facts not found: {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path.name} is not valid TOML: {exc}") from None
    return {name: (field, about) for field, companies in fields.items() for name, about in companies.items()}


@lru_cache(maxsize=2)
def load_sites(path: Path = SITES_FILE) -> dict[str, str]:
    """Company name -> its website."""
    try:
        return dict(tomllib.loads(path.read_text(encoding="utf-8"))["sites"])
    except (FileNotFoundError, KeyError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"{path.name} is missing or damaged: {exc}") from None


def slug_of(name: str) -> str:
    """"Qube Research & Technologies" -> "qube-research-and-technologies"."""
    plain = unicodedata.normalize("NFKD", name.replace("&", " and ")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plain.casefold()).strip("-") or "company"


def days(job: Opening) -> str:
    return (job.posted or job.first_seen).isoformat()


def build_companies(snapshot: Snapshot) -> tuple[Company, ...]:
    """Every company, most openings first. Those with none today come last."""
    facts = load_facts()
    jobs: dict[str, list[Opening]] = {}
    pages: dict[str, str] = {}
    for key, board in snapshot.boards.items():
        jobs.setdefault(board.name, [])
        ats, _, token = key.partition(":")
        if ats in _BOARD_PAGES:
            pages.setdefault(board.name, _BOARD_PAGES[ats].format(token))
    for job in snapshot.openings:
        jobs.setdefault(job.company, []).append(job)

    companies, used = [], set()
    for name, found in jobs.items():
        found.sort(key=days, reverse=True)
        cities = Counter(city for job in found for city in job.cities)
        skills = Counter(skill for job in found for skill in job.skills)
        field, about = facts.get(name, ("", ""))
        slug = slug_of(name)
        while slug in used:                       # two names can look the same in small letters
            slug += "-2"
        used.add(slug)
        companies.append(Company(
            slug=slug, name=name, field=field, about=about, site=load_sites().get(name, ""), page=pages.get(name, ""), openings=tuple(found),
            cities=tuple(city for city, _ in cities.most_common()),
            remote=any(job.remote for job in found),
            skills=tuple(skill for skill, _ in skills.most_common(TOP_SKILLS)),
            internships=sum(job.kind == "internship" for job in found),
            junior=sum(job.min_years is None or job.min_years < JUNIOR_YEARS for job in found),
        ))
    return tuple(sorted(companies, key=lambda c: (-len(c.openings), c.name.casefold())))
