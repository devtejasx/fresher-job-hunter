"""Browse everything: search the openings, look up companies, keep a list.

These pages work for everyone. People who are logged in also see how well each
opening and company suits them, and can save, apply and follow.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from starlette.datastructures import QueryParams

from accounts import lists
from accounts.lists import MAX_NOTE, STAGES
from accounts.profile import ready_to_paste
from matching.matcher import KIND_LABELS, Match, State, compare, match, wishes_missed, years_text
from openings.companies import Company
from openings.models import Opening
from openings.places import CITIES, describe_places
from openings.requirements import FRESHER, PREFERRED, TITLE
from openings.roles import ROLES
from openings.search import POSTED, YEARS, Search, search
from utils.clock import today_in_india
from web import pages
from web.account import database
from web.pages import Posted, Visitor, current_visitor, go, member, posted, render, wants_json

router = APIRouter()
JOBS_PER_PAGE = 24
COMPANIES_PER_PAGE = 36
SIMILAR_SHOWN = 6
_RANK = {State.MET: 0, State.ASK: 1, State.NEAR: 2, State.UNMET: 3}


def can_match(visitor: Visitor | None) -> bool:
    return visitor is not None and visitor.profile.can_match


# ------------------------------------------------------- pages of a long list

def page_number(params: QueryParams) -> int:
    text = params.get("page", "1")
    return min(max(int(text), 1), 10_000) if text.isdecimal() and len(text) < 6 else 1


def one_page(items: Sequence[Any], number: int, size: int) -> tuple[Sequence[Any], int, int]:
    """The items on this page, its number, and how many pages there are."""
    pages_there_are = max(math.ceil(len(items) / size), 1)
    number = min(number, pages_there_are)
    return items[(number - 1) * size: number * size], number, pages_there_are


def address(path: str, params: QueryParams, **changes: str) -> str:
    """The same search with something changed: another page, another tab."""
    pairs = [(name, value) for name, value in params.multi_items() if name not in changes and value]
    pairs += [(name, value) for name, value in changes.items() if value]
    return path + (f"?{urlencode(pairs)}" if pairs else "")


# --------------------------------------------------------------- openings

def experience_text(job: Opening) -> str:
    """What the job asks for, for visitors we know nothing about."""
    if job.years_basis == FRESHER:
        return "Freshers can apply"
    if job.min_years is None:
        return "Experience not stated"
    if job.years_basis == TITLE:
        return "Entry level" if job.min_years == 0 else "Senior" if job.min_years >= 5 else "Mid level"
    return ("Prefers " if job.years_basis == PREFERRED else "") + years_text(job.min_years, job.max_years)


def read_search(params: QueryParams) -> Search:
    """The search in a web address. Anything unknown is ignored."""
    def chosen(name: str, allowed: Any) -> tuple[str, ...]:
        wanted = params.getlist(name)
        return tuple(key for key in allowed if key in wanted)

    return Search(
        text=" ".join(params.get("q", "").split())[:100],
        cities=chosen("city", CITIES), remote="remote" in params.getlist("city"),
        roles=chosen("role", ROLES), kinds=chosen("type", ("fulltime", "internship")),
        years=params.get("years", "") if params.get("years") in YEARS else "",
        posted=params.get("posted", "") if params.get("posted") in POSTED else "")


def job_cards(jobs: Sequence[Opening], visitor: Visitor | None) -> list[Match]:
    """Openings the way the page shows them. Without a profile only the facts count."""
    profile = visitor.profile.for_matching() if can_match(visitor) else None
    today = today_in_india()
    if profile is None:
        return [Match(job, (), (), tuple(job.skills), describe_places(job.cities, job.remote), 0) for job in jobs]
    return [compare(job, profile, today) for job in jobs]


@router.get("/jobs", response_class=HTMLResponse)
def jobs_page(request: Request, visitor: Visitor | None = Depends(current_visitor)) -> Response:
    params, site = request.query_params, pages.store.current()
    wish = read_search(params)
    found = search(site.entries, wish, today_in_india())
    personal = can_match(visitor)
    show = "all" if not personal or params.get("show") == "all" else "me"
    newest = params.get("sort") == "new"
    if newest:
        found.sort(key=lambda job: job.posted or job.first_seen, reverse=True)
    counts = {"all": len(found), "me": 0}
    if personal:
        cards = job_cards(found, visitor)
        suitable = [card for card in cards if card.state in (State.MET, State.ASK)]
        counts["me"] = len(suitable)
        cards = suitable if show == "me" else cards
        if not newest:
            cards.sort(key=lambda card: (_RANK[card.state], -card.score))
        shown, number, last = one_page(cards, page_number(params), JOBS_PER_PAGE)
    else:
        some, number, last = one_page(found, page_number(params), JOBS_PER_PAGE)
        shown = job_cards(some, visitor)
    return render(
        request, "jobs.html", visitor, cards=shown, wish=wish, personal=personal, show=show, newest=newest,
        counts=counts, number=number, last=last, slugs=site.slugs, asks=experience_text,
        cities=[*site.cities, *(city for city in wish.cities if city not in site.cities)],
        roles=ROLES, kinds={key: KIND_LABELS[key] for key in ("fulltime", "internship")},
        years=YEARS, posted=POSTED, link=lambda **changes: address("/jobs", params, **changes))


def _similar(job: Opening, visitor: Visitor | None) -> list[Match]:
    """Openings of the same kind, best first, not more than one per company."""
    site = pages.store.current()
    others = [other for other in site.snapshot.openings
              if other.role == job.role and other.company != job.company and other.kind == job.kind]
    if can_match(visitor):
        cards = sorted(job_cards(others, visitor), key=lambda card: (_RANK[card.state], -card.score))
        cards = [card for card in cards if card.state is not State.UNMET]
    else:
        level = job.min_years or 0
        others.sort(key=lambda other: (abs((other.min_years or 0) - level), -len(set(other.skills) & set(job.skills))))
        cards = job_cards(others[:60], visitor)
    seen: set[str] = set()
    one_each = [card for card in cards if not (card.opening.company in seen or seen.add(card.opening.company))]
    return one_each[:SIMILAR_SHOWN]


@router.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_page(request: Request, job_id: str, visitor: Visitor | None = Depends(current_visitor)) -> Response:
    site = pages.store.current()
    job = site.by_id.get(job_id)
    if job is None:
        return render(request, "message.html", visitor, status=404, heading="This opening is gone",
                      detail="The company took it down, or the address is mistyped. There are others.",
                      button=("/jobs", "Search all openings"))
    personal = can_match(visitor)
    company = site.by_slug[site.slugs[job.company]]
    return render(
        request, "job.html", visitor, job=job, card=job_cards([job], visitor)[0], personal=personal, company=company,
        slugs=site.slugs, asks=experience_text, role=ROLES[job.role], stages=STAGES,
        missed=wishes_missed(job, visitor.profile.for_matching()) if visitor and personal else [],
        paste=ready_to_paste(visitor.profile, visitor.user.name, visitor.user.email) if visitor and personal else [],
        similar=_similar(job, visitor),
        also=job_cards([other for other in company.openings if other.id != job.id][:4], visitor))


# ------------------------------------------------------------- the companies

@router.get("/companies", response_class=HTMLResponse)
def companies_page(request: Request, visitor: Visitor | None = Depends(current_visitor)) -> Response:
    params, site = request.query_params, pages.store.current()
    text = " ".join(params.get("q", "").split())[:80]
    fields = Counter(company.field for company in site.companies if company.field)
    field = params.get("field", "") if params.get("field") in fields else ""
    city = params.get("city", "") if params.get("city") in (*CITIES, "remote") else ""
    personal = can_match(visitor)
    found = (match(visitor.profile.for_matching(), site.snapshot.openings, today_in_india()).by_company()
             if visitor and personal else {})
    suits = {name for name, one in found.items() if one.fit or one.check}
    follows = visitor.followed if visitor else set()
    shows = {"all": "All", "me": "For me", "following": "Following", "junior": "Open to freshers"}
    if not personal:
        del shows["me"], shows["following"]
    show = params.get("show", "all") if params.get("show") in shows else "all"

    words = text.casefold().split()
    chosen = [company for company in site.companies
              if (not field or company.field == field)
              and (not city or (company.remote if city == "remote" else city in company.cities))
              and all(word in f"{company.name} {company.field} {company.about}".casefold() for word in words)]
    counts = {
        "all": len(chosen), "me": sum(company.name in suits for company in chosen),
        "following": sum(company.name in follows for company in chosen),
        "junior": sum(company.junior > 0 for company in chosen)}
    if show == "me":
        chosen = [company for company in chosen if company.name in suits]
        chosen.sort(key=lambda company: (-found[company.name].fit, -found[company.name].check))
    elif show == "following":
        chosen = [company for company in chosen if company.name in follows]
    elif show == "junior":
        chosen = [company for company in chosen if company.junior]
    if params.get("sort") == "name":
        chosen.sort(key=lambda company: company.name.casefold())
    if words:                                      # a name that starts with the word comes first
        chosen.sort(key=lambda company: not company.name.casefold().startswith(words[0]))
    shown, number, last = one_page(chosen, page_number(params), COMPANIES_PER_PAGE)
    return render(
        request, "companies.html", visitor, companies=shown, text=text, field=field, city=city, show=show,
        shows=shows, counts=counts, fields=sorted(fields.items()), personal=personal,
        cities=[*site.cities, *([city] if city in CITIES and city not in site.cities else [])],
        found=found, fits=sum(one.fit > 0 for one in found.values()), suits=len(suits), known=len(site.companies),
        hiring=site.hiring,
        by_name=params.get("sort") == "name", number=number, last=last, total=len(chosen),
        link=lambda **changes: address("/companies", params, **changes))


def _company(slug: str) -> Company:
    company = pages.store.current().by_slug.get(slug)
    if company is None:
        raise HTTPException(404)
    return company


@router.get("/companies/{slug}", response_class=HTMLResponse)
def company_page(request: Request, slug: str, visitor: Visitor | None = Depends(current_visitor)) -> Response:
    company, site = _company(slug), pages.store.current()
    personal = can_match(visitor)
    cards = job_cards(company.openings, visitor)
    groups = {state: sum(card.state is state for card in cards) for state in State}
    if personal:
        cards.sort(key=lambda card: (_RANK[card.state], -card.score))
    alike = [other for other in site.companies
             if company.field and other.field == company.field and other.slug != company.slug and other.openings][:6]
    return render(
        request, "company.html", visitor, company=company, cards=cards, personal=personal, groups=groups,
        state=State, slugs=site.slugs, asks=experience_text, alike=alike,
        mine=set(visitor.profile.skills) if visitor and personal else set(),
        roles=Counter(ROLES[job.role] for job in company.openings).most_common())


# --------------------------------------------------- saving and following

def _back(request: Request, path: str, note: str, **answer: Any) -> Response:
    """The script gets JSON, a plain form goes back to the page."""
    if wants_json(request):
        return JSONResponse(answer, headers={"Cache-Control": "no-store"})
    return go(path, note)


def _login_first(request: Request, path: str) -> Response:
    if wants_json(request):
        return JSONResponse({"login": path}, status_code=401)
    return go(path)


@router.post("/jobs/{job_id}/track")
def track_job(request: Request, job_id: str, form: Posted = Depends(posted),
              visitor: Visitor | None = Depends(current_visitor)) -> Response:
    """The "Save" and "I applied" buttons."""
    job = pages.store.current().by_id.get(job_id)
    if job is None:
        raise HTTPException(404)
    if visitor is None:
        return _login_first(request, f"/signup?save={job_id}")
    stage = form.get("stage") if form.get("stage") in STAGES else "saved"
    with database().open() as db:
        kept = lists.track(db, visitor.user.id, job, stage)
    if not kept:
        return _back(request, f"/jobs/{job_id}", "full", error=pages.NOTES["full"])
    return _back(request, f"/jobs/{job_id}", "job-saved" if stage == "saved" else "job-moved",
                 stage=stage, label=STAGES[stage])


@router.post("/jobs/{job_id}/forget")
def forget_job(request: Request, job_id: str, form: Posted = Depends(posted), me: Visitor = Depends(member)) -> Response:
    if not job_id.isalnum():
        raise HTTPException(404)
    with database().open() as db:
        lists.untrack(db, me.user.id, job_id)
    back = "/my-jobs" if form.get("from") == "list" else f"/jobs/{job_id}"
    return _back(request, back, "job-removed", stage="")


@router.post("/companies/{slug}/follow")
def follow_company(request: Request, slug: str, form: Posted = Depends(posted),
                   visitor: Visitor | None = Depends(current_visitor)) -> Response:
    company = _company(slug)
    if visitor is None:
        return _login_first(request, "/signup")
    stop = form.get("stop") == "yes"
    with database().open() as db:
        if stop:
            lists.unfollow(db, visitor.user.id, company.name)
        elif not lists.follow(db, visitor.user.id, company.name):
            return _back(request, f"/companies/{slug}", "full", error=pages.NOTES["full"])
    return _back(request, f"/companies/{slug}", "unfollowed" if stop else "followed", following=not stop)


@router.get("/my-jobs", response_class=HTMLResponse)
def my_jobs(request: Request, me: Visitor = Depends(member)) -> Response:
    site = pages.store.current()
    with database().open() as db:
        jobs = lists.tracked(db, me.user.id)
    groups = [(key, label, [job for job in jobs if job.stage == key]) for key, label in STAGES.items()]
    return render(request, "my_jobs.html", me, groups=[group for group in groups if group[2]], total=len(jobs),
                  stages=STAGES, open_ids=set(site.by_id), slugs=site.slugs, max_note=MAX_NOTE,
                  followed=sorted((company for company in site.companies if company.name in me.followed),
                                  key=lambda company: company.name.casefold()))


@router.post("/my-jobs/{job_id}")
def update_job(request: Request, job_id: str, form: Posted = Depends(posted), me: Visitor = Depends(member)) -> Response:
    stage = form.get("stage")
    if not job_id.isalnum():
        raise HTTPException(404)
    if stage not in STAGES:
        raise HTTPException(400, "Choose one of the steps.")
    with database().open() as db:
        there = lists.move(db, me.user.id, job_id, stage, form.get("note"))
    if not there:
        raise HTTPException(404)
    return _back(request, "/my-jobs", "job-moved", stage=stage, label=STAGES[stage])
