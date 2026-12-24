"""The quick check, tested through real requests against a small list of openings."""

import logging
import re
from datetime import datetime, timedelta, timezone

import pytest
from starlette.testclient import TestClient

from openings.models import Snapshot, save_snapshot
from openings.requirements import UNKNOWN
from tests.test_matching import opening
from tests.test_resume import RESUME, pdf
from utils.clock import ago, today_in_india
from web import pages
from web.app import app
from web.form import chips, read_form
from web.resume import MAX_RESUME_BYTES
from web.site import SiteStore

TODAY = today_in_india()


def snapshot(*openings) -> Snapshot:
    return Snapshot(facts_version="1", refreshed_at=datetime.now(timezone.utc), openings=list(openings))


@pytest.fixture
def site(tmp_path, monkeypatch):
    """The app with four openings in a temporary file."""
    path = tmp_path / "openings.json"
    fresh = {"posted": TODAY - timedelta(days=2), "first_seen": TODAY}
    save_snapshot(snapshot(
        opening("fit", title="Backend Developer", **fresh),
        opening("ask", title="Data Engineer", role="data", min_years=None, max_years=None,
                years_basis=UNKNOWN, **fresh),
        opening("pune", title="Pune Developer", cities=["Pune"], **fresh),
        opening("senior", title="Principal Engineer", min_years=10, max_years=None, **fresh),
    ), path)
    monkeypatch.setattr(pages, "store", SiteStore(path))
    client = TestClient(app)
    client.file = path
    return client


def test_start_page_shows_the_form_and_new_openings(site):
    page = site.get("/")
    assert page.status_code == 200
    assert "Which openings are you eligible for?" in page.text
    assert "Backend Developer" in page.text and "Principal Engineer" not in page.text
    assert "3 openings for freshers" in page.text
    assert 'value="Bengaluru"' in page.text                    # 3 openings: offered
    assert 'value="Pune"' not in page.text                     # only 1: not offered


def test_home_is_in_every_menu_and_marked_on_the_first_page(site):
    page = site.get("/").text
    assert page.count('<a href="/#home" aria-current="page">') == 2      # the menu at the top, and the one on phones
    assert 'id="home"' in page
    other = site.get("/jobs").text
    assert other.count('<a href="/#home">') == 3 and '<a href="/#home" aria-current' not in other      # and the footer


def test_every_page_ends_with_the_policies(site):
    for address in ("/", "/jobs", "/companies", "/company-list", "/privacy", "/not-a-page"):
        page = site.get(address).text
        assert "Our policies" in page and "Who it is for" in page, address
        assert re.search(r"public job boards of \d+ companies", page), address
    assert "Wikidata" in site.get("/company-list").text.split("Our policies")[1]      # where that list comes from


def test_results_are_grouped_and_explained(site):
    page = site.post("/", data={"years": "0", "cities": ["Bengaluru"], "skills": ["Python"]})
    text = page.text
    assert "1 opening fits you" in text
    assert '<span class="have">Python</span>' in text and "<span>SQL</span>" in text
    assert "Experience not stated" in text                     # the "check" group
    assert "Pune Developer" not in text and "Principal Engineer" not in text
    assert 'value="cities:Pune"' in text and "<b>+1</b>" in text   # the suggestion
    assert "1 ask for different experience" in text
    assert f'<a href="/jobs/{opening("fit").id}">Backend Developer</a>' in text


def test_a_suggestion_button_adds_the_city(site):
    page = site.post("/", data={"years": "0", "cities": ["Bengaluru"], "add": "cities:Pune"})
    assert "Pune Developer" in page.text
    # ... and it is now ticked on the form, so the next change keeps it.
    assert 'name="cities" value="Pune" checked' in page.text


def test_enter_in_a_text_field_never_removes_or_adds_an_answer(site):
    """Browsers press the first submit button that belongs to the form."""
    def buttons(page: str) -> list[str]:
        inside = page[page.index('<form id="details"'):].split("</form>")[0]
        rest = page.replace(inside, "")
        return ([b for b in re.findall(r"<button([^>]*)>", rest) if 'form="details"' in b]
                + re.findall(r"<button(?![^>]*type=\"button\")([^>]*)>", inside))
    assert buttons(site.get("/").text) == [' type="submit" class="main show"']
    first, *others = buttons(site.post("/", data={"years": "0", "cities": ["Bengaluru"]}).text)
    assert "name=" not in first
    assert any('name="drop"' in b for b in others) and any('name="add"' in b for b in others)


