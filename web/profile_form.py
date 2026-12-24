"""Read one section of the profile form, and show it again when something is wrong."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from accounts.profile import BACKLOGS, DEGREES, MAX_ENTRIES, FullProfile, Project, Work
from matching.matcher import KIND_LABELS
from openings.places import CITIES
from openings.roles import ROLES
from openings.skills import load_skills
from web.pages import Posted

MAX_SKILLS = 60
MAX_OTHER_SKILLS = 30
FIRST_YEAR, LAST_YEAR = 2010, 2035
EXPERIENCE = {"0": "Fresher", "1": "1 year", "2": "2 years", "3": "3 years", "4": "4 years", "5": "5 or more"}


@dataclass
class SectionForm:
    """What was sent for one section."""

    values: dict[str, Any]                           # what to show in the fields
    errors: dict[str, str] = field(default_factory=dict)
    profile: FullProfile | None = None               # the new profile, None while something is wrong


def as_values(profile: FullProfile) -> dict[str, Any]:
    """A profile as form fields: numbers become text, missing answers become ""."""
    values: dict[str, Any] = {}
    for name in FullProfile.model_fields:
        value = getattr(profile, name)
        if name in ("work", "projects"):
            value = [entry.model_dump() for entry in value]
        elif isinstance(value, tuple):
            value = list(value)
        elif value is None:
            value = ""
        elif isinstance(value, float):
            value = f"{value:g}"
        elif isinstance(value, int) and not isinstance(value, bool):
            value = str(value)
        values[name] = value
    return values


# ------------------------------------------------------- reading one answer
# Each reader returns a clean value or raises ValueError with a message for the page.

def _short(text: str, most: int) -> str:
    return " ".join(text.split())[:most]


def _long(text: str, most: int) -> str:
    lines = (" ".join(line.split()) for line in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()[:most]


def _number(text: str, most: float, message: str) -> float | None:
    text = text.replace(",", ".").replace("%", "").strip()
    if not text:
        return None
    if not re.fullmatch(r"\d{1,3}(?:\.\d{1,2})?", text) or float(text) > most:
        raise ValueError(message)
    return float(text)


def read_phone(text: str) -> str:
    """Indian numbers become "+91 98765 43210"; others keep their country code."""
    if not text:
        return ""
    digits = re.sub(r"\D", "", text)
    if re.sub(r"[\d\s()+.-]", "", text):
        raise ValueError("A phone number has only digits, like 98765 43210.")
    short = re.sub(r"^(?:0|91)(?=\d{10}$)", "", digits)
    if re.fullmatch(r"[6-9]\d{9}", short):
        return f"+91 {short[:5]} {short[5:]}"
    if text.startswith("+") and 8 <= len(digits) <= 15 and not digits.startswith("91"):
        return f"+{digits}"
    raise ValueError("Write all 10 digits, like 98765 43210. Outside India, start with + and the country code.")


def read_link(text: str) -> str:
    """A web address that is safe to put behind a link."""
    if not text:
        return ""
    # "example.com:80" is an address without "https://"; "javascript:..." is not one at all.
    has_scheme = re.match(r"[a-z][a-z0-9+-]*:", text, re.I)
    link = text if has_scheme else f"https://{text}"
    try:
        parts = urlsplit(link)
    except ValueError:
        parts = urlsplit("")
    if (parts.scheme not in ("http", "https") or "." not in parts.netloc or "@" in parts.netloc
            or len(link) > 300 or re.search(r"[\s<>\"\\]", link)):
        raise ValueError("Write a web address, like https://example.com.")
    return link


def read_github(text: str) -> str:
    if not text:
        return ""
    match = re.fullmatch(r"(?:https?://)?(?:www\.)?(?:github\.com/|@)?([a-z0-9][a-z0-9-]{0,38})(?:[/?#].*)?", text, re.I)
    if not match:
        raise ValueError("Write your GitHub username or address, like github.com/yourname.")
    return f"https://github.com/{match.group(1)}"


def read_linkedin(text: str) -> str:
    if not text:
        return ""
    match = re.fullmatch(r"(?:https?://)?(?:(?:[a-z]{2,3}\.)?linkedin\.com/in/|in/|@)?([\w%-]{3,100})(?:[/?#].*)?", text, re.I)
    if not match:
        raise ValueError("Copy the address of your LinkedIn profile, like linkedin.com/in/yourname.")
    return f"https://www.linkedin.com/in/{match.group(1)}"


# ------------------------------------------------------ reading one section

def _education(form: Posted, errors: dict[str, str]) -> dict[str, Any]:
    found: dict[str, Any] = {
        "degree": form.get("degree") if form.get("degree") in DEGREES else "",
        "branch": _short(form.get("branch"), 80),
        "college": _short(form.get("college"), 120),
        "grad_year": None,
        "backlogs": int(form.get("backlogs")) if form.get("backlogs") in map(str, BACKLOGS) else None,
    }
    year = form.get("grad_year")
    if year:
        if re.fullmatch(r"\d{4}", year) and FIRST_YEAR <= int(year) <= LAST_YEAR:
            found["grad_year"] = int(year)
        else:
            errors["grad_year"] = f"Write a year between {FIRST_YEAR} and {LAST_YEAR}."
    for name, most, message in (
        ("cgpa", 10, "CGPA is a number from 0 to 10. If you only have a percentage, leave this empty."),
        ("class12", 100, "Write a percentage from 0 to 100."),
        ("class10", 100, "Write a percentage from 0 to 100."),
    ):
        try:
            found[name] = _number(form.get(name), most, message)
        except ValueError as exc:
            errors[name] = str(exc)
    return found


def _skills(form: Posted, errors: dict[str, str]) -> dict[str, Any]:
    book = load_skills()
    typed, unknown = book.from_visitor(form.get("more_skills"))
    others = [_short(skill, 40) for skill in (*form.all("other_skills"), *unknown)]
    return {
        "skills": tuple(book.canonical([*form.all("skills"), *typed])[:MAX_SKILLS]),
        "other_skills": tuple(dict.fromkeys(skill for skill in others if skill))[:MAX_OTHER_SKILLS],
    }


def _entries(form: Posted, prefix: str, names: tuple[str, ...]) -> list[dict[str, str]]:
    """The fields of several jobs or projects, put back together one by one."""
    columns = [form.all(f"{prefix}_{name}") for name in names]
    rows = [dict(zip(names, values, strict=False)) for values in zip(*columns, strict=False)]
    return [row for row in rows if any(row.values())][:MAX_ENTRIES]


def _experience(form: Posted, errors: dict[str, str]) -> dict[str, Any]:
    work, projects = [], []
    for at, row in enumerate(_entries(form, "work", ("title", "company", "start", "end", "details"))):
        if not row["title"] and not row["company"]:
            errors[f"work-{at}"] = "Write what you did there, or the company."
        work.append(Work(title=_short(row["title"], 100), company=_short(row["company"], 100),
                         start=_short(row["start"], 20), end=_short(row["end"], 20),
                         details=_long(row["details"], 1500)))
    for at, row in enumerate(_entries(form, "project", ("name", "link", "details"))):
        link = row["link"]
        if not row["name"]:
            errors[f"project-{at}"] = "Give this project a name."
        try:
            link = read_link(link)
        except ValueError as exc:
            errors[f"project-{at}"] = str(exc)
        projects.append(Project(name=_short(row["name"], 100), link=link[:300], details=_long(row["details"], 1500)))
    years = form.get("years")
    return {"years": float(years) if years in EXPERIENCE else 0, "work": tuple(work), "projects": tuple(projects)}


def _wishes(form: Posted, errors: dict[str, str]) -> dict[str, Any]:
    kinds, roles, cities = form.all("kinds"), form.all("roles"), form.all("cities")
    return {
        "kinds": tuple(kind for kind in KIND_LABELS if kind in kinds and kind != "contract"),
        "roles": tuple(role for role in ROLES if role in roles),
        "cities": tuple(city for city in CITIES if city in cities),
        "remote": bool(form.get("remote")),
    }


def _contact(form: Posted, errors: dict[str, str]) -> dict[str, Any]:
    found = {
        "headline": _short(form.get("headline"), 120),
        "city": _short(form.get("city"), 80),
        "about": _long(form.get("about"), 1000),
    }
    readers: dict[str, Callable[[str], str]] = {
        "phone": read_phone, "github": read_github, "linkedin": read_linkedin, "website": read_link, "resume": read_link}
    for name, reader in readers.items():
        try:
            found[name] = reader(form.get(name))
        except ValueError as exc:
            errors[name] = str(exc)
    return found


_READERS = {"education": _education, "skills": _skills, "experience": _experience, "wishes": _wishes,
            "contact": _contact}


def read_section(section: str, form: Posted, old: FullProfile) -> SectionForm:
    """The profile with this section replaced by what was sent."""
    errors: dict[str, str] = {}
    found = _READERS[section](form, errors)
    values = as_values(old.model_copy(update=found))
    # A field that could not be read shows exactly what was typed.
    for name in errors:
        if name in values:
            values[name] = form.get(name)
    if section == "experience" and errors:
        values["projects"] = _entries(form, "project", ("name", "link", "details"))
    return SectionForm(values, errors, None if errors else old.model_copy(update=found))
