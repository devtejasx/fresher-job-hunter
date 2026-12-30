"""The website.

    python main.py web          run it on this computer

Where things are
----------------
* ``home.py``           the first page: quick check, or "your day" when logged in
* ``quick.py``          the quick check without an account
* ``browse.py``         openings, hiring companies, saved jobs
* ``world_pages.py``    the list of companies all over the world
* ``account.py``        sign up, log in, log out, settings
* ``profile_pages.py``  the profile
* ``pages.py``          what they all share

This file puts them together and guards the door: security headers, requests
sent by other websites, and pages for when something goes wrong.
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from accounts.database import DatabaseDown
from web import account, browse, home, pages, profile_pages, quick, world_pages
from web.pages import LoginNeeded, Visitor, current_visitor, go, go_to_login, render

app = FastAPI(title=pages.SITE_NAME, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=pages.WEB_DIR / "static"), name="static")
for part in (home, quick, account, profile_pages, browse, world_pages):
    app.include_router(part.router)

SECURITY_HEADERS = {
    # Only files from this address may run or load. The one script that is not ours is
    # Vercel's visit counter, which Vercel serves from this same address.
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; script-src 'self'; font-src 'self'; "
        "img-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'; "
        "frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",          # other sites never learn which page you came from
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}


@app.middleware("http")
async def guard(request: Request, call_next: Any) -> Response:
    if pages.comes_from_elsewhere(request):
        response: Response = PlainTextResponse("This form was sent from another website.", status_code=403)
    else:
        response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


@app.get("/privacy", response_class=HTMLResponse)
def privacy(request: Request, visitor: Visitor | None = Depends(current_visitor)) -> Response:
    return render(request, "privacy.html", visitor)


@app.get("/healthz")
def health() -> dict[str, Any]:
    snapshot = pages.store.current().snapshot
    return {"status": "ok" if snapshot.openings else "no openings yet",
            "openings": len(snapshot.openings),
            "refreshed_at": snapshot.refreshed_at.isoformat(timespec="seconds"),
            "accounts": accounts_status()}


def accounts_status() -> str:
    """"ok", "off" (no database set up) or "not reachable"."""
    if pages.accounts is None:
        return "off"
    try:
        with pages.accounts.open() as db:
            db.one("SELECT 1 AS fine")
    except DatabaseDown:
        return "not reachable"
    return "ok"


@app.get("/robots.txt")
def robots() -> PlainTextResponse:
    """Search engines may read the openings and companies, not every filter combination."""
    lines = ["User-agent: *", "Disallow: /jobs?", "Disallow: /companies?", "Disallow: /company-list?",
             "Disallow: /login", "Disallow: /signup",
             "Disallow: /forgot", "Disallow: /settings", "Disallow: /profile", "Disallow: /my-jobs"]
    return PlainTextResponse("\n".join(lines) + "\n", headers={"Cache-Control": "public, max-age=86400"})


# ------------------------------------------------- when something goes wrong

@app.exception_handler(LoginNeeded)
async def ask_to_log_in(request: Request, exc: LoginNeeded) -> Response:
    if pages.wants_json(request) or request.url.path == "/profile/resume":
        return JSONResponse({"error": "Please log in again.", "login": "/login"}, 401)
    return go_to_login(request)


@app.exception_handler(DatabaseDown)
async def accounts_down(request: Request, exc: DatabaseDown) -> Response:
    if pages.accounts is None:
        heading, detail = "Accounts are not open yet", "You can already check openings and look up companies without one."
    else:
        heading, detail = "We cannot reach your account", "This usually passes in a minute. Openings and companies still work."
    if pages.wants_json(request) or request.url.path == "/profile/resume":
        return JSONResponse({"error": f"{heading}. Please try again in a minute."}, 503)
    return render(request, "message.html", status=503, heading=heading, detail=detail, button=("/jobs", "See the openings"))


@app.exception_handler(StarletteHTTPException)
async def show_problem(request: Request, exc: StarletteHTTPException) -> Response:
    # The script reads these answers.
    if pages.wants_json(request) or request.url.path in ("/resume", "/count", "/profile/resume"):
        return JSONResponse({"error": str(exc.detail)}, exc.status_code)
    if exc.status_code == 405 and request.method == "GET":
        # Somebody opened the address of a form, like /settings/email: show the page it belongs to.
        return go(request.url.path.rstrip("/").rpartition("/")[0] or "/")
    heading = "This page does not exist" if exc.status_code == 404 else "That did not work"
    detail = ("The address may be mistyped, or the page has moved."
              if exc.status_code == 404 else str(exc.detail))
    return render(request, "message.html", status=exc.status_code, heading=heading, detail=detail,
                  button=("/", "Back to the first page"))