def test_an_answer_can_be_removed(site):
    everything = {"years": "0", "cities": ["Bengaluru", "Pune"], "skills": ["Python"]}
    page = site.post("/", data=everything).text
    assert 'name="drop" value="cities:Pune"' in page and "Pune Developer" in page
    page = site.post("/", data={**everything, "drop": "cities:Pune"}).text
    assert "Pune Developer" not in page and 'value="cities:Pune">Pune<span' not in page
    assert 'name="cities" value="Bengaluru" checked' in page


def test_describing_yourself_fills_in_the_form(site):
    page = site.post("/", data={"about": "2027 graduate, 7.5 CGPA, python, Bengaluru", "years": "0"})
    assert "1 opening fits you" in page.text
    for ticked in ('name="grad_year" value="2027"', 'name="skills" value="Python"', 'name="cities" value="Bengaluru"'):
        assert f"{ticked} checked" in page.text
    assert 'name="cgpa" type="text"' in page.text and 'value="7.5"' in page.text


def test_a_description_we_do_not_understand_is_explained(site):
    page = site.post("/", data={"about": "hello there", "years": "0"})
    assert page.status_code == 422
    assert "We could not find a skill, city or year in that." in page.text
    assert ">hello there</textarea>" in page.text              # their words are still there


def test_a_suggested_role_gets_its_own_circle(site):
    assert 'value="software"' not in site.get("/").text
    page = site.post("/", data={"years": "0", "roles": ["data"], "add": "roles:software"})
    assert 'name="roles" value="software" checked' in page.text


def test_answers_stay_filled_in_and_typed_skills_get_ticked(site):
    page = site.post("/", data={"grad_year": str(TODAY.year), "years": "0", "more_skills": "sql, Tally"})
    assert f'name="grad_year" value="{TODAY.year}" checked' in page.text
    assert 'name="skills" value="SQL" checked' in page.text
    assert "Not in our list, so not used: Tally." in page.text


def test_no_match_gives_a_way_forward(site):
    page = site.post("/", data={"years": "0", "cities": ["Goa"]})
    assert "Nothing matches all of this today" in page.text
    assert 'value="cities:Bengaluru"' in page.text


def test_a_percentage_in_the_cgpa_field_is_explained(site):
    page = site.post("/", data={"years": "0", "cgpa": "78"})
    assert page.status_code == 422
    assert "CGPA is a number from 0 to 10" in page.text
    assert 'value="78"' in page.text                           # what they typed is still there


def test_count(site):
    assert site.post("/count", data={"years": "0"}).json() == {"fit": 2, "check": 1, "near": 0, "found": []}
    assert site.post("/count", data={"cgpa": "99"}).status_code == 422
    # The description box also shows what was understood.
    answer = site.post("/count", data={"years": "0", "about": "java, pune"}).json()
    assert answer == {"fit": 1, "check": 0, "near": 0, "found": ["Pune", "Java"]}


def test_resume(site):
    answer = site.post("/resume", content=pdf(*RESUME))
    fields = answer.json()["fields"]
    assert ["grad_year", "2027"] in fields and ["cgpa", "8.1"] in fields and ["skills", "React"] in fields
    assert not any(name == "cities" for name, _ in fields)
    assert answer.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("data, status, reason", [
    (b"not a pdf", 422, "not a PDF"),
    (pdf("I like long walks on the beach and writing letters to my friends"), 422, "no skills"),
    (b"%PDF-" + b"x" * MAX_RESUME_BYTES, 413, "smaller than 3 MB"),
])
def test_a_resume_that_does_not_work_is_explained(site, data, status, reason):
    answer = site.post("/resume", content=data)
    assert answer.status_code == status and reason in answer.json()["error"]


def test_show_more(tmp_path, monkeypatch):
    path = tmp_path / "openings.json"
    save_snapshot(snapshot(*[opening(str(n), title=f"Job number {n}", posted=TODAY) for n in range(30)]), path)
    monkeypatch.setattr(pages, "store", SiteStore(path))
    client = TestClient(app)
    first = client.post("/", data={"years": "0"}).text
    assert first.count('class="opening"') == 18 and "Show more (12 left)" in first
    assert client.post("/", data={"years": "0", "limit": "60"}).text.count('class="opening"') == 30


def test_a_refreshed_file_is_picked_up_without_a_restart(site):
    assert site.get("/healthz").json()["openings"] == 4
    save_snapshot(snapshot(opening("only")), site.file)
    assert site.get("/healthz").json()["openings"] == 1
    site.file.write_text("{damaged")                           # the last good list stays
    assert site.get("/healthz").json()["openings"] == 1


