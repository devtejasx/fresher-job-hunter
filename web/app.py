"""The website: a visitor fills in the form, the page shows matching openings.

    python main.py web          run it on this computer

Pages
-----
* ``GET  /``        the form and the newest openings for freshers
* ``POST /``        the same page with the visitor's matches
* ``POST /count``   how many openings match so far (the live number on the form)
* ``GET  /healthz`` for uptime checks

Privacy: the form is read, used once and forgotten. It is sent as POST, so it
never appears in a web address, a browser history entry or an access log.
Nothing about a visitor is stored or logged here.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from matching.matcher import KIND_LABELS, MatchResult, match
from matching.profile import Profile
from openings.places import CITIES
from openings.roles import ROLES
from openings.skills import load_skills
from utils.clock import IST, ago, today_in_india
from web.form import FormValues, read_form, recap
from web.site import SiteStore

logger = logging.getLogger(__name__)

SITE_NAME = "Fresher Job Hunter"
WEB_DIR = Path(__file__).resolve().parent
MAX_FORM_BYTES = 64 * 1024      # a long pasted resume is ~10 KB
NEWEST_SHOWN = 8

app = FastAPI(title=SITE_NAME, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")
templates = Jinja2Templates(directory=WEB_DIR / "templates")
templates.env.trim_blocks = templates.env.lstrip_blocks = True
store = SiteStore()

# Changes whenever a design file changes, so browsers never keep an old one.
ASSET_VERSION = hashlib.sha256(
    b"".join((WEB_DIR / "static" / name).read_bytes() for name in ("site.css", "site.js"))
).hexdigest()[:10]

SECURITY_HEADERS = {
    # Only this site's own files may run or load; nothing third-party, ever.
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; script-src 'self'; font-src 'self'; "
        "img-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'; "
        "frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


@app.middleware("http")
async def add_security_headers(request: Request, call_next: Any) -> Response:
    response: Response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


async def read_body(request: Request) -> FormValues:
    """Read the posted form, refusing anything unreasonably large."""
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_FORM_BYTES:
            raise HTTPException(413, "That is more text than this form can take.")
    try:
        pairs = parse_qsl(body.decode("utf-8"), keep_blank_values=True, max_num_fields=400)
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(400, "The form could not be read. Please try again.") from None
    return read_form(pairs)


def render(request: Request, form: FormValues, result: MatchResult | None) -> HTMLResponse:
    today = today_in_india()
    site = store.current()
    newest = []
    so_far = 0
    if result is None:
        everything = match(form.profile or Profile(), site.snapshot.openings, today)
        so_far = len(everything.fit) + len(everything.check)
        newest = sorted(everything.fit, key=lambda m: (m.opening.posted or m.opening.first_seen),
                        reverse=True)[:NEWEST_SHOWN]
    refreshed = site.snapshot.refreshed_at.astimezone(IST).date()
    return templates.TemplateResponse(request, "page.html", {
        "site_name": SITE_NAME,
        "version": ASSET_VERSION,
        "total": len(site.snapshot.openings),
        "companies": site.companies,
        "checked": ago(refreshed, today),
        "today": today,
        "grad_years": range(today.year - 3, today.year + 4),
        # "General software" is included with Backend, Frontend and Full stack; it
        # gets its own circle only when a suggestion added it.
        "roles": {key: name for key, name in ROLES.items()
                  if key != "software" or key in form.roles},
        # A city added by a suggestion must be on the form, or the next change
        # would silently drop it.
        "cities": [*site.cities, *(c for c in form.cities if c in CITIES and c not in site.cities)],
        "skill_groups": _with_chosen(site.skill_groups, form.skills),
        "kinds": {key: KIND_LABELS[key] for key in ("fulltime", "internship")},
        "form": form,
        "result": result,
        "newest": newest,
        "so_far": so_far,
        "recap": recap(form.profile) if form.profile else "",
        "ago": ago,
        "kind_labels": KIND_LABELS,
    })


def _with_chosen(
    groups: tuple[tuple[str, tuple[str, ...]], ...], chosen: list[str]
) -> list[tuple[str, list[str]]]:
    """The skills on the form, plus any the visitor typed that are not on it."""
    everything = load_skills().groups
    return [(group, [*common, *(s for s in chosen if s in everything[group] and s not in common)])
            for group, common in groups]


@app.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
    response = render(request, FormValues(), None)
    # The empty form is the same for everyone, so it may be cached briefly.
    response.headers["Cache-Control"] = "public, max-age=60, s-maxage=300"
    return response


@app.post("/", response_class=HTMLResponse)
async def matches(request: Request) -> HTMLResponse:
    form = await read_body(request)
    result = None
    if form.profile is not None:
        result = match(form.profile, store.current().snapshot.openings, today_in_india())
    response = render(request, form, result)
    response.headers["Cache-Control"] = "no-store"
    if form.errors:
        response.status_code = 422
    return response


@app.post("/count")
async def count(request: Request) -> JSONResponse:
    form = await read_body(request)
    if form.profile is None:
        return JSONResponse({"error": next(iter(form.errors.values()))}, status_code=422)
    result = match(form.profile, store.current().snapshot.openings, today_in_india())
    return JSONResponse({"fit": len(result.fit), "check": len(result.check),
                         "near": len(result.near)}, headers={"Cache-Control": "no-store"})


@app.get("/healthz")
def health() -> dict[str, Any]:
    snapshot = store.current().snapshot
    return {"status": "ok" if snapshot.openings else "no openings yet",
            "openings": len(snapshot.openings),
            "refreshed_at": snapshot.refreshed_at.isoformat(timespec="seconds")}


@app.exception_handler(StarletteHTTPException)
async def show_problem(request: Request, exc: StarletteHTTPException) -> HTMLResponse:
    heading = "This page does not exist" if exc.status_code == 404 else "That did not work"
    detail = ("The address may be mistyped, or the page has moved."
              if exc.status_code == 404 else str(exc.detail))
    return templates.TemplateResponse(request, "message.html", {
        "site_name": SITE_NAME, "version": ASSET_VERSION, "heading": heading, "detail": detail,
    }, status_code=exc.status_code)
