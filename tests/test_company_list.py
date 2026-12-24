"""The company database."""

from datetime import date, datetime, timezone

from openings.boards import load_boards
from openings.companies import build_companies, load_facts, slug_of
from openings.models import BoardStatus, Snapshot, load_snapshot
from tests.test_matching import opening
from web.site import SiteStore


def snapshot(*openings, **boards) -> Snapshot:
    return Snapshot(facts_version="1", refreshed_at=datetime.now(timezone.utc), openings=list(openings),
                    boards={key.replace("_", ":"): BoardStatus(name=name) for key, name in boards.items()})


def test_every_company_we_read_has_a_description():
    """Add a line to config/company_facts.toml when you add a board."""
    known, facts = {board.name for board in load_boards()}, load_facts()
    assert sorted(known - set(facts)) == [], "no description"
    assert sorted(set(facts) - known) == [], "described, but not in boards.toml (a different spelling?)"
    for name, (field, about) in facts.items():
        assert 10 <= len(about) <= 90 and about.endswith("."), name


def test_one_company_with_everything_about_it():
    stripe, = build_companies(snapshot(
        opening("a", company="Stripe", cities=["Pune"], skills=["Java", "SQL"], posted=date(2026, 12, 1), min_years=5),
        opening("b", company="Stripe", cities=["Bengaluru", "Pune"], skills=["Java"], posted=date(2026, 12, 20), kind="internship"),
        opening("c", company="Stripe", cities=[], remote=True, skills=["Java"], posted=None, first_seen=date(2026, 11, 1), min_years=None),
        greenhouse_stripe="Stripe"))
    assert (stripe.slug, stripe.field) == ("stripe", "Fintech and banking") and "payments" in stripe.about
    assert [job.url[-1] for job in stripe.openings] == ["b", "a", "c"]        # newest first
    assert stripe.cities == ("Pune", "Bengaluru") and stripe.remote           # busiest first
    assert stripe.skills == ("Java", "SQL") and stripe.internships == 1 and stripe.junior == 2
    assert stripe.page == "https://boards.greenhouse.io/stripe"


def test_companies_without_openings_and_unknown_ones_are_listed_too():
    found = build_companies(snapshot(opening("a", company="Brand New"), lever_meesho="Meesho", ashby_x="Quiet"))
    assert [(company.name, len(company.openings), company.field) for company in found] == [
        ("Brand New", 1, ""), ("Meesho", 0, "Shopping, travel and delivery"), ("Quiet", 0, "")]
    assert found[1].page == "https://jobs.lever.co/meesho" and found[0].page == ""


def test_addresses_are_short_and_never_the_same():
    assert slug_of("Qube Research & Technologies") == "qube-research-and-technologies"
    assert slug_of("Schrödinger") == "schrodinger" and slug_of("Reo.Dev") == "reo-dev" and slug_of("नई") == "company"
    found = build_companies(snapshot(opening("a", company="A+B"), opening("b", company="A B"), opening("c", company="a-b")))
    assert len({company.slug for company in found}) == 3


def test_the_real_list():
    """What is on the site right now."""
    site, saved = SiteStore().current(), load_snapshot()
    if saved is None:
        return
    assert len(site.companies) > 250 and site.hiring <= len(site.companies)
    assert sum(len(company.openings) for company in site.companies) == len(saved.openings)
    assert len(site.by_slug) == len(site.companies) and {job.company for job in saved.openings} <= set(site.slugs)
