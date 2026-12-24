"""The list of companies all over the world: sorting, building, looking up, showing."""

from __future__ import annotations

import json
import re

import pytest
from starlette.testclient import TestClient

from config.settings import ConfigError
from openings.companies import load_facts, load_sites
from web import world_pages
from web.app import app
from web.logos import logo, world_logo
from world import build, sources
from world.build import Entry, add_by_hand, add_hiring, load_by_hand, merge, same_name, tidy_about, to_entry
from world.fields import FIELDS, GROUPS, OTHER, field_of, is_company
from world.store import Wish, WorldList, host_of, plain

NOTHING = build.ByHand(frozenset(), frozenset(), {})


# ------------------------------------------------------------------ sorting

@pytest.mark.parametrize(("about", "field"), [
    ("Indian private sector bank", "banks"),
    ("German insurance company", "insurance"),
    ("Indian payment gateway company", "payments"),
    ("American venture capital firm", "investing"),
    ("Information technology consulting, services and software", "it-services"),
    ("Multinational management consulting, technology services and outsourcing company", "outsourcing"),
    ("American multinational computer software company", "software"),
    ("Japanese video game developer", "games"),
    ("Indian e-commerce company", "online-shops"),
    ("American cybersecurity company", "security"),
    ("Taiwanese semiconductor company", "chips"),
    ("American integrated circuit company", "chips"),          # not "it company"
    ("Czech company operating supermarket chain", "shops"),    # not "opera"
    ("Indian textile company", "textiles"),                    # not "tile"
    ("Italian luxury fashion house", "fashion"),
    ("Indian low-cost airline", "airlines"),
    ("Japanese automobile manufacturer", "cars"),
    ("Indian state-owned oil and gas company", "oil"),
    ("American pharmaceutical company", "pharma"),
    ("Japanese company", OTHER),
])
def test_field_from_a_line(about, field):
    assert field_of(about=about) == field


def test_every_source_votes():
    # The line says little; the type and the industry decide.
    assert field_of(about="American multinational technology company", industries=["semiconductor industry"]) == "chips"
    assert field_of(kinds=["business", "bank"]) == "banks"
    assert field_of(name="Musterstadt Brauerei") == "drinks"
    assert field_of(foreign="Schweizer Verlag für Literatur mit Sitz in Zürich") == "publishing"
    assert field_of(about="Company in Pune", lists=["it-services"]) == "it-services"


@pytest.mark.parametrize(("kinds", "about", "yes"), [
    (["business"], "", True),
    (["commune of France"], "commune in Ain, France", False),
    (["business", "nonprofit organization"], "", False),
    (["card association", "public company"], "", True),
    (["website"], "German news website", False),
    (["website"], "German company that runs a news website", True),
    (["business"], "defunct American retailer", False),
])
def test_what_counts_as_a_company(kinds, about, yes):
    assert is_company(kinds, about) is yes


def test_a_website_with_staff_is_a_company():
    assert is_company(["website"], "video sharing", runs_itself=True)


def test_groups_and_fields_have_different_keys():
    keys = [group.key for group in GROUPS] + list(FIELDS)
    # Both can stand in ?field=, so a key used twice must mean the same companies.
    twice = {key for key in keys if keys.count(key) > 1}
    assert all(len(group.fields) == 1 for group in GROUPS if group.key in twice), twice


# ----------------------------------------------------------------- building

def facts(**more):
    return {"name": {"en": "Acme Limited"}, "title": ["Acme (company)"], "site": ["https://www.acme.com/"], "kind": ["business"],
            "about": ["Indian software company"], "country": ["IN"], "city": ["Bangalore"], "staff": ["1200.0", "900"],
            "founded": ["1999", "2001"], "articles": ["4"], **more}


def test_one_company():
    entry = to_entry(facts(), NOTHING)
    assert (entry.name, entry.field, entry.country, entry.city) == ("Acme", "software", "IN", "Bengaluru")
    assert (entry.site, entry.staff, entry.founded) == ("https://www.acme.com/", 1200, 1999)


def test_left_out():
    assert to_entry(facts(site=["ftp://acme.com", "javascript:alert(1)"]), NOTHING) is None
    assert to_entry(facts(title=[], name={"en": "株式会社"}), NOTHING) is None
    assert to_entry(facts(), build.ByHand(frozenset({"Acme"}), frozenset(), {})) is None


def test_no_link_to_a_website_that_changed_hands():
    entry = to_entry(facts(), build.ByHand(frozenset(), frozenset(), {}, (), frozenset({"acme.com"})))
    assert entry.name == "Acme" and entry.site == ""


def test_by_hand_wins():
    by_hand = build.ByHand(frozenset(), frozenset({"Acme"}), {"Acme": "it-services"})
    assert to_entry(facts(kind=["nonprofit organization"]), by_hand).field == "it-services"


@pytest.mark.parametrize(("line", "kept"), [
    ("american software company.", "American software company"),
    ("company", ""), ("Japanese business", ""), ("company in Prague, Czech Republic", ""),
    ("Indian multinational technology company", "Indian multinational technology company"),
    ("x " * 100, ("X " + "x " * 100)[:build.LONGEST_ABOUT].strip() + " …"),
])
def test_lines_that_say_nothing_are_dropped(line, kept):
    assert tidy_about(line) == kept


