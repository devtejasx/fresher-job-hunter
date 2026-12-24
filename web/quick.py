"""The quick check: matching openings without an account.

A visitor describes themselves, answers five questions or uploads a resume, and
sees matching openings. Nothing about them is stored or logged: the answers are
sent as POST, so they never appear in a web address, a browser history entry or
an access log.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import dataclass

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from matching.describe import read_description
from matching.matcher import KIND_LABELS, MatchResult, match
from matching.profile import Profile
from openings.companies import Company
from openings.places import CITIES
from openings.roles import ROLES
from openings.search import Search, search
from openings.skills import load_skills
from utils.clock import IST, ago, today_in_india
from web import pages
from web.form import MORE, FormValues, as_pairs, chips, read_form
from web.logos import logo, world_logo
from web.pages import Posted, Visitor, current_visitor, posted, read_bytes, render
from web.resume import MAX_RESUME_BYTES, RESUME_SECONDS, TOO_LARGE, ResumeError, text_from_pdf
from web.site import SiteData
from web.world_pages import MAIN_GROUPS, tiles, world

router = APIRouter()

NEWEST_SHOWN = 9
COMPANIES_SHOWN = 24            # full rows with 8, 6, 4 or 3 next to each other
ROLES_SHOWN = 12
CITIES_SHOWN = 9
EXAMPLES = (
    "Final year, Java and SQL, Bengaluru",
    "2026 graduate, React and Node.js, remote",
    "Internships, Python and machine learning",
)


def skill_groups_for(site: SiteData, chosen: list[str]) -> list[tuple[str, list[str]]]:
    """The skills on the form, plus any the visitor typed that are not on it."""
    everything = load_skills().groups
    return [(group, [*common, *(s for s in chosen if s in everything[group] and s not in common)])
            for group, common in site.skill_groups]


def _well_mixed(companies: tuple[Company, ...]) -> list[Company]:
    """A few companies from every field, for the start page."""
    fields: dict[str, list[Company]] = {}
    for company in companies:
        if company.openings and company.field:
            fields.setdefault(company.field, []).append(company)
    for group in fields.values():
        group.sort(key=lambda company: logo(company.name) is None)      # real logos first
    mixed = [group[at] for at in range(3) for group in fields.values() if at < len(group)]
    return mixed[:COMPANIES_SHOWN]


@dataclass(frozen=True)
class Browse:
    """The numbers under "Or just look around"."""

    roles: list[tuple[str, str, int]]          # key, name, openings
    cities: list[tuple[str, int]]
    freshers: int
    internships: int
    remote: int


def browse_numbers(site: SiteData) -> Browse:
    openings = site.snapshot.openings
    roles, cities = Counter(job.role for job in openings), Counter(city for job in openings for city in job.cities)
    return Browse(
        roles=[(key, ROLES[key], count) for key, count in roles.most_common(ROLES_SHOWN)],
        cities=cities.most_common(CITIES_SHOWN),
        # The same rules as on the openings page, so the numbers agree.
        freshers=len(search(site.entries, Search(years="0"), today_in_india())),
        internships=sum(job.kind == "internship" for job in openings), remote=sum(job.remote for job in openings))


def quick_page(request: Request, form: FormValues, result: MatchResult | None,
               visitor: Visitor | None = None) -> Response:
    today = today_in_india()
    site = pages.store.current()
    newest = []
    so_far = 0
    if result is None:
        everything = match(form.profile or Profile(), site.snapshot.openings, today)
        so_far = len(everything.fit) + len(everything.check)
        newest = sorted(everything.fit, key=lambda m: (m.opening.posted or m.opening.first_seen),
                        reverse=True)[:NEWEST_SHOWN]
    refreshed = site.snapshot.refreshed_at.astimezone(IST).date()
    choices = {
        "grad_years": range(today.year - 3, today.year + 4),
        # "General software" is included with Backend, Frontend and Full stack; it
        # gets its own circle only when a suggestion added it.
        "roles": {key: name for key, name in ROLES.items()
                  if key != "software" or key in form.roles},
        # A city added by a suggestion must be on the form, or the next change
        # would silently drop it.
        "cities": [*site.cities, *(c for c in form.cities if c in CITIES and c not in site.cities)],
        "skill_groups": skill_groups_for(site, form.skills),
        "kinds": {key: KIND_LABELS[key] for key in ("fulltime", "internship")},
    }
    return render(
        request, "results.html" if result else "start.html", visitor,
        status=422 if form.errors else 200,
        total=len(site.snapshot.openings), hiring=site.hiring, checked=ago(refreshed, today), choices=choices,
        form=form, result=result, chips=chips(form.profile) if form.profile else [], examples=EXAMPLES,
        max_resume_bytes=MAX_RESUME_BYTES, resume_too_large=TOO_LARGE, newest=newest, so_far=so_far, more=MORE,
        some_companies=_well_mixed(site.companies) if result is None else [], slugs=site.slugs,
        browse=browse_numbers(site) if result is None and site.snapshot.openings else None,
        world_tiles=[tile for tile in tiles() if tile.group.key in MAIN_GROUPS] if result is None else [],
        world_total=world.total, world_logo=world_logo,
        matching_companies=len(result.by_company()) if result else 0)


@router.post("/", response_class=HTMLResponse)
def matches(request: Request, form: Posted = Depends(posted),
            visitor: Visitor | None = Depends(current_visitor)) -> Response:
    values = read_form(form.pairs, today_in_india())
    result = None
    if values.profile is not None:
        result = match(values.profile, pages.store.current().snapshot.openings, today_in_india())
    response = quick_page(request, values, result, visitor)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/count")
def count(form: Posted = Depends(posted)) -> Response:
    """How many openings match so far, and what we understood."""
    values = read_form(form.pairs, today_in_india())
    if values.profile is None:
        return JSONResponse({"error": next(iter(values.errors.values()))}, status_code=422)
    result = match(values.profile, pages.store.current().snapshot.openings, today_in_india())
    return JSONResponse({
        "fit": len(result.fit), "check": len(result.check), "near": len(result.near),
        # Shown under the description box, so visitors see what we understood.
        "found": [chip.label for chip in chips(values.profile) if chip.drop] if values.about else [],
    }, headers={"Cache-Control": "no-store"})


@router.post("/resume")
async def resume(request: Request) -> Response:
    """Read a PDF sent as the request body. Nothing about it is kept."""
    data = await read_bytes(request, MAX_RESUME_BYTES, TOO_LARGE)
    try:
        text = await asyncio.wait_for(asyncio.to_thread(text_from_pdf, data), RESUME_SECONDS)
    except asyncio.TimeoutError:
        return JSONResponse({"error": "This PDF takes too long to read. Paste its text instead."}, 422)
    except ResumeError as exc:
        return JSONResponse({"error": str(exc)}, 422)
    found = read_description(text, today_in_india())
    if not found:
        return JSONResponse({"error": "We found no skills in this PDF. Describe yourself instead."}, 422)
    return JSONResponse({"fields": as_pairs(found)}, headers={"Cache-Control": "no-store"})
