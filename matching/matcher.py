"""Decide which openings suit a visitor, and say why.

Two different questions are asked about every opening:

* Does the visitor meet what the JOB asks for? (experience, graduation batch,
  marks). Failing one of these hides the job; the page says how many and why.
* Is it what the VISITOR asked for? (type of job, role, city). Failing only one
  of these turns into a suggestion: "+14 if you add Hyderabad".

Openings that remain are sorted into three groups:

* ``fit``    everything the job states is met
* ``check``  nothing speaks against it, but something is not stated or cannot
             be known from the form ("experience not stated", "asks for 60%")
* ``near``   one year short of the experience asked; often still worth a try

There is deliberately no "87% match" number: nobody can compute that honestly.
The page shows the facts, and the order inside a group comes from ``_score``.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from enum import Enum

from matching.profile import Profile
from openings.models import Opening
from openings.places import describe_places
from openings.requirements import FRESHER, PREFERRED, STATED, TITLE
from openings.roles import GENERAL_SOFTWARE_FITS, ROLES

NEAR_YEARS = 1.0          # how many years short still counts as "near"
OLD_DAYS = 365            # older postings are marked "may be filled"
KIND_LABELS = {"fulltime": "Full-time", "internship": "Internship", "contract": "Contract"}


class State(str, Enum):
    MET = "met"           # the visitor meets this
    ASK = "ask"           # not stated, or the form cannot tell
    NEAR = "near"         # just short
    UNMET = "unmet"


@dataclass(frozen=True)
class Check:
    """One requirement of a job, compared with the visitor."""

    about: str            # "experience", "batch", "marks", "college", "start" or "age"
    state: State
    text: str             # shown on the page


@dataclass(frozen=True)
class Match:
    opening: Opening
    checks: tuple[Check, ...]
    have: tuple[str, ...]         # skills the job mentions and the visitor has
    missing: tuple[str, ...]      # skills the job mentions and the visitor lacks
    place: str
    score: float

    @property
    def state(self) -> State:
        """The worst check decides which circle the opening gets."""
        found = {check.state for check in self.checks}
        return next((state for state in (State.UNMET, State.NEAR, State.ASK) if state in found), State.MET)


@dataclass
class CompanyMatch:
    """How many openings of one company suit the visitor."""

    fit: int = 0
    check: int = 0
    near: int = 0

    @property
    def state(self) -> State:
        """Its best opening decides which circle the company gets."""
        return State.MET if self.fit else State.ASK if self.check else State.NEAR


@dataclass(frozen=True)
class Suggestion:
    """A change to the visitor's wishes that would show more openings."""

    field: str                    # form field: "cities", "remote", "roles", "kinds"
    value: str
    label: str
    count: int


@dataclass
class MatchResult:
    fit: list[Match] = field(default_factory=list)
    check: list[Match] = field(default_factory=list)
    near: list[Match] = field(default_factory=list)
    hidden: Counter[str] = field(default_factory=Counter)   # reason -> how many
    suggestions: list[Suggestion] = field(default_factory=list)

    @property
    def shown(self) -> int:
        return len(self.fit) + len(self.check) + len(self.near)

    def by_company(self) -> dict[str, CompanyMatch]:
        """Company name -> how many of its openings suit the visitor. Companies with none are left out."""
        found: dict[str, CompanyMatch] = {}
        for name in ("fit", "check", "near"):
            for one in getattr(self, name):
                company = found.setdefault(one.opening.company, CompanyMatch())
                setattr(company, name, getattr(company, name) + 1)
        return found


# ------------------------------------------------ what the job asks for

def years_text(low: float, high: float | None) -> str:
    """"0-2 years", "3+ years", "1 year"."""
    if high is not None and high > low:
        return f"{low:g}-{high:g} years"
    if high is not None:
        return f"{low:g} year{'' if low == 1 else 's'}"
    return f"{low:g}+ years"