def test_same_company_once():
    first, second = Entry("Stripe, LLC", OTHER, country="US", fame=90), Entry("Stripe", "payments", "Payments", "US", fame=3)
    assert [(one.name, one.field) for one in merge([second, first])] == [("Stripe, LLC", "payments")]
    assert same_name("Société Générale S.A.") == same_name("Societe Generale")


def test_missing_companies_are_added():
    by_hand = build.ByHand(frozenset(), frozenset(), {}, (Entry("Acme", "ai", "New line", "IN", "Pune", "https://acme.ai/", fame=28),))
    known = Entry("ACME Ltd", "food", "Old line", "IN", "Delhi", "https://acme.com/", staff=50, fame=90)
    changed, = add_by_hand([known], by_hand)
    assert (changed.field, changed.about, changed.staff, changed.fame) == ("ai", "New line", 50, 90)
    assert len(add_by_hand([Entry("Other", "food")], by_hand)) == 2


def test_hiring_companies_are_recognised_by_their_website():
    known = [Entry("Novo", "pharma", "Medicines", "DK", site="https://www.novonordisk.com/", fame=60),
             Entry("Toast, Inc.", "software", "", "US", site="https://pos.toasttab.com/", fame=20)]
    ours = {"Novo": ("Fintech and banking", "Online banking."), "Toast": ("Business software", "Software for restaurants.")}
    result = add_hiring(known, ours, {"Novo": "novo.co", "Toast": "toasttab.com"}, {})
    assert [(one.name, one.field, one.slug) for one in result] == [
        ("Novo", "pharma", ""), ("Toast", "software", "toast"), ("Novo", "payments", "novo")]


def test_a_list_in_use_is_explained(tmp_path, monkeypatch):
    def refuse(self, target):
        raise PermissionError("Access is denied")

    monkeypatch.setattr(build.Path, "replace", refuse)
    monkeypatch.setattr(build.time, "sleep", lambda seconds: None)
    with pytest.raises(build.FileInUse, match="Stop the website"):
        build.write([Entry("Acme", "ai")], {}, tmp_path / "world.sqlite")


