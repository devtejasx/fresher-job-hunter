"""The profile: look at it, fill it in step by step, change one section."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from accounts.profile import (
    BACKLOGS,
    DEGREES,
    SECTIONS,
    FullProfile,
    missing,
    percent_complete,
    ready_to_paste,
    save_profile,
)
from accounts.resume_reader import fill_from_resume
from matching.matcher import KIND_LABELS
from openings.places import CITIES
from openings.roles import ROLES
from utils.clock import today_in_india
from web import pages
from web.account import database
from web.pages import Posted, Visitor, go, member, posted, read_bytes, render
from web.profile_form import EXPERIENCE, as_values, read_section
from web.quick import skill_groups_for
from web.resume import MAX_RESUME_BYTES, RESUME_SECONDS, TOO_LARGE, ResumeError, read_pdf

router = APIRouter()
STEPS = list(SECTIONS)
NEEDED = {"education": "Choose the year you graduate. Many openings are for one batch only.",
          "skills": "Add at least one skill, so we can compare you with the openings."}


def first_step(profile: FullProfile) -> str | None:
    """Where a new profile still has to be filled in before it can be used."""
    if profile.can_match:
        return None
    return "education" if profile.grad_year is None else "skills"


def step_path(section: str) -> str:
    return f"/profile/edit/{section}?setup=1"


@router.get("/profile", response_class=HTMLResponse)
def profile_page(request: Request, me: Visitor = Depends(member)) -> Response:
    if step := first_step(me.profile):
        return go(step_path(step))
    return render(request, "profile.html", me, profile=me.profile, percent=percent_complete(me.profile),
                  missing=missing(me.profile), paste=ready_to_paste(me.profile, me.user.name, me.user.email),
                  roles=ROLES, backlogs=BACKLOGS)


def _edit(request: Request, me: Visitor, section: str, setup: bool, values: dict[str, Any],
          errors: dict[str, str], extra: str = "", status: int = 200) -> Response:
    site = pages.store.current()
    today = today_in_india()
    year = values["grad_year"]
    years = [str(y) for y in range(today.year - 3, today.year + 5)]
    return render(request, "profile_edit.html", me, status=status, section=section, setup=setup, steps=STEPS,
                  titles=SECTIONS, values=values, errors=errors, extra=extra,
                  degrees=DEGREES, backlogs=BACKLOGS, experience=EXPERIENCE,
                  years=years if not year or year in years else sorted([*years, year]),
                  skill_groups=skill_groups_for(site, values["skills"]),
                  roles={key: name for key, name in ROLES.items() if key != "software" or key in values["roles"]},
                  cities=[*site.cities, *(c for c in values["cities"] if c in CITIES and c not in site.cities)],
                  kinds={key: KIND_LABELS[key] for key in ("fulltime", "internship")},
                  max_resume_bytes=MAX_RESUME_BYTES, resume_too_large=TOO_LARGE)


@router.get("/profile/edit/{section}", response_class=HTMLResponse)
def edit_page(request: Request, section: str, setup: str = "", me: Visitor = Depends(member)) -> Response:
    if section not in SECTIONS:
        raise HTTPException(404)
    return _edit(request, me, section, bool(setup), as_values(me.profile), {})


@router.post("/profile/edit/{section}", response_class=HTMLResponse)
def save_section(request: Request, section: str, form: Posted = Depends(posted),
                 me: Visitor = Depends(member)) -> Response:
    if section not in SECTIONS:
        raise HTTPException(404)
    setup = bool(form.get("setup"))
    sent = read_section(section, form, me.profile)
    if add := form.get("add"):                        # "Add another", without the script
        return _edit(request, me, section, setup, sent.values, sent.errors, extra=add)
    if sent.profile is not None and setup and section in NEEDED and first_step(sent.profile) == section:
        sent.errors["grad_year" if section == "education" else "skills"] = NEEDED[section]
    if sent.errors:
        return _edit(request, me, section, setup, sent.values, sent.errors, status=422)
    assert sent.profile is not None
    with database().open() as db:
        save_profile(db, me.user.id, sent.profile)
    if not setup:
        return go(f"/profile#{section}", "saved")
    step = STEPS.index(section) + 1
    return go(step_path(STEPS[step])) if step < len(STEPS) else go("/", "ready")


@router.post("/profile/resume")
async def use_resume(request: Request, me: Visitor = Depends(member)) -> Response:
    """Fill the empty parts of the profile from a PDF sent as the request body.

    The file is read in memory and forgotten; only what is in the profile stays.
    """
    data = await read_bytes(request, MAX_RESUME_BYTES, TOO_LARGE)
    try:
        resume = await asyncio.wait_for(asyncio.to_thread(read_pdf, data), RESUME_SECONDS)
    except asyncio.TimeoutError:
        return JSONResponse({"error": "This PDF takes too long to read. Fill in the form instead."}, 422)
    except ResumeError as exc:
        return JSONResponse({"error": str(exc)}, 422)
    profile, found = fill_from_resume(me.profile, resume.text, resume.links, today_in_india())
    if not found:
        return JSONResponse({"error": "We found nothing new in this PDF. Fill in the form instead."}, 422)

    def save() -> None:
        with database().open() as db:
            save_profile(db, me.user.id, profile)

    await asyncio.to_thread(save)
    return JSONResponse({"found": found}, headers={"Cache-Control": "no-store"})
