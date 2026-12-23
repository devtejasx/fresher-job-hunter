"""The website, tested through real requests against a small list of openings."""

import logging
import re
from datetime import datetime, timedelta, timezone

import pytest
from starlette.testclient import TestClient

import web.app as web_app
from openings.models import Snapshot, save_snapshot
from openings.requirements import UNKNOWN
from tests.test_matching import opening
from utils.clock import ago, today_in_india
from web.form import read_form, recap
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
    monkeypatch.setattr(web_app, "store", SiteStore(path))
    client = TestClient(web_app.app)
    client.file = path
    return client


def test_start_page_shows_the_form_and_new_openings(site):
    page = site.get("/")
    assert page.status_code == 200
    assert "Which openings are you eligible for?" in page.text
    assert "Backend Developer" in page.text and "Principal Engineer" not in page.text
    assert "3 openings so far" in page.text                    # counted for a fresher
    assert 'value="Bengaluru"' in page.text                    # 3 openings: offered
    assert 'value="Pune"' not in page.text                     # only 1: not offered


def test_results_are_grouped_and_explained(site):
    page = site.post("/", data={"years": "0", "cities": ["Bengaluru"], "skills": ["Python"]})
    text = page.text
    assert "1 opening fits you" in text
    assert "You have Python." in text and "It also mentions SQL." in text
    assert "Experience not stated" in text                     # the "check" group
    assert "Pune Developer" not in text and "Principal Engineer" not in text
    assert 'value="cities:Pune"' in text and "<b>+1</b>" in text   # the suggestion
    assert "1 ask for different experience" in text
    assert 'href="https://a.com/fit" target="_blank" rel="noopener noreferrer"' in text


def test_a_suggestion_button_adds_the_city(site):
    page = site.post("/", data={"years": "0", "cities": ["Bengaluru"], "add": "cities:Pune"})
    assert "Pune Developer" in page.text
    # ... and it is now ticked on the form, so the next change keeps it.
    assert 'name="cities" value="Pune" checked' in page.text


def test_enter_in_a_text_field_presses_the_main_button(site):
    """Browsers press the first submit button that belongs to the form."""
    page = site.post("/", data={"years": "0", "cities": ["Bengaluru"]}).text
    buttons = re.findall(r"<button(?![^>]*type=\"button\")[^>]*>([^<]*)", page)
    assert buttons[0] == "Show my openings" and any("Pune" in b for b in buttons[1:])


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
    assert site.post("/count", data={"years": "0"}).json() == {"fit": 2, "check": 1, "near": 0}
    assert site.post("/count", data={"cgpa": "99"}).status_code == 422


def test_show_more(tmp_path, monkeypatch):
    path = tmp_path / "openings.json"
    save_snapshot(snapshot(*[opening(str(n), title=f"Job number {n}", posted=TODAY) for n in range(30)]), path)
    monkeypatch.setattr(web_app, "store", SiteStore(path))
    client = TestClient(web_app.app)
    first = client.post("/", data={"years": "0"}).text
    assert first.count('class="opening"') == 20 and "Show more (10 left)" in first
    assert client.post("/", data={"years": "0", "limit": "60"}).text.count('class="opening"') == 30


def test_a_refreshed_file_is_picked_up_without_a_restart(site):
    assert site.get("/healthz").json()["openings"] == 4
    save_snapshot(snapshot(opening("only")), site.file)
    assert site.get("/healthz").json()["openings"] == 1
    site.file.write_text("{damaged")                           # the last good list stays
    assert site.get("/healthz").json()["openings"] == 1


# ---- safety ---------------------------------------------------------------------------

def test_text_from_job_boards_cannot_become_html(tmp_path, monkeypatch):
    path = tmp_path / "openings.json"
    save_snapshot(snapshot(opening("x", title="<script>alert(1)</script>", posted=TODAY)), path)
    monkeypatch.setattr(web_app, "store", SiteStore(path))
    page = TestClient(web_app.app).get("/")
    assert "<script>alert" not in page.text and "&lt;script&gt;alert" in page.text


def test_what_a_visitor_types_cannot_become_html(site):
    page = site.post("/", data={"years": "0", "cgpa": '"><b>x', "more_skills": "<img src=x>"})
    assert "<b>x" not in page.text and "<img" not in page.text


def test_security_headers_and_no_third_parties(site):
    page = site.get("/")
    policy = page.headers["content-security-policy"]
    assert "default-src 'none'" in policy and "unsafe" not in policy and "http" not in policy
    assert page.headers["x-content-type-options"] == "nosniff"
    assert "https://fonts" not in page.text and "<style" not in page.text and "style=" not in page.text


def test_answers_are_never_logged_or_cached(site, caplog):
    with caplog.at_level(logging.DEBUG):
        page = site.post("/", data={"years": "0", "cgpa": "7.77", "more_skills": "my secret resume"})
    assert "7.77" not in caplog.text and "secret" not in caplog.text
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
    form = read_form([("years", "0"), ("admin", "yes"), ("add", "limit:9999999"), ("roles", "x")])
    assert form.profile is not None and form.limit == 2000 and form.profile.roles == ()


def test_recap():
    form = read_form([("grad_year", "2027"), ("years", "0"), ("cities", "Pune"), ("remote", "yes"),
                      *[("skills", s) for s in ("Python", "SQL", "Git", "Java")]])
    assert recap(form.profile) == "Class of 2027, fresher, Python / SQL / Git +1, Pune / remote"
    assert recap(read_form([("years", "5")]).profile) == "5+ years of experience, anywhere in India"


@pytest.mark.parametrize("days, text", [(0, "today"), (1, "yesterday"), (5, "5 days ago"),
                                        (20, "2 weeks ago"), (100, "3 months ago"), (900, "over a year ago")])
def test_ago(days, text):
    assert ago(TODAY - timedelta(days=days), TODAY) == text
