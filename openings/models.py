"""The facts the website keeps about each opening, and the saved list of them."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from config.settings import PROJECT_ROOT
from utils.urls import normalize_url

logger = logging.getLogger(__name__)

DEFAULT_SNAPSHOT_FILE: Path = PROJECT_ROOT / "web" / "data" / "openings.json"

Kind = Literal["fulltime", "internship", "contract"]


def opening_id(url: str) -> str:
    """A short, stable id: the same job page always gets the same id."""
    return hashlib.sha256(normalize_url(url).encode()).hexdigest()[:12]


class Opening(BaseModel):
    """One software opening in India: facts only, never the company's own text.

    The page links to the company's site for the full description.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    board: str                      # where it came from, e.g. "greenhouse:groww"
    company: str
    title: str
    url: str
    role: str                       # a key of openings.roles.ROLES
    kind: Kind
    cities: list[str] = Field(default_factory=list)
    remote: bool = False
    min_years: float | None = None
    max_years: float | None = None
    years_basis: str = "unknown"    # see openings.requirements
    years_quote: str | None = None
    batches: list[int] = Field(default_factory=list)
    cgpa: float | None = None       # minimum, 10-point scale
    marks_quote: str | None = None
    college: str | None = None      # e.g. "Asks for IIT graduates"
    skills: list[str] = Field(default_factory=list)
    posted: date | None = None
    deadline: date | None = None
    first_seen: date
    changed: str = ""


class BoardStatus(BaseModel):
    """When a company's board was last read successfully."""

    name: str
    checked: date | None = None
    openings: int = 0
    problem: str | None = None      # why today's read failed, if it did


class Snapshot(BaseModel):
    """Everything the website needs, in one file."""

    facts_version: str              # which rules worked out the facts
    refreshed_at: datetime
    boards: dict[str, BoardStatus] = Field(default_factory=dict)
    openings: list[Opening] = Field(default_factory=list)


def load_snapshot(path: Path = DEFAULT_SNAPSHOT_FILE) -> Snapshot | None:
    """Read the saved list, or None if there is none yet (or it is unreadable)."""
    try:
        return Snapshot.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (ValidationError, ValueError) as exc:
        logger.error("%s cannot be read, starting a new one: %s", path.name, str(exc)[:200])
        return None


def save_snapshot(snapshot: Snapshot, path: Path = DEFAULT_SNAPSHOT_FILE) -> None:
    """Write the list safely: a crash half-way can never damage the old file.

    One opening per line, always in the same order, so git shows exactly which
    openings came and went each day.
    """
    head = snapshot.model_dump(mode="json", exclude={"openings"})
    openings = sorted(snapshot.openings, key=lambda o: (o.company.casefold(), o.title, o.id))
    rows = [json.dumps(o.model_dump(mode="json", exclude_defaults=True), ensure_ascii=False)
            for o in openings]
    text = json.dumps(head, ensure_ascii=False, indent=1)[:-2]
    text += ',\n "openings": [\n' + ",\n".join(rows) + "\n ]\n}\n"
    json.loads(text)  # never replace a good file with a broken one
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temporary, path)
