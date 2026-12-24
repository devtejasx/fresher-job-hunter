"""The first page: the quick check for visitors, "your day" for people with a profile."""

from __future__ import annotations

from collections import Counter

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response

from accounts.lists import STAGES
from accounts.profile import missing, percent_complete
from matching.matcher import Match, State, match
from utils.clock import today_in_india
from web import pages
from web.form import FormValues
from web.pages import Visitor, current_visitor, go, render
from web.profile_pages import first_step, step_path
from web.quick import quick_page

router = APIRouter()
BEST_SHOWN = 6
NEW_SHOWN = 6
COMPANIES_SHOWN = 8


@router.get("/", response_class=HTMLResponse)
def home(request: Request, visitor: Visitor | None = Depends(current_visitor)) -> Response:
    if visitor is None:
        return quick_page(request, FormValues(), None)
    if step := first_step(visitor.profile):
        return go(step_path(step))
    return dashboard(request, visitor)


def is_new(found: Match, me: Visitor) -> bool:
    """Did this opening appear after the last visit? Not on a first visit: then
    everything would be new."""
    job = found.opening
    return me.since is not None and max(job.first_seen, job.posted or job.first_seen) > me.since


def dashboard(request: Request, me: Visitor) -> Response:
    site = pages.store.current()
    result = match(me.profile.for_matching(), site.snapshot.openings, today_in_india())
    found = result.by_company()
    order = {State.MET: 0, State.ASK: 1, State.NEAR: 2, None: 3}

    # One circle per company that is hiring, the ones for this person first.
    circles = sorted(((company, found[company.name].state if company.name in found else None)
                      for company in site.companies if company.openings),
                     key=lambda pair: (order[pair[1]], pair[0].name.casefold()))
    states = Counter(state for _, state in circles)
    suitable = [*result.fit, *result.check]
    best_companies = sorted((company for company, state in circles if state in (State.MET, State.ASK)),
                            key=lambda c: (-found[c.name].fit, -found[c.name].check, c.name.casefold()))
    in_lists = Counter(me.stages.values())
    return render(
        request, "dashboard.html", me, result=result, circles=circles, found=found, slugs=site.slugs,
        fit_companies=states[State.MET], check_companies=states[State.ASK], near_companies=states[State.NEAR],
        hiring=site.hiring, known=len(site.companies),
        best=suitable[:BEST_SHOWN], new=[m for m in suitable if is_new(m, me)][:NEW_SHOWN],
        best_companies=best_companies[:COMPANIES_SHOWN],
        percent=percent_complete(me.profile), missing=missing(me.profile),
        stages=[(key, label, in_lists[key]) for key, label in STAGES.items() if in_lists[key]])
