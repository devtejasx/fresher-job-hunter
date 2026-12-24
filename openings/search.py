"""Search all openings, like the search box of any job site."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from filters.text import normalize
from openings.models import Opening
from openings.places import city_from_text
from openings.requirements import FRESHER
from openings.roles import ROLES
from openings.skills import load_skills

KIND_WORDS = {"fulltime": "full-time full time job", "internship": "internship intern", "contract": "contract"}
# Experience choices: the most years an opening may ask for.
YEARS = {"0": "Fresher", "1": "Up to 1 year", "2": "Up to 2 years", "3": "Up to 3 years", "5": "Up to 5 years"}
POSTED = {"7": "Past week", "30": "Past month"}
MAX_WORDS = 8

_WORDS = re.compile(r"[a-z0-9+#.]+")
# Words that say nothing about which opening is meant.
_FILLER = frozenset("a an and at for in jobs job of on opening openings or role roles the to with".split())
# Companies use these for the same thing.
_SAME = (
    ("developer", "engineer", "sde", "swe", "programmer"),
    ("intern", "internship", "trainee", "apprentice"),
    ("frontend", "front end"), ("backend", "back end"), ("fullstack", "full stack"),
    ("qa", "test", "quality"), ("ml", "machine learning"),
)


@dataclass(frozen=True)
class Search:
    """What somebody is looking for. Empty means "any"."""

    text: str = ""
    cities: tuple[str, ...] = ()
    remote: bool = False
    roles: tuple[str, ...] = ()
    kinds: tuple[str, ...] = ()
    years: str = ""
    posted: str = ""

    @property
    def filters(self) -> int:
        """How many filters are on, without the search box."""
        return (len(self.cities) + self.remote + len(self.roles) + len(self.kinds)
                + bool(self.years) + bool(self.posted))


@dataclass(frozen=True)
class Entry:
    """One opening, prepared for the search box."""

    job: Opening
    title: str
    text: str                 # everything we look through, in small letters


def prepare(job: Opening) -> Entry:
    parts = [job.title, job.company, ROLES.get(job.role, ""), KIND_WORDS[job.kind], *job.cities, *job.skills]
    if job.remote:
        parts.append("remote work from home")
    if job.years_basis == FRESHER:
        parts.append("fresher")
    return Entry(job, f" {normalize(job.title)} ", f" {normalize(' '.join(parts))} ")


def _wanted(text: str) -> list[tuple[str, ...]]:
    """For each word typed, the spellings that count: "reactjs" also means "react",
    "bangalore" also means "bengaluru"."""
    wanted = []
    text = normalize(text)
    for group in _SAME:                          # "front end" is one word: "frontend"
        for name in group:
            if " " in name:
                text = re.sub(rf"\b{name}\b", group[0], text)
    for word in _WORDS.findall(text):
        word = word.strip(".")
        if not word or word in _FILLER:
            continue
        also = [*load_skills().canonical([word]), city_from_text(word) or "",
                *(same for group in _SAME if word in group for same in group)]
        wanted.append(tuple(dict.fromkeys(normalize(name) for name in (word, *also) if name)))
    return wanted[:MAX_WORDS]


def _found(spellings: tuple[str, ...], text: str) -> bool:
    """Words are found from their start: "dev" finds "developer", but "ai" does not
    find "maintain". One or two letters must be the whole word."""
    return any((f" {word} " if len(word) <= 2 else f" {word}") in text for word in spellings)


def search(entries: Iterable[Entry], wish: Search, today: date) -> list[Opening]:
    """The openings that meet every part of ``wish``.

    They keep the order of ``entries``, except that openings with the words in
    their title come before those that only mention them.
    """
    words = _wanted(wish.text)
    most_years = float(wish.years) if wish.years in YEARS else None
    most_days = int(wish.posted) if wish.posted in POSTED else None
    found = []
    for entry in entries:
        job = entry.job
        if job.deadline is not None and job.deadline < today:
            continue
        if wish.kinds and ("fulltime" if job.kind == "contract" else job.kind) not in wish.kinds:
            continue
        if wish.roles and job.role not in wish.roles:
            continue
        if (wish.cities or wish.remote) and not (
                (wish.remote and job.remote) or set(job.cities) & set(wish.cities)):
            continue
        if most_years is not None and (job.min_years is None or job.min_years > most_years):
            continue
        if most_days is not None and (today - (job.posted or job.first_seen)).days > most_days:
            continue
        if all(_found(spellings, entry.text) for spellings in words):
            found.append((sum(_found(spellings, entry.title) for spellings in words), job))
    found.sort(key=lambda pair: -pair[0])
    return [job for _, job in found]
