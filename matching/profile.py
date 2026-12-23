"""What a visitor tells the website about themselves.

Only things that change which openings they see are asked for. There is no
name, phone or email, because nothing here needs them. A profile lives for one
request: it is never stored and never written to a log.
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator

from openings.models import Kind
from openings.places import CITIES, city_from_text
from openings.roles import ROLES
from openings.skills import load_skills

MAX_SKILLS = 60


def _blank_to_none(value: Any) -> Any:
    """An empty form field arrives as "": treat it as not answered."""
    return None if isinstance(value, str) and not value.strip() else value


class Profile(BaseModel):
    """One visitor's details. Every field except experience may be left open;
    an open field never hides an opening."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    grad_year: Annotated[int | None, BeforeValidator(_blank_to_none)] = Field(
        default=None, ge=2010, le=2035)
    cgpa: Annotated[float | None, BeforeValidator(_blank_to_none)] = Field(
        default=None, ge=0, le=10)
    years: float = Field(default=0, ge=0, le=30)         # work experience
    kinds: tuple[Kind, ...] = ()                         # empty = any type of job
    roles: tuple[str, ...] = ()                          # empty = any role
    skills: tuple[str, ...] = ()
    cities: tuple[str, ...] = ()                         # empty = anywhere in India
    remote: bool = False

    @field_validator("roles")
    @classmethod
    def _known_roles(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        """Ignore anything that is not on the form instead of failing."""
        return tuple(key for key in ROLES if key in values)

    @field_validator("cities")
    @classmethod
    def _known_cities(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        wanted = {city_from_text(value) for value in values}
        return tuple(city for city in CITIES if city in wanted)

    @field_validator("skills")
    @classmethod
    def _known_skills(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(load_skills().canonical(values)[:MAX_SKILLS])

    @property
    def is_fresher(self) -> bool:
        return self.years < 1