def test_config_files():
    by_hand = load_by_hand()
    assert len(by_hand.add) > 100 and by_hand.move["Accenture"] == "it-services"
    for entry in by_hand.add:
        assert re.fullmatch(r"https://[a-z0-9.-]+\.[a-z]{2,}/", entry.site), entry.name
        assert entry.about and not entry.about.endswith(".") and re.fullmatch(r"[A-Z]{2}", entry.country), entry.name
    assert not set(by_hand.move) & by_hand.drop
    assert set(load_sites()) <= set(load_facts())
    assert all(re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", site) for site in load_sites().values())


@pytest.mark.parametrize("text", [
    '[move]\nnowhere = ["Acme"]', '[move]\nai = ["Acme"]\nfood = ["Acme"]', '[add.ai]\n"Acme" = "acme.com"', "not toml"])
def test_mistakes_in_the_config_are_named(tmp_path, text):
    file = tmp_path / "list.toml"
    file.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_by_hand(file)


# ------------------------------------------------------------------ sources

class Reply:
    def __init__(self, text, status=200, headers=None):
        self.text, self.content, self.status_code, self.headers = text, text.encode(), status, headers or {}


class Session:
    def __init__(self, *replies):
        self.replies, self.asked = list(replies), 0

    def _next(self, *args, **kwargs):
        self.asked += 1
        return self.replies.pop(0)

    get = post = _next


@pytest.fixture
def naps(monkeypatch):
    taken = []
    monkeypatch.setattr(sources.time, "sleep", taken.append)
    return taken


def test_an_answer_is_kept(tmp_path, naps):
    session, kept = Session(Reply("c,v\r\nQ1,Acme\r\n")), sources.Kept(tmp_path)
    for _ in range(3):
        assert sources.ask_wikidata("SELECT ...", kept, session) == [{"c": "Q1", "v": "Acme"}]
    assert session.asked == 1 and naps == [sources.WIKIDATA_PAUSE]


def test_waits_as_long_as_wikipedia_says(tmp_path, naps):
    session = Session(Reply("", 429, {"retry-after": "40"}), Reply(json.dumps({"query": {}})))
    assert sources.ask_wikipedia(sources.Kept(tmp_path), session, action="query") == {"query": {}}
    assert 45 in naps


def test_no_answer_is_an_error_and_is_not_kept(tmp_path, naps):
    with pytest.raises(sources.SourceError):
        sources.ask_wikidata("SELECT ...", sources.Kept(tmp_path), Session(Reply("busy", 500)))
    assert not list(tmp_path.iterdir())


# --------------------------------------------------------------- looking up

@pytest.fixture
def little(tmp_path):
    file = tmp_path / "world.sqlite"
    build.write([
        Entry("Infosys", "it-services", "Indian technology company", "IN", "Bengaluru", "https://www.infosys.com/", 200364, 1981, 90),
        Entry("Société Générale", "banks", "French bank", "FR", "Paris", "https://www.sg.com/", fame=80),
        Entry("HDFC Bank", "banks", "Indian private sector bank", "IN", "Mumbai", "https://www.hdfcbank.com/", fame=50),
        Entry("Bank of 100% Trust", "banks", "", "XX", "", "https://trust.example/", fame=1),
        Entry("Stripe", "payments", "Payments", "US", "", "https://stripe.com/", fame=70, slug="stripe"),
    ], {"IN": "India", "FR": "France", "US": "United States"}, file)
    return WorldList(file)


def test_lookup(little):
    names = lambda **wish: [one.name for one in little.look(Wish(**wish))[0]]  # noqa: E731
    assert names() == ["Infosys", "Société Générale", "Stripe", "HDFC Bank", "Bank of 100% Trust"]
    assert names(fields=("banks",), country="IN") == ["HDFC Bank"]
    assert names(text="societe") == ["Société Générale"]
    assert names(text="bank") == ["Bank of 100% Trust", "HDFC Bank", "Société Générale"]       # the name counts more
    assert names(text="100%") == ["Bank of 100% Trust"]
    assert names(text="%") == ["Bank of 100% Trust"] and names(text="_") == []
    assert names(hiring=True) == ["Stripe"]
    assert names(by_name=True)[0] == "Bank of 100% Trust"
    assert little.count(["banks"]) == 3 and little.count(["banks"], "IN") == 1 and little.total == 5
    assert little.countries["IN"] == ("India", 2) and "XX" not in little.countries


def test_pages_of_the_lookup(little):
    rows, total = little.look(Wish(), start=2, size=2)
    assert [one.name for one in rows] == ["Stripe", "HDFC Bank"] and total == 5


def test_plain_and_host():
    assert plain("  Ørsted  A/S ") == "orsted a/s"
    assert host_of("https://www.infosys.com/careers") == "infosys.com"


# ------------------------------------------------------- the list on the site

@pytest.fixture(scope="module")
def client():
    with TestClient(app) as client:
        yield client


def test_the_real_list_is_complete():
    world = world_pages.world
    assert world.total > 100_000 and len(world.countries) > 180
    assert {field for field, _ in world.counts} == set(FIELDS)
    for name, field in {"Infosys": "it-services", "Tata Consultancy Services": "it-services", "Accenture": "it-services",
                        "Microsoft": "software", "Google": "internet", "Flipkart": "online-shops", "Nvidia": "chips",
                        "HDFC Bank": "banks", "Visa Inc.": "payments", "Toyota": "cars", "IndiGo": "airlines"}.items():
        found = {one.name: one.field for one in world.look(Wish(text=name))[0]}
        assert found.get(name) == field, name


def test_every_hiring_company_is_on_it():
    rows, total = world_pages.world.look(Wish(hiring=True), size=1000)
    assert {one.name for one in rows} == set(load_facts()) and total == len(rows)


def test_front_page(client):
    page = client.get("/company-list")
    assert page.status_code == 200
    for group in GROUPS:
        assert f'/company-list?field={group.key}"' in page.text
    assert "Companies all over the world" in page.text and "Nobody has a list of every company" in page.text


def test_one_group(client):
    page = client.get("/company-list?field=it-service").text
    assert "<h1>Service-based IT</h1>" in page and "Infosys" in page and "field=outsourcing" in page
    links = re.findall(r'<a href="(https?://[^"]+)" target="_blank" rel="([^"]+)"', page)
    assert links and all("noopener noreferrer nofollow" in rel for _, rel in links)


def test_field_country_and_words(client):
    page = client.get("/company-list?field=banks&country=IN").text
    assert "<h1>Banks in India</h1>" in page and "State Bank of India" in page
    page = client.get("/company-list?q=infosys").text
    assert "for “infosys”" in page and re.search(r"<h3>Infosys</h3>", page)


def test_openings_are_linked(client):
    page = client.get("/company-list?show=hiring").text
    assert re.search(r'class="have-jobs" href="/companies/[a-z0-9-]+">\d+ openings? here', page)


def test_strange_addresses(client):
    assert client.get("/company-list?field=nope&country=ZZ&page=abc").status_code == 200
    assert "No company found" in client.get("/company-list?q=zzzzqqqq").text
    last = client.get("/company-list?field=web-agencies&page=999")
    assert last.status_code == 200 and 'class="firm"' in last.text
    assert "<script>alert" not in client.get("/company-list", params={"q": "<script>alert(1)</script>"}).text


def test_logos():
    assert logo("Stripe") == "/static/logos/stripe.webp" and logo("Nobody Ever Inc") is None
    assert world_logo("https://stripe.com/", "stripe") == "/static/logos/stripe.webp"
    assert world_logo("https://nobody.example/") is None


@pytest.mark.parametrize(("staff", "text"), [(None, ""), (4, ""), (42, "about 42 people"), (351_600, "about 350,000 people")])
def test_people(staff, text):
    assert world_pages.people(staff) == text