def check_experience(job: Opening, profile: Profile) -> Check:
    def result(state: State, text: str) -> Check:
        return Check("experience", state, text)

    have, need = profile.years, job.min_years
    if job.kind == "internship" and have >= 2:
        return result(State.UNMET, "An internship; you already have experience")

    if job.years_basis == FRESHER:
        if have >= 3:
            return result(State.UNMET, "Meant for freshers")
        return result(State.MET, "Internship, so freshers can apply" if job.kind == "internship"
                      else "Open to freshers")

    if need is None:
        return result(State.ASK, "Experience not stated")

    if job.years_basis == TITLE:
        if need == 0:
            state = State.ASK if have < 3 else State.UNMET
            return result(state, "Entry-level title; years not stated")
        if have >= need:
            return result(State.ASK, "Senior title; years not stated" if need >= 5
                          else "Mid-level title; years not stated")
        if need - have <= NEAR_YEARS:
            return result(State.NEAR, "Mid-level title; years not stated")
        return result(State.UNMET, "Senior title" if need >= 5 else "Mid-level title")

    asked = years_text(need, job.max_years)
    wording = f"Prefers {asked}" if job.years_basis == PREFERRED else f"{asked} asked"
    if have >= need:
        if job.max_years is not None and have > job.max_years + NEAR_YEARS:
            return result(State.UNMET, f"{asked} asked; you have more")
        return result(State.MET, wording)
    return result(State.NEAR if need - have <= NEAR_YEARS else State.UNMET, wording)


def _join(years: Iterable[int]) -> str:
    texts = [str(year) for year in years]
    return texts[0] if len(texts) == 1 else f"{', '.join(texts[:-1])} or {texts[-1]}"


def check_batch(job: Opening, profile: Profile) -> Check | None:
    if not job.batches:
        return None
    text = f"For {_join(job.batches)} graduates"
    if profile.grad_year is None:
        return Check("batch", State.ASK, text)
    met = profile.grad_year in job.batches
    return Check("batch", State.MET if met else State.UNMET, text)


def check_marks(job: Opening, profile: Profile) -> Check | None:
    if job.cgpa is not None:
        text = f"{job.cgpa:g} CGPA or more"
        if profile.cgpa is None:
            return Check("marks", State.ASK, f"Asks for {text}")
        met = profile.cgpa >= job.cgpa
        return Check("marks", State.MET if met else State.UNMET, f"Asks for {text}")
    if job.marks_quote:
        return Check("marks", State.ASK, f"Asks for marks: {job.marks_quote}")
    return None


def check_start(job: Opening, profile: Profile, today: date) -> Check | None:
    """A full-time job that is open now rarely waits two years for a student."""
    if job.kind == "internship" or profile.grad_year is None:
        return None
    if profile.grad_year > today.year + 1:
        return Check("start", State.ASK, f"Full-time, and you graduate in {profile.grad_year}")
    return None


def check_age(job: Opening, today: date) -> Check | None:
    """Some companies never take old postings down. Say so before someone
    spends an evening on one."""
    if job.posted is not None and (today - job.posted).days > OLD_DAYS:
        return Check("age", State.ASK, "Posted over a year ago; may be filled")
    return None


# -------------------------------------------------- what the visitor wants

def _kind_wanted(job: Opening, profile: Profile) -> bool:
    kind = "fulltime" if job.kind == "contract" else job.kind
    return not profile.kinds or kind in profile.kinds


def _role_wanted(job: Opening, profile: Profile) -> bool:
    if not profile.roles or job.role in profile.roles:
        return True
    return job.role == "software" and bool(GENERAL_SOFTWARE_FITS & set(profile.roles))


def _place_wanted(job: Opening, profile: Profile) -> bool:
    if not profile.cities and not profile.remote:
        return True
    if profile.remote and job.remote:
        return True
    if not job.cities and not job.remote:
        return True  # "India", no city given: cannot be ruled out
    return bool(set(job.cities) & set(profile.cities))


# ---------------------------------------------------------------- ordering

def days_since(job: Opening, today: date) -> int:
    return max(0, (today - (job.posted or job.first_seen)).days)


