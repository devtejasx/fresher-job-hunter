"""What the website knows: the openings, the companies, and the choices offered on the form."""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from openings.companies import Company, build_companies
from openings.models import DEFAULT_SNAPSHOT_FILE, Opening, Snapshot, load_snapshot
from openings.places import CITIES
from openings.search import Entry, prepare
from openings.skills import load_skills

logger = logging.getLogger(__name__)

SKILLS_PER_GROUP = 12
MIN_OPENINGS_PER_CITY = 3
JUNIOR_YEARS = 2
# What colleges and bootcamps in India commonly teach. These come first on the
# form: it should offer what visitors are likely to have. Anything else can be
# typed in.
STUDENT_SKILLS = frozenset((
    "Python", "Java", "C", "C++", "JavaScript", "TypeScript", "SQL", "HTML", "CSS",
    "React", "Node.js", "Express", "Django", "Flask", "Spring Boot", "REST APIs", "Android",
    "MySQL", "PostgreSQL", "MongoDB", "Machine learning", "Deep learning", "Pandas", "NumPy",
    "PyTorch", "TensorFlow", "Power BI", "Excel",
    "Git", "Linux", "Docker", "AWS", "Networking",
    "Data structures", "Object-oriented design", "Manual testing", "Selenium", "API testing",
    "Embedded C", "Verilog", "Figma",
))


@dataclass(frozen=True)
class SiteData:
    """One loaded snapshot with everything derived from it."""

    snapshot: Snapshot
    companies: tuple[Company, ...]                # the company database, busiest first
    hiring: int                                   # companies with an opening today
    cities: tuple[str, ...]                       # busiest first
    skill_groups: tuple[tuple[str, tuple[str, ...]], ...]
    by_id: dict[str, Opening]
    by_slug: dict[str, Company]
    slugs: dict[str, str]                         # company name -> slug
    entries: tuple[Entry, ...]                    # for the search box, newest first


def _derive(snapshot: Snapshot) -> SiteData:
    cities = Counter(city for job in snapshot.openings for city in job.cities)
    # Rank skills by what junior openings mention, not by what seniors need.
    skills = Counter(skill for job in snapshot.openings for skill in job.skills
                     if job.min_years is None or job.min_years <= JUNIOR_YEARS)
    groups = []
    for group, names in load_skills().groups.items():
        common = sorted(names, key=lambda name: (name not in STUDENT_SKILLS, -skills[name], name))
        common = common[:SKILLS_PER_GROUP]
        groups.append((group, tuple(common)))
    companies = build_companies(snapshot)
    newest = sorted(snapshot.openings, key=lambda job: job.posted or job.first_seen, reverse=True)
    return SiteData(
        snapshot=snapshot,
        companies=companies,
        hiring=sum(bool(company.openings) for company in companies),
        by_id={job.id: job for job in snapshot.openings},
        by_slug={company.slug: company for company in companies},
        slugs={company.name: company.slug for company in companies},
        entries=tuple(prepare(job) for job in newest),
        cities=tuple(city for city, count in cities.most_common()
                     if count >= MIN_OPENINGS_PER_CITY and city in CITIES),
        skill_groups=tuple(groups),
    )


class SiteStore:
    """Gives the current openings and notices when the file was refreshed."""

    def __init__(self, path: Path = DEFAULT_SNAPSHOT_FILE) -> None:
        self._path = path
        self._modified: int | None = None
        self._data = _derive(_empty())

    def current(self) -> SiteData:
        try:
            modified = self._path.stat().st_mtime_ns
        except FileNotFoundError:
            return self._data
        if modified != self._modified:
            snapshot = load_snapshot(self._path)
            if snapshot is not None:         # a damaged file never empties the site
                self._data = _derive(snapshot)
            self._modified = modified
        return self._data


def _empty() -> Snapshot:
    return Snapshot(facts_version="0", refreshed_at=datetime(2000, 1, 1, tzinfo=timezone.utc))
