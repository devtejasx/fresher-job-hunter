"""Load the list of companies to check from ``config/companies.toml``.

Why TOML?  It is a simple, human-friendly config format, and Python 3.11+ can
read it with the built-in ``tomllib`` module, so no extra dependency is needed.

Why pydantic?  It checks every entry for us. ``extra="forbid"`` means a typo
such as ``carrers_url`` is reported as an error instead of being silently ignored.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from config.settings import PROJECT_ROOT, ConfigError
from utils.urls import is_http_url

DEFAULT_COMPANIES_FILE: Path = PROJECT_ROOT / "config" / "companies.toml"


class Company(BaseModel):
    """One company entry from companies.toml."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=100)
    careers_url: str | None = None
    enabled: bool = True
    wait_for_ms: int | None = Field(default=None, ge=0, le=30_000)

    @field_validator("careers_url")
    @classmethod
    def _check_url(cls, value: str | None) -> str | None:
        if value is not None and not is_http_url(value):
            raise ValueError("careers_url must start with http:// or https://")
        return value


def load_companies(
    path: Path = DEFAULT_COMPANIES_FILE, include_disabled: bool = False
) -> list[Company]:
    """Read, validate and return the companies from a TOML file.

    Args:
        path: The TOML file to read.
        include_disabled: If False (default), entries with ``enabled = false``
            are left out.

    Raises:
        ConfigError: If the file is missing, is not valid TOML, has an invalid
            entry, or lists the same company twice.
    """
    try:
        with path.open("rb") as file:  # tomllib requires binary mode
            raw = tomllib.load(file)
    except FileNotFoundError:
        raise ConfigError(f"Companies file not found: {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path.name} is not valid TOML: {exc}") from None

    entries = raw.get("companies", [])
    if not isinstance(entries, list):
        raise ConfigError(f"{path.name}: use [[companies]] blocks to list companies")

    companies: list[Company] = []
    seen_names: set[str] = set()
    for position, entry in enumerate(entries, start=1):
        try:
            company = Company.model_validate(entry)
        except ValidationError as exc:
            raise ConfigError(f"{path.name}, company #{position}: {exc}") from None
        key = company.name.casefold()
        if key in seen_names:
            raise ConfigError(f"{path.name}: company {company.name!r} is listed twice")
        seen_names.add(key)
        if company.enabled or include_disabled:
            companies.append(company)
    return companies