def test_a_shared_link_has_a_preview_only_when_we_know_our_address(site, monkeypatch):
    assert "og:image" not in site.get("/").text
    monkeypatch.setitem(pages.templates.env.globals, "site_url", "https://jobs.example")
    page = site.get("/").text
    assert '<meta property="og:image" content="https://jobs.example/static/share.png">' in page
    assert site.get("/static/share.png").headers["content-type"] == "image/png"


# ---- safety ---------------------------------------------------------------------------

def test_text_from_job_boards_cannot_become_html(tmp_path, monkeypatch):
    path = tmp_path / "openings.json"
    save_snapshot(snapshot(opening("x", title="<script>alert(1)</script>", posted=TODAY)), path)
    monkeypatch.setattr(pages, "store", SiteStore(path))
    page = TestClient(app).get("/")
    assert "<script>alert" not in page.text and "&lt;script&gt;alert" in page.text


def test_what_a_visitor_types_cannot_become_html(site):
    page = site.post("/", data={"years": "0", "cgpa": '"><b>x', "more_skills": "<i>x</i>",
                                "about": "</textarea><script>x"})
    assert page.status_code == 422 and "&lt;script&gt;x" in page.text
    assert "<b>x" not in page.text and "<i>x" not in page.text and "<script>x" not in page.text


def test_security_headers_and_no_third_parties(site):
    page = site.get("/")
    policy = page.headers["content-security-policy"]
    assert "default-src 'none'" in policy and "unsafe" not in policy and "http" not in policy
    assert page.headers["x-content-type-options"] == "nosniff"
    assert "https://fonts" not in page.text and "<style" not in page.text and "style=" not in page.text


def test_answers_are_never_logged_or_cached(site, caplog):
    with caplog.at_level(logging.DEBUG):
        page = site.post("/", data={"years": "0", "cgpa": "7.77", "more_skills": "my secret resume",
                                    "about": "python, my secret plan"})
        site.post("/resume", content=pdf("my secret resume", *RESUME))
        site.post("/resume", content=b"%PDF- my secret resume")
    assert "7.77" not in caplog.text and "secret" not in caplog.text and "Asha" not in caplog.text
    assert page.headers["cache-control"] == "no-store"
    assert page.headers.get("set-cookie") is None


def test_oversized_and_broken_requests(site):
    assert site.post("/", content=b"a=" + b"x" * 70_000).status_code == 413
    assert site.post("/", content=b"\xff\xfe=1").status_code == 400
    assert site.post("/", content=b"&".join(b"a=1" for _ in range(500))).status_code == 400
    missing = site.get("/nope")
    assert missing.status_code == 404 and "This page does not exist" in missing.text


# ---- small helpers -----------------------------------------------------------------------

def test_read_form_ignores_what_it_does_not_know():
    form = read_form([("years", "0"), ("admin", "yes"), ("add", "limit:9999999"), ("roles", "x"),
                      ("drop", "admin:yes"), ("drop", "")], TODAY)
    assert form.profile is not None and form.limit == 2000 and form.profile.roles == ()


def test_the_answer_given_last_wins():
    """The page sends the sentence last while it is in use, and first otherwise."""
    sentence, tapped = ("about", "2027 graduate, 1 year experience, python"), ("grad_year", "2026")
    untouched = [("years", "0"), ("cgpa", "")]
    assert read_form([tapped, *untouched, sentence], TODAY).grad_year == "2027"
    form = read_form([sentence, tapped, *untouched], TODAY)
    assert form.grad_year == "2026"
    assert form.years == "1" and form.skills == ["Python"]     # an untouched question changes nothing


def test_chips():
    form = read_form([("grad_year", "2027"), ("years", "0"), ("cities", "Pune"), ("remote", "yes"),
                      ("kinds", "internship")], TODAY)
    assert [(chip.label, chip.drop) for chip in chips(form.profile)] == [
        ("Class of 2027", "grad_year:"), ("Fresher", None), ("Internship", "kinds:internship"),
        ("Pune", "cities:Pune"), ("Remote", "remote:")]
    many = read_form([("years", "5"), *(("skills", s) for s in (
        "Python", "Java", "SQL", "Git", "React", "Docker", "Linux", "HTML", "CSS", "C"))], TODAY)
    labels = [chip.label for chip in chips(many.profile)]
    assert labels[0] == "5+ years of experience" and labels[-1] == "+2 more skills"


@pytest.mark.parametrize("days, text", [(0, "today"), (1, "yesterday"), (5, "5 days ago"),
                                        (20, "2 weeks ago"), (100, "3 months ago"), (900, "over a year ago")])
def test_ago(days, text):
    assert ago(TODAY - timedelta(days=days), TODAY) == text
