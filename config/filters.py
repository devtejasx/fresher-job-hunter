"""Load and validate ``config/filters.toml``.

Each [section] of the TOML file becomes one small pydantic class, so a missing
section, a typo in a key, or a number where a list was expected is reported
clearly when the program starts - not halfway through a run.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

from config.settings import PROJECT_ROOT, ConfigError

DEFAULT_FILTERS_FILE: Path = PROJECT_ROOT / "config" / "filters.toml"


def _clean_phrases(values: list[str]) -> list[str]:
    """Lowercase, strip, and drop empty phrases."""
    return [v.strip().casefold() for v in values if v.strip()]


# A list of phrases that is automatically cleaned after validation.
PhraseList = Annotated[list[str], AfterValidator(_clean_phrases)]


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RoleRules(_Section):
    include: PhraseList = Field(min_length=1)
    exclude: PhraseList = Field(default_factory=list)
    seniority: PhraseList = Field(default_factory=list)


class LocationRules(_Section):
    accept: PhraseList = Field(min_length=1)
    remote: PhraseList = Field(default_factory=list)
    accept_remote_without_country: bool = True


class ExperienceRules(_Section):
    max_min_years: float = Field(default=0, ge=0, le=10)
    fresher_phrases: PhraseList = Field(default_factory=list)


class EducationRules(_Section):
    reject_cgpa_cutoff: bool = True


class SkillRules(_Section):
    target: PhraseList = Field(default_factory=list)


class FilterConfig(_Section):
    roles: RoleRules
    location: LocationRules
    experience: ExperienceRules
    education: EducationRules = EducationRules()
    skills: SkillRules = SkillRules()


def load_filter_config(path: Path = DEFAULT_FILTERS_FILE) -> FilterConfig:
    """Read and validate the filter rules.

    Raises:
        ConfigError: if the file is missing, not valid TOML, or has bad values.
    """
    try:
        with path.open("rb") as file:
            raw = tomllib.load(file)
    except FileNotFoundError:
        raise ConfigError(f"Filter file not found: {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path.name} is not valid TOML: {exc}") from None
    try:
        return FilterConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(f"{path.name}: {exc}") from None
