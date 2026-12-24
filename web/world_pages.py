"""The "Company list": companies all over the world, sorted by what they do."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response

from web import pages
from web.browse import address, page_number
from web.logos import world_logo
from web.pages import Visitor, current_visitor, render
from world.fields import FIELDS, GROUPS, OTHER, Group
from world.store import Wish, WorldCompany, WorldList

router = APIRouter()
world = WorldList()

PER_PAGE = 40
MAIN_GROUPS = ("finance", "it-service", "it-product")      # shown large, in this order
COUNTRIES_SHOWN = 23
KNOWN_SHOWN = 16                                           # 8 as a row of logos, the others by name
HOME = "IN"                                                # gets a button of its own
_GROUPS = {group.key: group for group in GROUPS}


@dataclass(frozen=True)
class Tile:
    """One group on the front page of the list."""

    group: Group
    count: int
    fields: tuple[tuple[str, str, int], ...]               # key, name, how many
    known: tuple[WorldCompany, ...]                        # companies people recognise, those with a logo first


@lru_cache(maxsize=1)
def tiles() -> tuple[Tile, ...]:
    """Every group with its numbers. The file never changes while the site runs."""
    found = []
    for group in GROUPS:
        keys = [field.key for field in group.fields]
        best = world.best_known(keys, 60)
        with_logo = [company for company in best if world_logo(company.site, company.slug)]
        found.append(Tile(
            group, world.count(keys),
            tuple((field.key, field.name, world.count([field.key])) for field in group.fields),
            tuple((with_logo + [company for company in best if company not in with_logo])[:KNOWN_SHOWN])))
    return tuple(found)


def people(staff: int | None) -> str:
    """351600 -> "about 350,000 people". The number is often a year or two old."""
    if not staff or staff < 10:
        return ""
    unit = 10 ** max(len(str(staff)) - 2, 0)
    return f"about {round(staff / unit) * unit:,} people"


def job_search(company: WorldCompany) -> str:
    """Their careers page is not in our data, but a search finds it."""
    return "https://www.google.com/search?" + urlencode({"q": f"{company.name} careers"})


@router.get("/company-list", response_class=HTMLResponse)
def company_list(request: Request, visitor: Visitor | None = Depends(current_visitor)) -> Response:
    params, countries = request.query_params, world.countries
    chosen = params.get("field", "")
    group = _GROUPS.get(chosen) or (_GROUPS[FIELDS[chosen].group] if chosen in FIELDS else None)
    field = FIELDS.get(chosen)
    country = params.get("country", "") if params.get("country") in countries else ""
    text = " ".join(params.get("q", "").split())[:80]
    hiring = params.get("show") == "hiring"
    by_name = params.get("sort") == "name"
    keys = (field.key,) if field else tuple(one.key for one in group.fields) if group else ()
    wish = Wish(text=text, fields=keys, country=country, hiring=hiring, by_name=by_name)
    overview = not (group or country or text or hiring or by_name or "page" in params)

    number, companies, total = page_number(params), [], world.total
    if not overview:
        companies, total = world.look(wish, (number - 1) * PER_PAGE, PER_PAGE)
        last = max(-(-total // PER_PAGE), 1)
        if number > last:                                  # an old link to a page that is gone
            number = last
            companies, total = world.look(wish, (number - 1) * PER_PAGE, PER_PAGE)
    site = pages.store.current()
    openings = {company.slug: len(company.openings) for company in site.companies if company.openings}
    return render(
        request, "company_list.html", visitor, overview=overview, tiles=tiles(), main_groups=MAIN_GROUPS,
        groups=GROUPS, group=group, field=field, chosen=chosen if group else "", country=country,
        countries=countries, some_countries=list(countries.items())[:COUNTRIES_SHOWN], home=HOME,
        text=text, hiring_only=hiring, by_name=by_name, companies=companies, total=total, everything=world.total,
        number=number, last=max(-(-total // PER_PAGE), 1), fields=FIELDS, other=OTHER, openings=openings,
        field_counts={one.key: world.count([one.key], country) for one in group.fields} if group else {},
        group_count=world.count([one.key for one in group.fields], country) if group else 0,
        world_logo=world_logo, people=people, job_search=job_search, collected=world.collected,
        link=lambda **changes: address("/company-list", params, **changes))
