"""Email settings (Phase 5), read from ``.env``.

Kept separate from ``config/settings.py`` on purpose: sending an email needs
NO Firecrawl key, and scraping needs NO email password. Each part of the
program loads only the secrets it really uses.

Gmail needs an **App Password**, not your normal password:
  1. Turn on 2-Step Verification for your Google account.
  2. Open https://myaccount.google.com/apppasswords and create one.
  3. Google shows 16 letters like ``abcd efgh ijkl mnop``. Paste them into
     ``.env`` as GMAIL_APP_PASSWORD (spaces are fine, they are removed).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from config.settings import PROJECT_ROOT, ConfigError

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PLACEHOLDER_ADDRESSES = {"you@gmail.com", "your-address@gmail.com"}
# Address used only for --dry-run previews when no real address is configured.
PREVIEW_ADDRESS = "preview@example.com"

ALLOWED_ALERT_VERDICTS = ("eligible", "unknown")
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


@dataclass(frozen=True)
class EmailSettings:
    """Everything needed to send alert emails."""

    sender: str
    recipient: str
    app_password: str = field(default="", repr=False)  # never printed
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 465
    alert_verdicts: tuple[str, ...] = ("eligible",)
    max_jobs_per_email: int = 20
    digest_when_empty: bool = True


def _read_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().casefold()
    if not raw:
        return default
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    raise ConfigError(f"{name} must be true or false, got {raw!r}")


def _read_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a whole number, got {raw!r}") from None
    if not minimum <= value <= maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}, got {value}")
    return value


def _read_address(name: str) -> str | None:
    raw = os.getenv(name, "").strip()
    if not raw or raw.casefold() in _PLACEHOLDER_ADDRESSES:
        return None
    if not _EMAIL_RE.match(raw):
        raise ConfigError(f"{name} in .env does not look like an email address")
    return raw


def get_email_settings(
    env_file: Path | None = None, *, require_credentials: bool = True
) -> EmailSettings:
    """Read and validate the email settings.

    Args:
        env_file: a specific .env file (tests); defaults to the project's .env.
        require_credentials: False for ``--dry-run`` previews, which never
            connect to Gmail and so need no address or password.

    Raises:
        ConfigError: if a value is missing or looks wrong.
    """
    load_dotenv(env_file or PROJECT_ROOT / ".env")

    sender = _read_address("GMAIL_ADDRESS")
    recipient = _read_address("ALERT_TO") or sender
    # Google shows the App Password in groups of 4; remove the spaces.
    password = re.sub(r"\s+", "", os.getenv("GMAIL_APP_PASSWORD", ""))

    if require_credentials:
        if sender is None:
            raise ConfigError("GMAIL_ADDRESS is not set in .env (the Gmail account that sends alerts).")
        if not password:
            raise ConfigError(
                "GMAIL_APP_PASSWORD is not set in .env. Create a 16-letter App Password at "
                "https://myaccount.google.com/apppasswords (your normal password will NOT work)."
            )
        if len(password) != 16:
            raise ConfigError(
                f"GMAIL_APP_PASSWORD should be 16 letters (got {len(password)} characters "
                "after removing spaces). Use an App Password, not your normal password."
            )

    verdicts = tuple(
        v.strip().casefold() for v in os.getenv("ALERT_VERDICTS", "eligible").split(",") if v.strip()
    )
    unknown = [v for v in verdicts if v not in ALLOWED_ALERT_VERDICTS]
    if not verdicts or unknown:
        raise ConfigError(
            f"ALERT_VERDICTS must be 'eligible' or 'eligible,unknown', got {os.getenv('ALERT_VERDICTS')!r}"
        )

    return EmailSettings(
        sender=sender or PREVIEW_ADDRESS,
        recipient=recipient or PREVIEW_ADDRESS,
        app_password=password,
        smtp_host=os.getenv("SMTP_HOST", "smtp.gmail.com").strip() or "smtp.gmail.com",
        smtp_port=_read_int("SMTP_PORT", 465, minimum=1, maximum=65535),
        alert_verdicts=tuple(dict.fromkeys(verdicts)),
        max_jobs_per_email=_read_int("MAX_JOBS_PER_EMAIL", 20, minimum=1, maximum=100),
        digest_when_empty=_read_bool("DIGEST_WHEN_EMPTY", True),
    )
