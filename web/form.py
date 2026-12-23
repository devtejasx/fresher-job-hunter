"""Turn a submitted form into a ``Profile``, and back into a filled-in form.

The browser sends everything as text. ``read_form`` keeps those texts, so the
page can show the form exactly as the visitor left it, even when something in
it is wrong. ``FormValues.profile`` is what the matcher uses.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from pydantic import ValidationError

from matching.matcher import KIND_LABELS
from matching.profile import Profile
from openings.roles import ROLES
from openings.skills import load_skills

FIRST_LIMIT = 20          # openings shown per group before "Show more"
MAX_LIMIT = 2000

# What to tell the visitor when a field cannot be used.
_MESSAGES = {
    "cgpa": "CGPA is a number from 0 to 10. If you only have a percentage, leave this empty.",
    "grad_year": "Choose one of the years, or Other.",
    "years": "Choose how much experience you have.",
}


@dataclass
class FormValues:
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


def recap(profile: Profile) -> str:
    """One line that reminds visitors what they answered."""
    parts = []
    if profile.grad_year:
        parts.append(f"Class of {profile.grad_year}")
    parts.append("fresher" if profile.years < 1 else
                 f"{profile.years:g}{'+' if profile.years >= 5 else ''} year{'' if profile.years == 1 else 's'} of experience")
    if profile.kinds:
        parts.append(" or ".join(KIND_LABELS[kind].lower() for kind in profile.kinds))
    if profile.roles:
        parts.append(_short([ROLES[role] for role in profile.roles]))
    if profile.skills:
        parts.append(_short(profile.skills))
    places = [*profile.cities, *(["remote"] if profile.remote else [])]
    parts.append(_short(places) if places else "anywhere in India")
    text = ", ".join(parts)
    return text[0].upper() + text[1:]


def _short(items: Sequence[str], most: int = 3) -> str:
    extra = len(items) - most
    return " / ".join(items[:most]) + (f" +{extra}" if extra > 0 else "")


def read_form(pairs: Iterable[tuple[str, str]]) -> FormValues:
    """Read the submitted fields. Unknown fields are ignored."""
    values = FormValues()
    typed_skills = ""
    for name, value in pairs:
        value = value.strip()
        if name == "add":
            # A suggestion button: "cities:Hyderabad" ticks Hyderabad as well.
            name, _, value = value.partition(":")
        if name in ("kinds", "roles", "skills", "cities"):
            chosen: list[str] = getattr(values, name)
            if value and value not in chosen and len(chosen) < 100:
                chosen.append(value)
        elif name in ("grad_year", "cgpa", "years"):
            setattr(values, name, value[:20])
        elif name == "remote":
            values.remote = bool(value)
        elif name == "more_skills":
            typed_skills = value
        elif name == "limit" and value.isdigit():
            values.limit = min(max(int(value), FIRST_LIMIT), MAX_LIMIT)

    # Typed or pasted text becomes ticked skills; the text itself is dropped.
    found, values.unknown_skills = load_skills().from_visitor(typed_skills)
    values.unknown_skills = values.unknown_skills[:8]
    values.skills = load_skills().canonical([*values.skills, *found])

    try:
        values.profile = Profile.model_validate({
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
    return values
