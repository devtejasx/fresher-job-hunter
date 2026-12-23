"""What the website knows: the openings, and the choices offered on the form."""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from openings.models import DEFAULT_SNAPSHOT_FILE, Snapshot, load_snapshot
from openings.places import CITIES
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
    companies: int
    cities: tuple[str, ...]                       # busiest first
    skill_groups: tuple[tuple[str, tuple[str, ...]], ...]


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
    return SiteData(
        snapshot=snapshot,
        companies=len({job.company for job in snapshot.openings}),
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