def _score(job: Opening, have: int, profile: Profile, today: date) -> float:
    """Order inside a group. Higher comes first. Never shown to visitors.

    Up to 60 for shared skills, 15 for how recent it is, 15 for a job that says
    freshers are welcome (for freshers), 10 for exactly the chosen role.
    """
    counted = min(max(len(job.skills), 3), 8)   # long skill lists are wish lists
    score = 60 * min(have / counted, 1)
    days = days_since(job, today)
    score += 15 if days <= 7 else 10 if days <= 30 else 5 if days <= 90 else 0
    if profile.is_fresher and (job.years_basis == FRESHER or
                               (job.years_basis == STATED and job.min_years == 0)):
        score += 15
    if job.role in profile.roles:
        score += 10
    return score


# -------------------------------------------------------------- the matcher

def _checks(job: Opening, profile: Profile, today: date) -> tuple[Check, ...]:
    checks = [check_experience(job, profile), check_batch(job, profile), check_marks(job, profile),
              check_start(job, profile, today), check_age(job, today)]
    if job.college:
        checks.append(Check("college", State.ASK, job.college))
    return tuple(check for check in checks if check is not None)


def _matched(job: Opening, checks: tuple[Check, ...], profile: Profile, skills: set[str], today: date) -> Match:
    have = tuple(skill for skill in job.skills if skill in skills)
    return Match(
        opening=job,
        checks=checks,
        have=have,
        missing=tuple(skill for skill in job.skills if skill not in skills),
        place=describe_places(job.cities, job.remote),
        score=_score(job, len(have), profile, today),
    )


def compare(job: Opening, profile: Profile, today: date) -> Match:
    """One opening next to one visitor, whether it suits them or not."""
    return _matched(job, _checks(job, profile, today), profile, set(profile.skills), today)


def wishes_missed(job: Opening, profile: Profile) -> list[str]:
    """What the visitor asked for and this opening does not offer."""
    missed = []
    if not _kind_wanted(job, profile):
        missed.append("Not the type of job you chose")
    if not _role_wanted(job, profile):
        missed.append("Not the kind of work you chose")
    if not _place_wanted(job, profile):
        missed.append("Not in a city you chose")
    return missed


def match(profile: Profile, openings: Iterable[Opening], today: date) -> MatchResult:
    """Sort all openings for one visitor."""
    result = MatchResult()
    more: Counter[tuple[str, str, str]] = Counter()
    skills = set(profile.skills)

    for job in openings:
        if job.deadline is not None and job.deadline < today:
            continue
        known = _checks(job, profile, today)

        unmet = next((c for c in known if c.state is State.UNMET), None)
        if unmet:
            result.hidden[unmet.about] += 1
            continue

        kind_ok, role_ok, place_ok = (_kind_wanted(job, profile), _role_wanted(job, profile),
                                      _place_wanted(job, profile))
        near = any(c.state is State.NEAR for c in known)
        if not (kind_ok and role_ok and place_ok):
            result.hidden["wishes"] += 1
            if not near and [kind_ok, role_ok, place_ok].count(False) == 1:
                if not kind_ok:
                    kind = "fulltime" if job.kind == "contract" else job.kind
                    more["kinds", kind, KIND_LABELS[kind]] += 1
                elif not role_ok:
                    more["roles", job.role, ROLES[job.role]] += 1
                else:
                    for city in job.cities:
                        more["cities", city, city] += 1
                    if job.remote:
                        more["remote", "yes", "Remote"] += 1
            continue

        found = _matched(job, known, profile, skills, today)
        if near:
            result.near.append(found)
        elif any(c.state is State.ASK for c in known):
            result.check.append(found)
        else:
            result.fit.append(found)

    for group in (result.fit, result.check, result.near):
        group.sort(key=lambda m: (-m.score, days_since(m.opening, today), m.opening.company))
    result.suggestions = [Suggestion(*key, count) for key, count in more.most_common(6)]
    return result
