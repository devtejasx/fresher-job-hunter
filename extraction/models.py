"""The validated ``JobPosting`` model used by the rest of the application.

AI output can be messy: "Not specified" instead of null, dates in odd formats,
invented links, skills repeated twice. This model is the gatekeeper. Data that
gets past it is clean and trustworthy enough to filter, store and email.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from utils.urls import is_http_url

# Words an AI might write when it means "no value".
_EMPTY_MARKERS = {"", "n/a", "na", "none", "null", "not specified", "not mentioned", "unknown", "-"}

MAX_DESCRIPTION_CHARS = 20_000
MAX_SKILLS = 30
MAX_SKILL_CHARS = 40  # longer "skills" are whole sentences, not skill names


def _clean_optional_text(value: Any) -> Any:
    """Turn "", "N/A", "Not specified" etc. into None; strip whitespace."""
    if isinstance(value, str):
        stripped = value.strip()
        return None if stripped.casefold() in _EMPTY_MARKERS else stripped
    return value


class JobPosting(BaseModel):
    """One job opening, cleaned and validated."""

    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=2, max_length=200)
    company: str = Field(min_length=1, max_length=100)
    location: str | None = None
    experience_text: str | None = None
    min_experience_years: float | None = Field(default=None, ge=0, le=40)
    max_experience_years: float | None = Field(default=None, ge=0, le=40)
    employment_type: str | None = None
    skills: list[str] = Field(default_factory=list)
    academic_cutoff: str | None = None
    posted_date: date | None = None
    application_deadline: date | None = None
    summary: str | None = None
    description: str = ""
    apply_url: str
    source_url: str
    discovered_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator(
        "location", "experience_text", "employment_type", "summary",
        mode="before",
    )
    @classmethod
    def _empty_to_none(cls, value: Any) -> Any:
        return _clean_optional_text(value)

    @field_validator("academic_cutoff", mode="before")
    @classmethod
    def _cutoff_needs_a_number(cls, value: Any) -> Any:
        """A real cutoff has a number ('7 CGPA', '60%'). 'B.Tech in CS' does not."""
        value = _clean_optional_text(value)
        if isinstance(value, str) and not any(ch.isdigit() for ch in value):
            return None
        return value

    @field_validator("posted_date", "application_deadline", mode="before")
    @classmethod
    def _lenient_date(cls, value: Any) -> Any:
        """Accept YYYY-MM-DD; anything unreadable becomes None (unknown)."""
        value = _clean_optional_text(value)
        if isinstance(value, str):
            try:
                return date.fromisoformat(value[:10])
            except ValueError:
                return None
        return value

    @field_validator("skills", mode="before")
    @classmethod
    def _clean_skills(cls, value: Any) -> list[str]:
        """Strip, drop empties and case-insensitive duplicates, cap the count."""
        if not isinstance(value, list):
            return []
        cleaned: list[str] = []
        seen: set[str] = set()
        for skill in value:
            if not isinstance(skill, str):
                continue
            skill = skill.strip().rstrip(".")
            if skill and len(skill) <= MAX_SKILL_CHARS and skill.casefold() not in seen:
                seen.add(skill.casefold())
                cleaned.append(skill)
        return cleaned[:MAX_SKILLS]

    @field_validator("description", mode="before")
    @classmethod
    def _cap_description(cls, value: Any) -> Any:
        return value[:MAX_DESCRIPTION_CHARS] if isinstance(value, str) else value

    @field_validator("apply_url", "source_url")
    @classmethod
    def _must_be_web_url(cls, value: str) -> str:
        if not is_http_url(value):
            raise ValueError("must be an absolute http(s) URL")
        return value

    @model_validator(mode="after")
    def _check_experience_range(self) -> "JobPosting":
        """'3+ years' sometimes comes back as min=3, max=0. Drop the bad max."""
        if (
            self.min_experience_years is not None
            and self.max_experience_years is not None
            and self.max_experience_years < self.min_experience_years
        ):
            self.max_experience_years = None
        return self
