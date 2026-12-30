"""What every page shares: templates, the submitted form, and who is visiting.

A page function asks for what it needs in its parameters, and FastAPI fills it
in before the function runs:

    def settings(request: Request, me: Visitor = Depends(member)): ...

``current_visitor`` gives the person who is logged in, or None. ``member`` sends
everybody else to the login page.
"""

from __future__ import annotations

import hashlib
import logging
import os
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from accounts import lists
from accounts.database import DatabaseDown, find_database
from accounts.profile import FullProfile, read_profile
from accounts.users import SESSION_DAYS, User, find_session
from matching.matcher import KIND_LABELS
from utils.clock import ago, today_in_india
from web.logos import logo
from web.site import SiteStore

logger = logging.getLogger(__name__)

SITE_NAME = "Job Hunter"
SOURCE_CODE = "https://github.com/devtejasx/fresher-job-hunter"
# Vercel tells us our own address; WhatsApp and LinkedIn need it for a preview.
SITE_URL = f"https://{host}" if (host := os.getenv("VERCEL_PROJECT_PRODUCTION_URL")) else ""
WEB_DIR = Path(__file__).resolve().parent
MAX_FORM_BYTES = 64 * 1024      # a long pasted resume is ~10 KB
TONES = 6                       # background colours for company initials

ONLINE = bool(os.getenv("VERCEL"))
# "__Host-" makes browsers refuse the cookie unless it came over HTTPS from
# exactly this site. On this computer there is no HTTPS.
SESSION_COOKIE = "__Host-session" if ONLINE else "session"
NOTE_COOKIE = "note"
# Short messages shown once, on the page after something was done.
NOTES = {
    "welcome-back": "You are logged in.",
    "bye": "You are logged out.",
    "deleted": "Your account and everything in it is deleted.",
    "saved": "Saved.",
    "ready": "Your profile is ready. This is what you can apply to today.",
    "email": "Your email address is changed.",
    "password": "Your password is changed. Other devices are logged out.",
    "devices": "All other devices are logged out.",
    "job-saved": "Saved to My jobs.",
    "job-moved": "My jobs is up to date.",
    "job-removed": "Removed from My jobs.",
    "full": "That list is full. Remove something first.",
    "followed": "You follow this company now.",
    "unfollowed": "You no longer follow this company.",
}

templates = Jinja2Templates(directory=WEB_DIR / "templates")
templates.env.trim_blocks = templates.env.lstrip_blocks = True
store = SiteStore()
accounts = find_database()

# Changes whenever a design file changes, so browsers never keep an old one.
ASSET_VERSION = hashlib.sha256(
    b"".join(path.read_bytes() for path in sorted((WEB_DIR / "static").iterdir()) if path.suffix in (".css", ".js", ".svg"))
).hexdigest()[:10]


def tone(company: str) -> int:
    """A colour number for a company's initial: always the same for one company."""
    return hashlib.sha256(company.encode()).digest()[0] % TONES


templates.env.globals.update(site_name=SITE_NAME, site_url=SITE_URL, source_code=SOURCE_CODE, tone=tone, logo=logo, ago=ago,
                             kind_labels=KIND_LABELS, version=ASSET_VERSION, online=ONLINE)


# ------------------------------------------------------- who is visiting

@dataclass(frozen=True)
class Visitor:
    """Somebody who is logged in."""

    user: User
    profile: FullProfile
    session: str                # which of their browsers this is
    since: date | None = None   # the visit before today
    stages: dict[str, str] = field(default_factory=dict)       # opening id -> "saved", "applied" ...
    followed: set[str] = field(default_factory=set)            # company names


class LoginNeeded(Exception):
    """This page is only for people who are logged in."""


def current_visitor(request: Request) -> Visitor | None:
    """Reads the login cookie. Pages that work for everyone keep working when
    the accounts database does not answer; they just show no personal things."""
    token = request.cookies.get(SESSION_COOKIE, "")
    if not token or accounts is None:
        return None
    try:
        with accounts.open() as db:
            session = find_session(db, token, today_in_india())
            if session is None:                  # too old, or logged out from another device
                request.state.login_ended = True
                return None
            stages, followed = lists.stages(db, session.user.id), lists.followed(db, session.user.id)
    except DatabaseDown:
        request.state.accounts_down = True
        return None
    visitor = Visitor(session.user, read_profile(session.details), session.token, session.since, stages, followed)
    request.state.visitor = visitor             # for the menu on error pages
    return visitor


