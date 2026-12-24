"""Everything a person tells us about themselves.

The site uses it for two things:

* **matching**: graduation year, marks, experience, skills and wishes decide
  which openings and companies they can apply to (``for_matching``);
* **applying**: application forms ask for the same details again and again, so
  the site keeps them ready to copy (``ready_to_paste``).

No company sees a profile. It is stored as JSON in the ``profiles`` table.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, ValidationError

from accounts.database import Connection, moment
from matching.profile import Profile

logger = logging.getLogger(__name__)

DEGREES = ("B.Tech / B.E.", "M.Tech / M.E.", "BCA", "MCA", "B.Sc", "M.Sc", "Diploma", "MBA", "Other")
BACKLOGS = {0: "None", 1: "1", 2: "2", 3: "3 or more"}
MAX_ENTRIES = 8                     # jobs, and projects


class Work(BaseModel):
    """One internship or job."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    title: str = ""
    company: str = ""
    start: str = ""                 # as the person writes it: "Jan 2026"
    end: str = ""                   # "Jun 2026" or "now"
    details: str = ""


class Project(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    name: str = ""
    link: str = ""
    details: str = ""


class FullProfile(BaseModel):
    """Every field may be empty: people fill this in step by step."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    # education
    degree: str = ""
    branch: str = ""
    college: str = ""
    grad_year: int | None = None
    cgpa: float | None = None
    class12: float | None = None    # percent
    class10: float | None = None
    backlogs: int | None = None     # 3 means "3 or more"
    # skills
    skills: tuple[str, ...] = ()
    other_skills: tuple[str, ...] = ()      # typed, but not in config/skills.toml
    # experience and projects
    years: float = 0
    work: tuple[Work, ...] = ()
    projects: tuple[Project, ...] = ()
    # what they want
    kinds: tuple[str, ...] = ()
    roles: tuple[str, ...] = ()
    cities: tuple[str, ...] = ()
    remote: bool = False
    # contact and links
    headline: str = ""
    phone: str = ""
    city: str = ""                  # where they live
    about: str = ""
    github: str = ""
    linkedin: str = ""
    website: str = ""
    resume: str = ""                # a link to it, e.g. on Google Drive

    @property
    def can_match(self) -> bool:
        """The least we need before a number of companies means anything."""
        return self.grad_year is not None and bool(self.skills)

    @property
    def study(self) -> str:
        """"B.Tech / B.E., Computer Science"."""
        return ", ".join(part for part in (self.degree, self.branch) if part)

    def for_matching(self) -> Profile:
        """The part that decides which openings fit."""
        return Profile.model_validate({
            "grad_year": self.grad_year, "cgpa": self.cgpa, "years": self.years,
            "kinds": self.kinds, "roles": self.roles, "skills": self.skills,
            "cities": self.cities, "remote": self.remote,
        })


# --------------------------------------------------- the steps, and what is missing

SECTIONS = {                        # in the order people fill them in
    "education": "Education",
    "skills": "Skills",
    "experience": "Experience and projects",
    "wishes": "What you want",
    "contact": "Contact and links",
}


@dataclass(frozen=True)
class Missing:
    """Something worth adding, and where."""

    section: str
    text: str
    points: int


def missing(profile: FullProfile) -> list[Missing]:
    """What would complete the profile, most useful first. All points add up to 100."""
    checks = [
        ("education", "your graduation year", 15, profile.grad_year is not None),
        ("skills", "your skills", 20, bool(profile.skills)),
        ("education", "your CGPA", 10, profile.cgpa is not None),
        ("education", "your degree and college", 10, bool(profile.degree and profile.college)),
        ("wishes", "the kind of work you want", 10, bool(profile.kinds or profile.roles)),
        ("experience", "an internship or project", 15, bool(profile.work or profile.projects)),
        ("contact", "your phone number", 5, bool(profile.phone)),
        ("contact", "your GitHub or LinkedIn", 10, bool(profile.github or profile.linkedin)),
        ("education", "your class 10 and 12 marks", 5, None not in (profile.class10, profile.class12)),
    ]
    return [Missing(section, text, points) for section, text, points, done in checks if not done]


def percent_complete(profile: FullProfile) -> int:
    return 100 - sum(item.points for item in missing(profile))


def ready_to_paste(profile: FullProfile, name: str, email: str) -> list[tuple[str, str]]:
    """The answers application forms ask for, as (label, text). Empty ones are left out."""
    def number(value: float | None, unit: str = "") -> str:
        return f"{value:g}{unit}" if value is not None else ""

    details = [
        ("Name", name), ("Email", email), ("Phone", profile.phone), ("City", profile.city),
        ("College", profile.college), ("Degree", profile.study),
        ("Graduation year", number(profile.grad_year)), ("CGPA", number(profile.cgpa)),
        ("Class 12", number(profile.class12, "%")), ("Class 10", number(profile.class10, "%")),
        ("LinkedIn", profile.linkedin), ("GitHub", profile.github), ("Website", profile.website),
        ("Resume", profile.resume), ("Skills", ", ".join([*profile.skills, *profile.other_skills])),
        ("About me", profile.about),
    ]
    return [(label, text) for label, text in details if text]


# ----------------------------------------------------------------- storing it

def read_profile(details: str | None) -> FullProfile:
    """A saved profile. A part we can no longer read is dropped, not the rest."""
    if not details:
        return FullProfile()
    try:
        data = json.loads(details)
        for _ in range(len(FullProfile.model_fields)):
            try:
                return FullProfile.model_validate(data)
            except ValidationError as exc:
                for error in exc.errors():
                    data.pop(str(error["loc"][0]), None)
    except (ValueError, AttributeError, TypeError, IndexError):
        pass
    logger.error("A saved profile cannot be read")      # never what is in it
    return FullProfile()


def save_profile(db: Connection, user_id: str, profile: FullProfile) -> None:
    db.run("""INSERT INTO profiles (user_id, details, updated_at) VALUES (?, ?, ?)
              ON CONFLICT (user_id) DO UPDATE SET details = excluded.details, updated_at = excluded.updated_at""",
           user_id, profile.model_dump_json(exclude_defaults=True), moment())
