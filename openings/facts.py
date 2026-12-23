"""Turn one raw job from a board into the facts the website uses."""

from __future__ import annotations

import hashlib
import re
from datetime import date

from openings.collectors import RawJob
from openings.models import Kind, Opening, opening_id
from openings.places import read_places
from openings.requirements import read_batches, read_college, read_experience, read_marks
from openings.roles import role_of
from openings.skills import DEFAULT_SKILLS_FILE, SkillBook, load_skills

# Raise this number after changing HOW facts are read (any code in this
# folder). The next refresh then works out every opening's facts again.
RULES_VERSION = 4

MAX_SKILLS = 16

_INTERNSHIP = re.compile(r"\b(?:interns?|internships?|co-?op|apprentice\w*)\b", re.I)
_CONTRACT = re.compile(r"\b(?:contract\w*|temporary|freelance\w*|fixed[- ]term)\b", re.I)


def facts_version() -> str:
    """Changes when the rules or config/skills.toml change."""
    skills = hashlib.sha256(DEFAULT_SKILLS_FILE.read_bytes()).hexdigest()[:8]
    return f"{RULES_VERSION}-{skills}"


def read_kind(title: str, employment: str | None) -> Kind:
    text = f"{title} {employment or ''}"
    if _INTERNSHIP.search(text):
        return "internship"
    if _CONTRACT.search(text):
        return "contract"
    return "fulltime"


# The first heading that is about the job. What stands before it is usually
# "About us", which names products and partners, not skills the job needs.
_JOB_STARTS = re.compile(
    r"^\W*(?:about (?:the |this )?(?:role|job|position|opportunity|internship)|the (?:role|job|opportunity|position)\b|role (?:overview|summary|description)|"
    r"job (?:description|summary|overview|purpose)|position (?:overview|summary)|key responsibilit|responsibilit|your (?:role|mission|responsibilit|impact)|"
    r"what you(?:['’]ll| will| would|['’]d)|you(?:['’]ll| will)\b|in this role|as an? .{3,60}, you|we(?:['’]re| are) (?:looking|seeking|hiring)|"
    r"requirements|qualifications|who you are|what we(?:['’]re| are) looking for|must[- ]have)", re.I | re.M)


def job_part(text: str) -> str:
    """The description without the opening "About us" part, if it can be told apart."""
    start = _JOB_STARTS.search(text)
    if start and len(text) - start.start() >= 500:
        return text[start.start():]
    return text


def is_wanted(job: RawJob) -> bool:
    """Is this a software job in India? Needs only the title and place, so it is
    decided before the full text is read."""
    return role_of(job.title) is not None and read_places(job.locations, job.workplace).in_india


def build_opening(
    job: RawJob, board: str, *, today: date, first_seen: date | None = None,
    skills: SkillBook | None = None,
) -> Opening | None:
    """All facts about a job, or None if it does not belong on the site."""
    role = role_of(job.title)
    places = read_places(job.locations, job.workplace)
    if role is None or not places.in_india:
        return None
    if job.deadline is not None and job.deadline < today:
        return None

    text = job.description or ""
    kind = read_kind(job.title, job.employment)
    experience = read_experience(job.title, text, internship=kind == "internship")
    marks = read_marks(text)
    book = skills or load_skills()
    return Opening(
        id=opening_id(job.url),
        board=board,
        company=job.company,
        title=re.sub(r"\s+", " ", job.title).strip(),
        url=job.url,
        role=role,
        kind=kind,
        cities=list(places.cities),
        remote=places.remote,
        min_years=experience.min_years,
        max_years=experience.max_years,
        years_basis=experience.basis,
        years_quote=experience.quote,
        batches=read_batches(job.title, text),
        cgpa=marks.cgpa if marks else None,
        marks_quote=marks.quote if marks else None,
        college=read_college(text),
        skills=book.find(f"{job.title}\n{job_part(text)}")[:MAX_SKILLS],
        posted=job.posted,
        deadline=job.deadline,
        first_seen=first_seen or today,
        changed=job.changed,
    )
