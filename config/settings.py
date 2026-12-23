"""Load and validate application settings from environment variables.

Why this file exists
--------------------
Secrets (like API keys) must never be written inside source code. Instead we
keep them in a ``.env`` file that git ignores. This module is the ONE place in
the project that reads those values, checks they look sensible, and hands the
rest of the program a clean, typed ``Settings`` object.

Every other module does::

    from config.settings import get_settings
    settings = get_settings()
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# The project root is the folder that contains this "config" folder.
PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent

VALID_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


class ConfigError(Exception):
    """Raised when a required setting is missing or invalid."""


def mask_secret(secret: str) -> str:
    """Return a safe-to-print version of a secret, e.g. ``fc-1a...9z``.

    We use this whenever we want to show *which* key is loaded without
    revealing the key itself in the terminal or in log files.
    """
    if len(secret) <= 8:
        return "***"
    return f"{secret[:5]}...{secret[-2:]}"


@dataclass(frozen=True)
class Settings:
    """All configuration values the application needs.

    ``frozen=True`` makes the object read-only after creation, so no part of
    the program can accidentally change a setting while it is running.
    """

    # repr=False stops the real key from appearing if someone prints Settings.
    firecrawl_api_key: str = field(repr=False)
    log_level: str = "INFO"
    # Seconds to wait between two Firecrawl requests (politeness + rate limits).
    request_delay_seconds: float = 3.0
    # Hard stop: never spend more Firecrawl credits than this in one run.
    max_credits_per_run: int = 150
    # How many job detail pages to open per company in one run.
    max_jobs_per_company: int = 3
    # Where the SQLite database file lives (Phase 4).
    database_path: Path = PROJECT_ROOT / "data" / "jobs.db"

    @property
    def masked_firecrawl_key(self) -> str:
        """The API key with most characters hidden, safe for logs."""
        return mask_secret(self.firecrawl_api_key)


def _read_int(name: str, default: int, minimum: int) -> int:
    """Read a whole-number setting, falling back to ``default`` if unset."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a whole number, got {raw!r}") from None
    if value < minimum:
        raise ConfigError(f"{name} must be at least {minimum}, got {value}")
    return value


def _read_float(name: str, default: float, minimum: float) -> float:
    """Read a decimal-number setting, falling back to ``default`` if unset."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from None
    if value < minimum:
        raise ConfigError(f"{name} must be at least {minimum}, got {value}")
    return value


def resolve_database_path(env_file: Path | None = None) -> Path:
    """Return DATABASE_PATH from .env, or ``data/jobs.db`` if unset.

    A relative path is taken relative to the project folder, so the program
    finds the same database no matter which folder you run it from. This needs
    no API key, so offline commands (``--list``, ``--from-file``) can use it.
    """
    load_dotenv(env_file or PROJECT_ROOT / ".env")
    raw = os.getenv("DATABASE_PATH", "").strip()
    if not raw:
        return PROJECT_ROOT / "data" / "jobs.db"
    path = Path(raw).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path


def get_settings(env_file: Path | None = None) -> Settings:
    """Read the ``.env`` file and environment, validate, and return Settings.

    Args:
        env_file: Optional path to a specific .env file (useful in tests).
            Defaults to ``<project root>/.env``.

    Raises:
        ConfigError: If a required value is missing or looks wrong.
    """
    load_dotenv(env_file or PROJECT_ROOT / ".env")

    api_key = os.getenv("FIRECRAWL_API_KEY", "").strip()
    if not api_key or api_key == "fc-your-key-here":
        raise ConfigError(
            "FIRECRAWL_API_KEY is not set. Copy .env.example to .env and paste "
            "your key from https://www.firecrawl.dev/app/api-keys"
        )
    if not api_key.startswith("fc-"):
        raise ConfigError(
            "FIRECRAWL_API_KEY should start with 'fc-'. Check you copied the "
            "whole key with no quotes or spaces."
        )

    log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper()
    if log_level not in VALID_LOG_LEVELS:
        raise ConfigError(
            f"LOG_LEVEL must be one of {sorted(VALID_LOG_LEVELS)}, got {log_level!r}"
        )

    return Settings(
        firecrawl_api_key=api_key,
        log_level=log_level,
        request_delay_seconds=_read_float("REQUEST_DELAY_SECONDS", 3.0, minimum=0.0),
        max_credits_per_run=_read_int("MAX_CREDITS_PER_RUN", 150, minimum=1),
        max_jobs_per_company=_read_int("MAX_JOBS_PER_COMPANY", 3, minimum=0),
        database_path=resolve_database_path(env_file),
    )
