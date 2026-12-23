"""Find "how many years of experience" a job asks for, using regular expressions.

The AI already gives us ``min_experience_years``. Why parse again?
  * Defence in depth: AI answers are usually right, but not always.
  * Explainability: we can show the exact words, e.g. "found '3+ years'".
  * Some fields come back null while the text clearly says "2-4 years".

A regular expression ("regex") is a pattern for searching text. For example
``(\\d{1,2})\\s*\\+\\s*years?`` means: 1-2 digits, optional spaces, a "+",
optional spaces, then "year" or "years". It matches "3+ years" and "10 + year".
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Building blocks. (?<![\d.]) = "not preceded by a digit or dot", so the "26"
# inside "2026" is never read as a number of years.
_NUM = r"(?<![\d.])(\d{1,2}(?:\.\d+)?)"
_YEARS = r"(?:years?|yrs?)"
_DASH = r"(?:-|–|—|to)"

# Each pattern: (regex, has_maximum). Order does not matter; the EARLIEST match
# in the text wins, because the first requirement stated is normally the main one.
_PATTERNS: list[tuple[re.Pattern[str], bool]] = [
    # "0-2 years", "2 to 4 yrs", "0–1 years"
    (re.compile(rf"{_NUM}\s*{_DASH}\s*{_NUM}\s*\+?\s*{_YEARS}", re.I), True),
    # "3+ years", "5 + yrs"
    (re.compile(rf"{_NUM}\s*\+\s*{_YEARS}", re.I), False),
    # "minimum 2 years", "at least 1 year", "min. of 3 yrs"
    (re.compile(rf"(?:minimum|min\.?|at\s*least)\s*(?:of\s*)?{_NUM}\s*\+?\s*{_YEARS}", re.I), False),
    # "2 years or more", "3 yrs and above"
    (re.compile(rf"{_NUM}\s*{_YEARS}\s*(?:or\s+more|and\s+above|plus)", re.I), False),
    # "2 years of relevant experience", "3 years' experience"
    (re.compile(rf"{_NUM}\s*{_YEARS}['’]?\s+(?:of\s+)?(?:[a-z/&-]+\s+){{0,4}}?experience", re.I),
     False),
]

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
_EXPERIENCE_WORD = re.compile(r"experience|\bexp\b", re.I)


@dataclass(frozen=True)
class ExperienceMatch:
    """A requirement found in text."""

    min_years: float
    max_years: float | None
    snippet: str  # the exact words that matched, for explanations


def parse_experience(text: str | None) -> ExperienceMatch | None:
    """Return the first experience requirement stated in ``text``, if any.

    >>> parse_experience("0-2 years of experience").min_years
    0.0
    >>> parse_experience("We are 10 years old") is None   # "old" is not a requirement
    True
    """
    if not text:
        return None
    best: tuple[int, ExperienceMatch] | None = None
    for pattern, has_max in _PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        low = float(match.group(1))
        high = float(match.group(2)) if has_max else None
        if high is not None and high < low:
            high = None
        found = ExperienceMatch(low, high, match.group(0).strip())
        if best is None or match.start() < best[0]:
            best = (match.start(), found)
    return best[1] if best else None


def parse_experience_from_description(description: str | None) -> ExperienceMatch | None:
    """Like ``parse_experience`` but only reads sentences that mention experience.

    A long description also says things like "founded 12 years ago" or
    "serving 5+ years of customers"; only sentences containing the word
    "experience" are trusted.
    """
    if not description:
        return None
    for sentence in _SENTENCE_SPLIT.split(description):
        if _EXPERIENCE_WORD.search(sentence):
            found = parse_experience(sentence)
            if found:
                return found
    return None
