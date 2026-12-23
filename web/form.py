"""Turn a submitted form into a ``Profile``, and back into a filled-in form.

The browser sends everything as text. ``read_form`` keeps those texts, so the
page can show the form exactly as the visitor left it, even when something in
it is wrong. ``FormValues.profile`` is what the matcher uses.

Visitors can answer in three ways that all end up in the same fields: describe
themselves in a sentence (``about``), upload a resume, or tap the circles.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date

from pydantic import ValidationError

from matching.describe import Described, read_description
from matching.matcher import KIND_LABELS
from matching.profile import Profile
from openings.roles import ROLES
from openings.skills import load_skills

FIRST_LIMIT = 18          # openings shown per group before "Show more"
MORE = 36
MAX_LIMIT = 2000
LISTS = ("kinds", "roles", "skills", "cities")
SINGLES = ("grad_year", "cgpa", "years")
SKILL_CHIPS = 8

# What to tell the visitor when a field cannot be used.
_MESSAGES = {
    "cgpa": "CGPA is a number from 0 to 10. If you only have a percentage, leave this empty.",
    "grad_year": "Choose one of the years, or Other.",
    "years": "Choose how much experience you have.",
}
NOT_UNDERSTOOD = ("We could not find a skill, city or year in that. Try something like "
                  "\"2027 graduate, Python and React, Pune\", or answer the questions instead.")


@dataclass(frozen=True)
class Chip:
    """One answer shown above the results, with what removes it again."""

    label: str
    drop: str | None          # value of the "drop" button, None = cannot be removed


@dataclass
class FormValues:
    about: str = ""
    grad_year: str = ""
    cgpa: str = ""
    years: str = "0"
    kinds: list[str] = field(default_factory=list)
    roles: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    cities: list[str] = field(default_factory=list)
    remote: bool = False
    limit: int = FIRST_LIMIT
    unknown_skills: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    profile: Profile | None = None

    @property
    def answered(self) -> bool:
        """Has the visitor told us anything yet? (Fresher is the default.)"""
        return bool(self.grad_year or self.cgpa or self.years != "0" or self.kinds
                    or self.roles or self.skills or self.cities or self.remote)

    def add(self, found: Described) -> None:
        """Take over what a sentence or resume said."""
        if found.grad_year is not None:
            self.grad_year = str(found.grad_year)
        if found.cgpa is not None:
            self.cgpa = f"{found.cgpa:g}"
        if found.years is not None:
            self.years = f"{found.years:g}"
        for name in LISTS:
            mine: list[str] = getattr(self, name)
            mine += [value for value in getattr(found, name) if value not in mine]
        self.remote = self.remote or found.remote

    def drop(self, name: str, value: str) -> None:
        """Forget one answer (the x on a chip)."""
        if name in LISTS:
            setattr(self, name, [v for v in getattr(self, name) if v != value])
        elif name == "years":
            self.years = "0"
        elif name in ("grad_year", "cgpa"):
            setattr(self, name, "")
        elif name == "remote":
            self.remote = False


def read_form(pairs: Iterable[tuple[str, str]], today: date) -> FormValues:
    """Read the submitted fields. Unknown fields are ignored.

    When a sentence and a tapped answer disagree, the later one wins. The page's
    script puts whichever the visitor is using last.
    """
    values = FormValues()
    typed_skills = ""
    drops: list[tuple[str, str]] = []
    for name, value in pairs:
        value = value.strip()
        if name == "add":
            # A suggestion button: "cities:Hyderabad" ticks Hyderabad as well.
            name, _, value = value.partition(":")
        if name == "drop":
            target, _, value = value.partition(":")
            drops.append((target, value))
        elif name in LISTS:
            chosen: list[str] = getattr(values, name)
            if value and value not in chosen and len(chosen) < 100:
                chosen.append(value)
        elif name in SINGLES:
            if value and value != "0":            # "" and Fresher are the untouched form
                setattr(values, name, value[:20])
        elif name == "remote":
            values.remote = values.remote or bool(value)
        elif name == "about":
            values.about = value
            values.add(read_description(value, today))
        elif name == "more_skills":
            typed_skills = value
        elif name == "limit" and value.isdigit():
            values.limit = min(max(int(value), FIRST_LIMIT), MAX_LIMIT)

    # Typed or pasted skills become ticked skills; the text itself is dropped.
    typed, values.unknown_skills = load_skills().from_visitor(typed_skills)
    values.unknown_skills = values.unknown_skills[:8]
    values.skills = load_skills().canonical([*values.skills, *typed])
    if values.about and not values.answered:
        values.errors["about"] = NOT_UNDERSTOOD
    # Removals last: in a plain form the buttons arrive before the circles.
    for target, value in drops:
        values.drop(target, value)

    try:
        profile = Profile.model_validate({
            "grad_year": values.grad_year if values.grad_year != "other" else None,
            "cgpa": values.cgpa.replace(",", "."),
            "years": values.years or "0",
            "kinds": values.kinds, "roles": values.roles, "skills": values.skills,
            "cities": values.cities, "remote": values.remote,
        })
    except ValidationError as exc:
        for error in exc.errors():
            name = str(error["loc"][0])
            values.errors[name] = _MESSAGES.get(name, "This could not be read. Please choose again.")
    else:
        values.profile = None if values.errors else profile
    return values


def chips(profile: Profile) -> list[Chip]:
    """The visitor's answers as short labels, most important first."""
    years = profile.years
    found = [Chip("Fresher", None) if years < 1 else
             Chip(f"{years:g}{'+' if years >= 5 else ''} year{'' if years == 1 else 's'} of experience", "years:")]
    if profile.grad_year:
        found.insert(0, Chip(f"Class of {profile.grad_year}", "grad_year:"))
    if profile.cgpa is not None:
        found.append(Chip(f"CGPA {profile.cgpa:g}", "cgpa:"))
    found += [Chip(KIND_LABELS[kind], f"kinds:{kind}") for kind in profile.kinds]
    found += [Chip(ROLES[role], f"roles:{role}") for role in profile.roles]
    found += [Chip(city, f"cities:{city}") for city in profile.cities]
    if profile.remote:
        found.append(Chip("Remote", "remote:"))
    found += [Chip(skill, f"skills:{skill}") for skill in profile.skills[:SKILL_CHIPS]]
    if len(profile.skills) > SKILL_CHIPS:
        found.append(Chip(f"+{len(profile.skills) - SKILL_CHIPS} more skills", None))
    return found


def as_pairs(found: Described) -> list[tuple[str, str]]:
    """What a resume said, as form fields, for the script to fill in."""
    pairs = [(name, f"{getattr(found, name):g}" if name != "grad_year" else str(found.grad_year))
             for name in SINGLES if getattr(found, name) is not None]
    pairs += [(name, value) for name in LISTS for value in getattr(found, name)]
    return pairs + ([("remote", "yes")] if found.remote else [])