def member(request: Request, visitor: Visitor | None = Depends(current_visitor)) -> Visitor:
    if visitor is not None:
        return visitor
    if getattr(request.state, "accounts_down", False):
        raise DatabaseDown("no answer")
    raise LoginNeeded


def remember_login(response: Response, token: str) -> None:
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_DAYS * 24 * 3600, path="/",
                        secure=ONLINE, httponly=True, samesite="lax")


def forget_login(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/", secure=ONLINE, httponly=True, samesite="lax")


# ------------------------------------------------------- the submitted form

class Posted:
    """The fields of a submitted form, in the order they were sent."""

    def __init__(self, pairs: Iterable[tuple[str, str]] = ()) -> None:
        # Nobody types the character zero, and Postgres refuses to store it.
        self.pairs = [(name, value.replace("\0", "")) for name, value in pairs]

    def raw(self, name: str) -> str:
        """Exactly what was typed. For passwords."""
        return next((value for key, value in self.pairs if key == name), "")

    def get(self, name: str) -> str:
        return self.raw(name).replace("\r\n", "\n").strip()

    def all(self, name: str) -> list[str]:
        return [value.replace("\r\n", "\n").strip() for key, value in self.pairs if key == name]


async def read_bytes(request: Request, limit: int, too_large: str) -> bytes:
    """Read a posted body, refusing anything unreasonably large early."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise HTTPException(413, too_large)
    return bytes(body)


async def posted(request: Request) -> Posted:
    body = await read_bytes(request, MAX_FORM_BYTES, "That is more text than this form can take.")
    try:
        return Posted(parse_qsl(body.decode("utf-8"), keep_blank_values=True, max_num_fields=400))
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(400, "The form could not be read. Please try again.") from None


def comes_from_elsewhere(request: Request) -> bool:
    """Is another website trying to submit a form in the visitor's name?

    Browsers say where a request comes from, and a website cannot fake that.
    Programs without a browser send neither header, and hold nobody's cookies.
    """
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return False
    site = request.headers.get("sec-fetch-site")
    if site:
        return site not in ("same-origin", "none")
    origin = request.headers.get("origin")
    return bool(origin) and urlsplit(origin).netloc != request.headers.get("host")


def client_address(request: Request) -> str:
    """The visitor's network address, for counting tries. Never stored as it is."""
    if ONLINE:                                    # set by Vercel, visitors cannot fake it
        return request.headers.get("x-real-ip") or request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return request.client.host if request.client else ""


def safe_path(path: str) -> str:
    """Where to go after logging in: only pages of this site, never another one."""
    if (path.startswith("/") and not path.startswith(("//", "/\\")) and len(path) <= 300
            and path.isprintable() and "\\" not in path):
        return path
    return "/"


def wants_json(request: Request) -> bool:
    """Is it the page's script asking, rather than a plain form?"""
    return "application/json" in request.headers.get("accept", "")


# --------------------------------------------------------------- answering

def render(request: Request, template: str, visitor: Visitor | None = None, *,
           status: int = 200, **context: Any) -> HTMLResponse:
    note = NOTES.get(request.cookies.get(NOTE_COOKIE, ""))
    visitor = visitor or getattr(request.state, "visitor", None)
    login_ended = visitor is None and getattr(request.state, "login_ended", False)
    response = templates.TemplateResponse(request, template, {
        "today": today_in_india(),
        "visitor": visitor,
        # On an error page we have not looked who it is.
        "perhaps_member": SESSION_COOKIE in request.cookies and not login_ended,
        "accounts_on": accounts is not None,
        "accounts_down": getattr(request.state, "accounts_down", False),
        "path": request.url.path,
        "boards": len(store.current().companies),       # for the policies at the end of every page
        "note": note,
        **context,
    }, status_code=status)
    # Computers in colleges are shared: nobody should find these pages with "Back".
    response.headers["Cache-Control"] = "no-store" if visitor else "private, no-cache"
    if note:
        response.delete_cookie(NOTE_COOKIE, path="/")
    if login_ended:
        forget_login(response)
    return response


def go(path: str, note: str | None = None) -> Response:
    """Send the browser to another page, with a message to show there."""
    response = RedirectResponse(path, status_code=303, headers={"Cache-Control": "no-store"})
    if note:
        response.set_cookie(NOTE_COOKIE, note, max_age=60, path="/", secure=ONLINE, httponly=True, samesite="lax")
    return response


def go_to_login(request: Request) -> Response:
    """After logging in, people return to the page they wanted."""
    here = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    if request.method != "GET":
        here = "/"
    return go("/login" + (f"?{urlencode({'next': here})}" if here != "/" else ""))
