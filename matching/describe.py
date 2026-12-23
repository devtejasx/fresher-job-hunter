"""Understand a visitor's own words, or their resume.

    "Final year CSE student, I know Python and React. 7.8 CGPA. Pune or remote."

becomes: graduates 2027, CGPA 7.8, skills Python and React, city Pune, remote.

This is not AI: it uses the same word lists as the job reader, so it is instant,
free and predictable, and the text never leaves this server. The page always
shows what was understood, and every part can be removed with one tap.

A resume is read more carefully than a sentence. "Pune" in a sentence is a wish;
in a resume it is an address, and "internship" is something already done. So
from a long text only the year, marks and skills are taken.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from openings.places import read_places
from openings.requirements import CGPA, digits, find_years
from openings.skills import load_skills

LONG_TEXT = 600           # characters; more than this is a resume, not a sentence
MAX_TEXT = 40_000


@dataclass(frozen=True)
class Described:
    """What was found. Empty fields were not mentioned."""

    grad_year: int | None = None
    years: float | None = None
    cgpa: float | None = None
    kinds: tuple[str, ...] = ()
    roles: tuple[str, ...] = ()
    skills: tuple[str, ...] = ()
    cities: tuple[str, ...] = ()
    remote: bool = False

    def __bool__(self) -> bool:
        return any(value not in (None, (), False) for value in vars(self).values())


# --------------------------------------------------------- graduation year

_YEAR = r"(20[12]\d|203[0-5])"
_GRADUATES = re.compile(
    rf"(?:graduat\w*|class of|batch(?: of)?|pass(?:ing|ed)?[ -]?out(?: in)?|expected|completing|yop)\D{{0,24}}{_YEAR}|"
    rf"{_YEAR}\s*(?:batch|pass(?:ed|ing)?[ -]?outs?|grad(?:uates?|uating|uation)?\b)", re.I)
_STUDY_SPAN = re.compile(rf"{_YEAR}\s*(?:-|–|—|to)\s*(?:[a-z]{{3,9}}\.?\s*)?{_YEAR}", re.I)
_STUDY_WORDS = re.compile(
    r"\b(?:b\.?\s?tech|m\.?\s?tech|b\.?\s?e\b|bachelor\w*|master\w*|bca|mca|b\.?\s?sc|degree|engineering|computer science|"
    r"university|college|institute)\b", re.I)
# "3rd year" says when someone graduates, if we know today's date.
_STUDY_YEAR = [
    (re.compile(r"\bpre[- ]?final[- ]year\b|\b(?:3rd|third)[- ]year\b", re.I), 1),
    (re.compile(r"\b(?:2nd|second)[- ]year\b|\bsophomore\b", re.I), 2),
    (re.compile(r"\b(?:1st|first)[- ]year\b", re.I), 3),
    (re.compile(r"\b(?:final|last|4th|fourth)[- ]year\b", re.I), 0),
]
_LONE_YEAR = re.compile(rf"(?<!\d){_YEAR}(?!\d)")


def _grad_year(text: str, today: date, is_long: bool) -> int | None:
    match = _GRADUATES.search(text)
    if match:
        return int(match.group(1) or match.group(2))
    # "PES University, B.Tech ... 2023 - 2027": the end of the degree.
    lines = text.splitlines()
    for number, line in enumerate(lines):
        span = _STUDY_SPAN.search(line)
        if span and 2 <= int(span.group(2)) - int(span.group(1)) <= 6:
            nearby = " ".join(lines[max(0, number - 2): number + 3])
            if _STUDY_WORDS.search(nearby):
                return int(span.group(2))
    if is_long:
        return None
    this_year_ends = today.year + (1 if today.month >= 7 else 0)   # results come in June
    for pattern, more_years in _STUDY_YEAR:
        if pattern.search(text):
            return this_year_ends + more_years
    years = {int(y) for y in _LONE_YEAR.findall(text)}
    return years.pop() if len(years) == 1 else None


# ---------------------------------------------------- experience and marks

_FRESHER = re.compile(r"\bfreshers?\b|\bno (?:work )?experience\b", re.I)
_WORKED = re.compile(r"(?<![\d.])(\d{1,2}(?:\.\d)?)\s*\+?\s*(?:years?|yrs?)\b(?!\s*(?:degree|course|old|program))", re.I)
_OUT_OF_10 = re.compile(r"(?<![\d.])(\d(?:\.\d{1,2})?)\s*/\s*10\b")


def _experience(text: str) -> float | None:
    if _FRESHER.search(text):
        return 0
    clean = digits(text)
    found = find_years(clean)
    if found:
        return min(found[0][1], 30)
    match = _WORKED.search(clean)
    return min(float(match.group(1)), 30) if match else None


def _marks(text: str) -> float | None:
    for pattern in (CGPA, _OUT_OF_10):
        for match in pattern.finditer(text):
            value = float(next(group for group in match.groups() if group))
            if 4 <= value <= 10:
                return value
    return None


# ----------------------------------------------- what kind of job they want

# "Backend developer" is a wish. "I know machine learning" is a skill, not a wish.
_JOB_WORD = r"\s+(?:\w+\s+)?(?:developers?|engineers?|engineering|roles?|jobs?|positions?|intern\w*|work)\b"
_JOB_IN = r"\b(?:roles?|jobs?|positions?|intern(?:ships?)?|work|career)\s+(?:in|as|for)\s+(?:an?\s+)?"
_ROLE_WISHES = {
    "backend": r"back[ -]?end|server[ -]side",
    "frontend": r"front[ -]?end|ui|web",
    "fullstack": r"full[ -]?stack|mern",
    "mobile": r"android|ios|mobile(?: app)?|flutter|app",
    "data": r"data|analytics|bi",
    "ml": r"machine learning|ml|ai|deep learning|nlp|computer vision",
    "devops": r"devops|cloud|sre|site reliability",
    "qa": r"qa|test(?:ing)?|automation|quality",
    "security": r"(?:cyber ?)?security",
    "embedded": r"embedded|vlsi|firmware|hardware|iot",
    "support": r"(?:technical|tech|it) support",
}
_ROLE_PATTERNS = {        # "AI internship" and "internship in AI"
    role: re.compile(rf"\b(?:{words}){_JOB_WORD}|{_JOB_IN}(?:{words})\b", re.I)
    for role, words in _ROLE_WISHES.items()
}
_ROLE_NAMES = {
    "data": re.compile(r"\bdata (?:analysts?|scientists?)\b", re.I),
    "qa": re.compile(r"\b(?:testers?|sdet)\b", re.I),
}
_INTERNSHIP = re.compile(r"\bintern(?:ship)?s?\b", re.I)
_ALREADY_DONE = re.compile(r"\b(?:did|done|completed|finished|was|were|worked|previous|past|had|after)\b[^.;]{0,30}$", re.I)
_FULL_TIME = re.compile(r"\bfull[ -]?time\b|\bpermanent\b", re.I)
_REMOTE = re.compile(r"\bremote(?:ly)?\b|\bwork from home\b|\bwfh\b", re.I)


def _kinds(text: str) -> tuple[str, ...]:
    kinds = []
    if _FULL_TIME.search(text):
        kinds.append("fulltime")
    if any(not _ALREADY_DONE.search(text[:match.start()]) for match in _INTERNSHIP.finditer(text)):
        kinds.append("internship")
    return tuple(kinds)


def _roles(text: str) -> tuple[str, ...]:
    return tuple(role for role, pattern in _ROLE_PATTERNS.items()
                 if pattern.search(text) or (role in _ROLE_NAMES and _ROLE_NAMES[role].search(text)))


# -------------------------------------------------------------- the reader

def read_description(text: str, today: date) -> Described:
    """Everything we can understand in ``text``. Never raises."""
    text = text[:MAX_TEXT].strip()
    if not text:
        return Described()
    skills, _ = load_skills().from_visitor(text)
    if len(text) > LONG_TEXT:
        return Described(grad_year=_grad_year(text, today, True), cgpa=_marks(text),
                         skills=tuple(skills))
    return Described(
        grad_year=_grad_year(text, today, False),
        years=_experience(text),
        cgpa=_marks(text),
        kinds=_kinds(text),
        roles=_roles(text),
        skills=tuple(skills),
        cities=read_places([text]).cities,
        remote=bool(_REMOTE.search(text)),
    )
