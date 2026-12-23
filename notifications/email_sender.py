"""Send emails through Gmail's SMTP server, or save them as preview files.

Two senders with the same ``send(message)`` method:

* ``SmtpSender``   - really sends, over an encrypted connection (SSL/TLS).
* ``OutboxSender`` - writes ``.eml`` + ``.html`` files to ``data/outbox/``.
                     Used by ``--dry-run``: no password, nothing is sent.

Errors are sorted into two kinds:

* permanent (wrong password, address refused): retrying cannot help, so we
  stop at once with a clear message.
* temporary (network drop, timeout, Gmail "try again later" 4xx codes): we
  wait a little and retry a couple of times.

The password is only ever passed to ``smtp.login``. It is never logged, and
SMTP debug output (which would show it) is never switched on.
"""

from __future__ import annotations

import logging
import re
import smtplib
import ssl
import time
from collections.abc import Callable
from datetime import datetime
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from pathlib import Path
from typing import Protocol

from config.email_settings import EmailSettings
from config.settings import PROJECT_ROOT
from notifications.templates import RenderedEmail

logger = logging.getLogger(__name__)

OUTBOX_DIR = PROJECT_ROOT / "data" / "outbox"
SMTP_TIMEOUT_SECONDS = 30


class EmailError(Exception):
    """An email could not be sent. The message says what to do."""


class Sender(Protocol):
    def send(self, message: EmailMessage) -> None: ...


def build_message(rendered: RenderedEmail, settings: EmailSettings, now: datetime) -> EmailMessage:
    """Wrap a rendered email in proper headers, with text and HTML versions."""
    message = EmailMessage()
    message["Subject"] = rendered.subject
    message["From"] = f"Fresher Job Hunter <{settings.sender}>"
    message["To"] = settings.recipient
    message["Date"] = format_datetime(now)
    # Use the sender's domain so the ID does not reveal this computer's name.
    message["Message-ID"] = make_msgid(domain=settings.sender.rsplit("@", 1)[-1])
    message.set_content(rendered.text)
    message.add_alternative(rendered.html, subtype="html")
    return message


class SmtpSender:
    """Send through SMTP (Gmail by default) with retries for temporary errors."""

    def __init__(
        self,
        settings: EmailSettings,
        *,
        smtp_ssl_factory: Callable[..., smtplib.SMTP] = smtplib.SMTP_SSL,
        smtp_factory: Callable[..., smtplib.SMTP] = smtplib.SMTP,
        sleep: Callable[[float], None] = time.sleep,
        attempts: int = 3,
    ) -> None:
        if not settings.app_password:
            raise EmailError("No GMAIL_APP_PASSWORD set; use --dry-run to preview instead.")
        self._settings = settings
        self._smtp_ssl_factory = smtp_ssl_factory
        self._smtp_factory = smtp_factory
        self._sleep = sleep
        self._attempts = attempts

    def _connect(self) -> smtplib.SMTP:
        """Open an encrypted connection. 465 = SSL from the start; others = STARTTLS."""
        s = self._settings
        context = ssl.create_default_context()  # checks Gmail's certificate
        if s.smtp_port == 465:
            return self._smtp_ssl_factory(s.smtp_host, s.smtp_port, context=context,
                                          timeout=SMTP_TIMEOUT_SECONDS)
        smtp = self._smtp_factory(s.smtp_host, s.smtp_port, timeout=SMTP_TIMEOUT_SECONDS)
        try:
            smtp.starttls(context=context)
        except Exception:
            smtp.close()
            raise
        return smtp

    def _send_once(self, message: EmailMessage) -> None:
        smtp = self._connect()
        try:
            smtp.login(self._settings.sender, self._settings.app_password)
            smtp.send_message(message)
        finally:
            # Say goodbye politely. If the goodbye itself fails AFTER the email
            # was accepted, ignore it: raising here would cause a retry and you
            # would receive the same email twice.
            try:
                smtp.quit()
            except (OSError, smtplib.SMTPException):
                smtp.close()

    def send(self, message: EmailMessage) -> None:
        """Send ``message``.

        Raises:
            EmailError: on a permanent error, or when every attempt failed.
        """
        last_problem = "unknown error"
        for attempt in range(1, self._attempts + 1):
            try:
                self._send_once(message)
                logger.info("Email sent: %s", message["Subject"])
                return
            except smtplib.SMTPAuthenticationError:
                raise EmailError(
                    "Gmail rejected the login. Check GMAIL_ADDRESS, and use a 16-letter "
                    "App Password (https://myaccount.google.com/apppasswords), not your "
                    "normal password."
                ) from None
            except smtplib.SMTPRecipientsRefused:
                raise EmailError(
                    # Never name the address: this text goes into the log file.
                    "The mail server refused the recipient's address. Check ALERT_TO in .env."
                ) from None
            except smtplib.SMTPResponseException as exc:
                if not 400 <= exc.smtp_code < 500:      # 5xx = permanent
                    raise EmailError(f"Mail server refused the email: {exc.smtp_code}") from None
                last_problem = f"temporary server error {exc.smtp_code}"
            except (OSError, smtplib.SMTPException) as exc:
                # Network down, timeout, connection dropped (SMTPServerDisconnected).
                last_problem = f"{type(exc).__name__}: {exc}"
            if attempt < self._attempts:
                wait = 5 * attempt
                logger.warning("Email attempt %d failed (%s); retrying in %ds",
                               attempt, last_problem, wait)
                self._sleep(wait)
        raise EmailError(f"Could not send the email after {self._attempts} attempts "
                         f"({last_problem}). Check your internet connection.")


class OutboxSender:
    """Save emails as files instead of sending them (for previews and tests)."""

    def __init__(self, folder: Path = OUTBOX_DIR) -> None:
        self.folder = folder
        self.saved: list[Path] = []

    def send(self, message: EmailMessage) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        slug = re.sub(r"[^a-z0-9]+", "-", str(message["Subject"]).casefold()).strip("-")[:50]
        eml = self.folder / f"{stamp}-{slug}.eml"
        eml.write_bytes(bytes(message))
        html_part = message.get_body(preferencelist=("html",))
        if html_part is not None:
            eml.with_suffix(".html").write_text(html_part.get_content(), encoding="utf-8")
        self.saved.append(eml)
        logger.info("Preview saved (not sent): %s", eml.relative_to(PROJECT_ROOT)
                    if eml.is_relative_to(PROJECT_ROOT) else eml)
