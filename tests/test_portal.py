"""Everything around accounts, tested through real requests: sign up, log in,
the profile, the companies, saved jobs and settings."""

import json
import logging
import re
from datetime import datetime, timedelta, timezone

import pytest
from starlette.testclient import TestClient

from accounts.database import DatabaseDown
from openings.models import BoardStatus, Snapshot, save_snapshot
from openings.requirements import FRESHER, UNKNOWN
from tests.test_matching import opening
from tests.test_resume import pdf
from utils.clock import today_in_india
from web import account, pages
from web.app import app
from web.resume import MAX_RESUME_BYTES
from web.site import SiteStore

TODAY = today_in_india()
PASSWORD = "mango tree river"
FRESH = {"posted": TODAY - timedelta(days=2), "first_seen": TODAY - timedelta(days=2)}

JOBS = {
    "fit": opening("fit", company="Stripe", title="Backend Developer", years_basis=FRESHER, min_years=0, max_years=None, **FRESH),
    "ask": opening("ask", company="Zscaler", title="Data Engineer", role="data", min_years=None, max_years=None,
                   years_basis=UNKNOWN, **FRESH),
    "senior": opening("senior", company="Stripe", title="Principal Engineer", min_years=10, max_years=None, **FRESH),
    "far": opening("far", company="Okta", title="Site Reliability Engineer", role="devops", min_years=5, max_years=None, **FRESH),
}


@pytest.fixture
def site(database, tmp_path, monkeypatch):
    path = tmp_path / "openings.json"
    save_snapshot(Snapshot(
        facts_version="1", refreshed_at=datetime.now(timezone.utc), openings=list(JOBS.values()),
        boards={"greenhouse:stripe": BoardStatus(name="Stripe"), "greenhouse:zscaler": BoardStatus(name="Zscaler"),
                "greenhouse:okta": BoardStatus(name="Okta"), "greenhouse:groww": BoardStatus(name="Groww")}), path)
    monkeypatch.setattr(pages, "store", SiteStore(path))
    monkeypatch.setattr(pages, "accounts", database)
    client = TestClient(app)
    client.file = path
    return client


def sign_up(client: TestClient, email: str = "asha@example.com", **more: str) -> str:
    """Create an account and return its recovery code."""
    page = client.post("/signup", data={"name": "Asha Rao", "email": email, "password": PASSWORD, **more})
    assert page.status_code == 200, page.text
    return re.search(r'id="code">([\w-]+)<', page.text).group(1)


def member(client: TestClient, email: str = "asha@example.com", **profile: object) -> TestClient:
    """Somebody with the smallest useful profile."""
    sign_up(client, email)
    client.post("/profile/edit/education", data={"grad_year": str(TODAY.year), **profile})
    client.post("/profile/edit/skills", data={"skills": ["Python"]})
    return client


def heading(page) -> str:
    return re.sub(r"\s+", " ", re.search(r"<h1[^>]*>(.*?)</h1>", page.text, re.S).group(1)).strip()


# ---- sign up, log in, log out --------------------------------------------------------------

def test_from_signing_up_to_the_number_of_companies(site):
    """The whole way, as a new visitor walks it."""
    sign_up(site)
    page = site.get("/")                                     # nothing filled in yet: to the first step
    assert page.url.path == "/profile/edit/education" and "Step 1 of 5" in page.text
    page = site.post("/profile/edit/education", data={"setup": "1", "grad_year": str(TODAY.year), "cgpa": "7.8"})
    assert page.url.path == "/profile/edit/skills" and "Step 2 of 5" in page.text
    page = site.post("/profile/edit/skills", data={"setup": "1", "skills": ["Python"], "more_skills": "sql, Tally"})
    assert page.url.path == "/profile/edit/experience"
    page = site.post("/profile/edit/experience", data={"setup": "1", "years": "0", "project_name": "Chat",
                                                       "project_link": "github.com/asha/chat", "project_details": ""})
    assert page.url.path == "/profile/edit/wishes"
    page = site.post("/profile/edit/wishes", data={"setup": "1", "roles": ["backend", "data"]})
    assert page.url.path == "/profile/edit/contact" and "Show my companies" in page.text
    page = site.post("/profile/edit/contact", data={"setup": "1", "phone": "9876543210"})
    assert page.url.path == "/" and heading(page) == "1 company has an opening for you"
    assert "Your profile is ready" in page.text and "1 more are worth a check" in page.text
    # One circle for each company that is hiring, the ones for this person first.
    assert re.findall(r'title="(\w+)"(?: class="(\w+)")?></a>', page.text) == [
        ("Stripe", "met"), ("Zscaler", "ask"), ("Okta", "")]
    assert "Your profile is ready" not in site.get("/").text  # the message is shown once


def test_the_first_steps_cannot_be_skipped(site):
    sign_up(site)
    page = site.post("/profile/edit/education", data={"setup": "1"})
    assert page.status_code == 422 and "Choose the year you graduate" in page.text
    site.post("/profile/edit/education", data={"setup": "1", "grad_year": "2027"})
    assert site.get("/").url.path == "/profile/edit/skills"
    page = site.post("/profile/edit/skills", data={"setup": "1", "more_skills": "juggling"})
    assert page.status_code == 422 and "Add at least one skill" in page.text and "juggling" in page.text


def test_an_unfinished_profile_can_look_around(site):
    sign_up(site)
    for page in ("/jobs", "/companies", f"/jobs/{JOBS['fit'].id}"):
        text = site.get(page).text
        assert "Finish your profile</a> to see" in text and "For me" not in text, page
    assert site.get("/profile").url.path == "/profile/edit/education"


def test_sign_up_mistakes_are_explained_and_nothing_is_lost(site):
    page = site.post("/signup", data={"name": " ", "email": "asha@gmial.com", "password": "12345678"})
    assert page.status_code == 422
    for text in ("Write your name", "Did you mean asha@gmail.com?", "Add some letters", 'value="asha@gmial.com"'):
        assert text in page.text
    assert "12345678" not in page.text                       # a password is never sent back
    sign_up(site)
    page = TestClient(app).post("/signup", data={"name": "X", "email": "ASHA@example.com", "password": PASSWORD})
    assert page.status_code == 422 and "already has an account" in page.text


def test_log_in_and_out(site):
    member(site)
    page = site.post("/logout")
    assert "You are logged out" in page.text and heading(page) == "Which openings are you eligible for?"
    assert site.get("/settings").url.path == "/login"
    page = site.post("/login", data={"email": "asha@example.com", "password": "wrong"})
    assert page.status_code == 422 and "do not belong together" in page.text and 'value="asha@example.com"' in page.text
    page = site.post("/login", data={"email": "Asha@Example.com", "password": PASSWORD})
    assert page.url.path == "/" and "You are logged in" in page.text and "Hello Asha" in page.text


def test_when_a_login_has_ended_people_can_log_in_again(site, database):
    member(site)
    assert "My page" in site.get("/nope").text               # nobody looked who it is on this page
    with database.open() as db:
        db.run("DELETE FROM sessions")                         # it became too old, or was ended elsewhere
    page = site.get("/jobs")
    assert ">Log in</a>" in page.text and "My page" not in page.text
    assert "session" not in site.cookies                       # the useless cookie is gone
    assert site.get("/profile").url.path == "/login"
    page = site.post("/login", data={"email": "asha@example.com", "password": PASSWORD})
    assert "Hello Asha" in page.text and "session" in site.cookies


def test_after_logging_in_people_return_to_their_page_and_never_to_another_site(site):
    sign_up(site)
    site.post("/logout")
    assert site.get("/my-jobs").url == "http://testserver/login?next=%2Fmy-jobs"
    assert 'name="next" value="/my-jobs"' in site.get("/login?next=/my-jobs").text
    for bad in ("https://evil.example", "//evil.example", "/\\evil.example", "javascript:alert(1)", "/a\r\nSet-Cookie: x=y"):
        answer = site.post("/login", data={"email": "asha@example.com", "password": PASSWORD, "next": bad}, follow_redirects=False)
        assert answer.headers["location"] == "/", bad
        site.post("/logout")
    answer = site.post("/login", data={"email": "asha@example.com", "password": PASSWORD, "next": "/jobs?q=a&page=2"},
                       follow_redirects=False)
    assert answer.headers["location"] == "/jobs?q=a&page=2"


def test_the_login_cookie_is_locked_down(site, monkeypatch):
    form = {"name": "Asha", "email": "asha@example.com", "password": PASSWORD}
    cookie = site.post("/signup", data=form).headers["set-cookie"].lower()
    assert cookie.startswith("session=") and "httponly" in cookie and "samesite=lax" in cookie
    monkeypatch.setattr(pages, "ONLINE", True)
    monkeypatch.setattr(pages, "SESSION_COOKIE", "__Host-session")
    cookie = TestClient(app).post("/signup", data={**form, "email": "b@example.com"}).headers["set-cookie"].lower()
    assert cookie.startswith("__host-session=") and "secure" in cookie and "path=/" in cookie and "domain" not in cookie


def test_guessing_passwords_is_stopped(site, monkeypatch):
    sign_up(site)
    monkeypatch.setattr(account, "LOGIN_TRIES", (3, 15))
    thief = TestClient(app)
    wrong = [thief.post("/login", data={"email": "asha@example.com", "password": f"guess {n}"}).status_code for n in range(5)]
    assert wrong == [422, 422, 422, 429, 429]
    page = thief.post("/login", data={"email": "asha@example.com", "password": PASSWORD})
    assert page.status_code == 429 and "wait 15 minutes" in page.text      # now even the right one has to wait
    assert site.get("/settings").status_code == 200                        # whoever is logged in stays logged in
    other = thief.post("/login", data={"email": "ravi@example.com", "password": "x"})
    assert other.status_code == 422                                        # other accounts are not affected


def test_the_right_password_starts_the_count_again(site, monkeypatch):
    sign_up(site)
    monkeypatch.setattr(account, "LOGIN_TRIES", (2, 15))
    for _ in range(3):
        assert site.post("/login", data={"email": "asha@example.com", "password": "wrong"}).status_code == 422
        assert site.post("/login", data={"email": "asha@example.com", "password": PASSWORD}).status_code == 200


def test_hundreds_of_accounts_from_one_address_are_stopped(site, monkeypatch):
    monkeypatch.setattr(account, "SIGNUPS", (2, 60))
    for number in range(3):
        page = TestClient(app).post("/signup", data={"name": "X", "email": f"x{number}@example.com", "password": PASSWORD})
    assert page.status_code == 422 and "Too many new accounts" in page.text


def test_a_forgotten_password(site):
    code = sign_up(site)
    elsewhere = TestClient(app)
    page = elsewhere.post("/forgot", data={"email": "asha@example.com", "code": "AAAA-AAAA-AAAA-AAAA", "password": "a new good one"})
    assert page.status_code == 422 and "do not belong together" in page.text
    page = elsewhere.post("/forgot", data={"email": "asha@example.com", "code": code.lower().replace("-", " "), "password": "123"})
    assert page.status_code == 422 and "at least 8" in page.text           # the code is not used up by this
    page = elsewhere.post("/forgot", data={"email": "asha@example.com", "code": code.lower().replace("-", " "),
                                           "password": "a new good one"})
    assert page.status_code == 200 and "Your new recovery code" in page.text and code not in page.text
    assert elsewhere.get("/settings").status_code == 200                   # logged in here ...
    assert site.get("/settings").url.path == "/login"                      # ... and logged out everywhere else
    assert site.post("/login", data={"email": "asha@example.com", "password": PASSWORD}).status_code == 422


# ---- answers from the quick check -----------------------------------------------------------

def test_the_quick_check_becomes_a_profile(site):
    page = site.post("/", data={"about": "2027 graduate, python, sql, 7.5 cgpa"})
    assert 'formaction="/start"' in page.text and "2 companies for you today" in page.text
    page = site.post("/start", data={"about": "2027 graduate, python, sql, 7.5 cgpa", "years": "0"})
    answers = re.search(r'name="answers" value="([^"]+)"', page.text).group(1).replace("&amp;", "&")
    sign_up(site, answers=answers)
    page = site.get("/profile/edit/education")
    assert 'value="2027" checked' in page.text and 'value="7.5"' in page.text
    assert site.get("/").url.path == "/"                                   # enough to start with


@pytest.mark.parametrize("answers", ["", "grad_year=x&cgpa=99", "%%%", "a=" + "b" * 5000, "skills=<script>"])
def test_answers_that_were_tampered_with_do_no_harm(site, answers):
    sign_up(site, answers=answers)
    assert site.get("/").url.path == "/profile/edit/education"


# ---- the profile -----------------------------------------------------------------------------

def test_changing_one_section_keeps_the_others(site):
    member(site, college="Test College", cgpa="7,8")
    page = site.post("/profile/edit/wishes", data={"cities": ["Pune", "Atlantis"], "remote": "yes", "kinds": ["internship"]})
    assert page.url.path == "/profile" and "Saved." in page.text
    for text in ("Test College", "7.8", "Python", "Pune, remote", "Internship"):
        assert text in page.text
    assert "Atlantis" not in page.text


def test_a_mistake_in_the_profile_is_explained_next_to_what_was_typed(site):
    member(site)
    page = site.post("/profile/edit/contact", data={"phone": "12345", "github": "github.com/asha", "website": "javascript:alert(1)"})
    assert page.status_code == 422
    assert 'value="12345"' in page.text and "Write all 10 digits" in page.text and "Write a web address" in page.text
    assert 'href="javascript' not in page.text
    assert "https://github.com/asha" not in site.get("/profile").text      # nothing is saved until all is well


def test_several_jobs_and_projects(site):
    member(site)
    two = {"years": "0", "work_title": ["Intern", ""], "work_company": ["Acme", ""], "work_start": ["Jan 2026", ""],
           "work_end": ["now", ""], "work_details": ["Built\r\nthings", ""],
           "project_name": ["Chat", "Shop"], "project_link": ["", "shop.example.com"], "project_details": ["Sockets", ""]}
    page = site.post("/profile/edit/experience", data=two)
    assert page.url.path == "/profile" and page.text.count("<article>") == 3
    assert "Built\nthings" in page.text and 'href="https://shop.example.com"' in page.text
    page = site.post("/profile/edit/experience", data={**two, "add": "projects"})      # without the script
    assert page.status_code == 200 and page.text.count('name="project_name"') == 3
    page = site.post("/profile/edit/experience", data={**two, "project_name": ["", "Shop"]})
    assert page.status_code == 422 and "Give this project a name" in page.text and ">Sockets</textarea>" in page.text


def test_enter_in_the_profile_form_saves_and_never_adds_a_row(site):
    """Browsers press the first button of a form when somebody presses Enter."""
    sign_up(site)
    form = site.get("/profile/edit/experience").text.split("<form class=\"card\"")[1]
    assert "name=" not in re.search(r"<button([^>]*)>", form).group(1)


def test_the_profile_from_a_resume(site):
    sign_up(site)
    site.post("/profile/edit/education", data={"college": "My own answer"})
    answer = site.post("/profile/resume", content=pdf(
        "Asha Rao", "Pune | +91 98765 43210 | github.com/asha-codes", "EDUCATION", "Vidya Institute, B.Tech Computer Science 2023 - 2027",
        "CGPA 8.1, Class 12: 91.4%", "SKILLS", "Python, Java, React"))
    assert answer.json()["found"] == ["graduation year", "CGPA", "degree", "branch", "class 12 marks", "phone number",
                                      "city", "GitHub", "4 skills"]      # the GitHub link counts as Git
    page = site.get("/profile/edit/education").text
    assert "My own answer" in page and "Vidya" not in page and 'value="8.1"' in page       # only empty fields are filled


@pytest.mark.parametrize("data, status, reason", [
    (b"not a pdf", 422, "not a PDF"), (b"%PDF-" + b"x" * MAX_RESUME_BYTES, 413, "smaller than 3 MB"),
    (pdf("I like long walks on the beach and writing letters to my friends"), 422, "nothing new"),
])
def test_a_resume_that_does_not_work(site, data, status, reason):
    sign_up(site)
    answer = site.post("/profile/resume", content=data)
    assert answer.status_code == status and reason in answer.json()["error"]


# ---- companies and openings ----------------------------------------------------------------------

def test_the_company_database_for_visitors(site):
    page = site.get("/companies")
    assert heading(page) == "3 companies are hiring" and "All <b>4</b>" in page.text       # Groww has nothing today
    assert "Online payments and billing for businesses." in page.text and "No openings today" in page.text
    assert "For me" not in page.text
    names = re.findall(r'<h3><a href="/companies/[\w-]+">(\w+)</a>', page.text)
    assert names == ["Stripe", "Okta", "Zscaler", "Groww"]                  # most openings first
    assert re.findall(r'<h3><a href="/companies/[\w-]+">(\w+)</a>', site.get("/companies?sort=name").text) == [
        "Groww", "Okta", "Stripe", "Zscaler"]


@pytest.mark.parametrize("query, names", [
    ("q=payments", ["Stripe"]), ("q=OKTA", ["Okta"]), ("field=Cybersecurity", ["Okta", "Zscaler"]), ("city=Pune", []),
    ("show=junior", ["Stripe", "Zscaler"]), ("city=remote", []), ("show=me", ["Stripe", "Okta", "Zscaler", "Groww"]),
    ("field=Nonsense&page=99&sort=x", ["Stripe", "Okta", "Zscaler", "Groww"]),
])
def test_finding_companies(site, query, names):
    page = site.get(f"/companies?{query}")
    assert page.status_code == 200
    assert re.findall(r'<h3><a href="/companies/[\w-]+">(\w+)</a>', page.text) == names


def test_companies_for_a_member(site):
    member(site)
    page = site.get("/companies")
    assert "1 has an opening you can apply to today, 1 more is worth a check." in page.text
    assert "1 of 2 openings fits you" in page.text
    assert re.findall(r'<h3><a href="/companies/[\w-]+">(\w+)</a>', site.get("/companies?show=me").text) == ["Stripe", "Zscaler"]


def test_a_company_page(site):
    page = site.get("/companies/stripe").text
    assert "2 openings in India" in page and 'href="https://boards.greenhouse.io/stripe"' in page
    assert "Freshers can apply" in page and "10+ years" in page and 'class="met"' not in page
    member(site)
    page = site.get("/companies/stripe").text
    assert "<b>1</b> you can apply to" in page and "<b>1</b> ask for something else" in page
    assert page.index("Backend Developer") < page.index("Principal Engineer")
    assert "No software openings in India today" in site.get("/companies/groww").text
    assert site.get("/companies/nobody").status_code == 404


def test_all_openings_and_those_for_me(site):
    page = site.get("/jobs")
    assert heading(page) == "4 openings in India" and "For me" not in page.text
    member(site)
    page = site.get("/jobs")
    assert heading(page) == "2 openings for you" and "Principal Engineer" not in page.text
    page = site.get("/jobs?show=all")
    assert heading(page) == "4 openings in India" and "You do not meet this:" in page.text
    page = site.get("/jobs?q=reliability")
    assert "None of the 1 openings in this search suit your profile" in page.text


def test_a_search_can_be_shared_as_a_link(site):
    page = site.get("/jobs?q=developer&type=fulltime&years=0&city=Bengaluru&role=backend&posted=7")
    assert heading(page) == "1 opening" and "Backend Developer" in page.text
    for on in ('name="type" value="fulltime" checked', 'name="years" value="0" checked', 'name="city" value="Bengaluru" checked',
               'name="posted" value="7" checked', 'value="developer"'):
        assert on in page.text
    for odd in ("page=-3", "page=99999999999", "page=x&years=abc&posted=1&city=Mars&type=x", "q=%00%FF", "q=" + "a+" * 300):
        assert site.get(f"/jobs?{odd}").status_code == 200


def test_pages_of_a_long_list(site):
    many = [opening(f"n{n}", company="Stripe", title=f"Developer number {n}", **FRESH) for n in range(60)]
    save_snapshot(Snapshot(facts_version="1", refreshed_at=datetime.now(timezone.utc), openings=many), site.file)
    first, last = site.get("/jobs?q=developer"), site.get("/jobs?q=developer&page=3")
    assert first.text.count('class="opening"') == 24 and "Page 1 of 3" in first.text and "/jobs?q=developer&amp;page=2" in first.text
    assert last.text.count('class="opening"') == 12 and 'rel="next"' not in last.text


def test_one_opening(site):
    page = site.get(f"/jobs/{JOBS['fit'].id}").text
    assert 'href="https://a.com/fit" target="_blank" rel="noopener noreferrer"' in page
    assert "Create your profile</a> to see whether you can apply" in page and "Ready to paste" not in page
    member(site)
    page = site.get(f"/jobs/{JOBS['fit'].id}").text
    assert "You can apply" in page and 'data-copy="asha@example.com"' in page and "You have 1 of 2" in page
    assert "Not for you yet" in site.get(f"/jobs/{JOBS['senior'].id}").text
    gone = site.get("/jobs/0123456789ab")
    assert gone.status_code == 404 and "This opening is gone" in gone.text


# ---- saving and following ------------------------------------------------------------------------------

def test_saving_applying_and_keeping_notes(site):
    member(site)
    job = JOBS["fit"].id
    assert "Saved to My jobs" in site.post(f"/jobs/{job}/track").text
    page = site.post(f"/jobs/{job}/track", data={"stage": "applied"}).text
    assert '<a href="/my-jobs">Applied</a>' in page
    page = site.post(f"/my-jobs/{job}", data={"stage": "interview", "note": "Referred by <b>Ravi</b>"})
    assert page.url.path == "/my-jobs" and "Referred by &lt;b&gt;Ravi" in page.text and 'id="interview"' in page.text
    assert "<b>1</b> Interview" in site.get("/").text
    page = site.post(f"/jobs/{job}/forget", data={"from": "list"})
    assert page.url.path == "/my-jobs" and "Nothing here yet" in page.text


def test_an_opening_that_was_taken_down_stays_on_the_list(site):
    member(site)
    site.post(f"/jobs/{JOBS['fit'].id}/track")
    save_snapshot(Snapshot(facts_version="1", refreshed_at=datetime.now(timezone.utc), openings=[JOBS["far"]]), site.file)
    page = site.get("/my-jobs").text
    assert "Backend Developer" in page and "The company took this opening down" in page


def test_a_visitor_who_saves_gets_it_after_signing_up_or_logging_in(site):
    job = JOBS["fit"].id
    page = site.post(f"/jobs/{job}/track")
    assert page.url == f"http://testserver/signup?save={job}" and f'name="save" value="{job}"' in page.text
    page = site.post("/signup", data={"name": "Asha", "email": "asha@example.com", "password": PASSWORD, "save": job})
    assert '"Backend Developer" is in My jobs' in page.text
    site.post("/logout")
    page = site.post("/login", data={"email": "asha@example.com", "password": PASSWORD, "save": JOBS["ask"].id})
    assert page.url.path == f"/jobs/{JOBS['ask'].id}"
    listed = site.get("/my-jobs").text
    assert "Backend Developer" in listed and "Data Engineer" in listed


def test_the_script_gets_short_answers(site):
    job, ask = JOBS["fit"].id, {"Accept": "application/json"}
    assert site.post(f"/jobs/{job}/track", headers=ask).json() == {"login": f"/signup?save={job}"}
    member(site)
    assert site.post(f"/jobs/{job}/track", headers=ask).json() == {"stage": "saved", "label": "Saved"}
    assert site.post(f"/jobs/{job}/forget", headers=ask).json() == {"stage": ""}
    assert site.post("/companies/stripe/follow", headers=ask).json() == {"following": True}
    assert site.post("/companies/stripe/follow", data={"stop": "yes"}, headers=ask).json() == {"following": False}
    assert site.post("/jobs/unknown/track", headers=ask).status_code == 404
    site.post("/logout")
    assert site.post(f"/jobs/{job}/forget", headers=ask).status_code == 401


def test_following_a_company(site):
    member(site)
    assert "You follow no companies yet" in site.get("/companies?show=following").text
    assert ">Following</button>" in site.post("/companies/stripe/follow").text
    assert "Following <b>1</b>" in site.get("/companies").text and "Companies you follow" in site.get("/my-jobs").text
    assert ">Follow</button>" in site.post("/companies/stripe/follow", data={"stop": "yes"}).text


def test_new_openings_are_marked_on_the_next_visit(site, database):
    member(site)
    assert "New since your last visit" not in site.get("/").text              # on the first day everything is new
    with database.open() as db:
        db.run("UPDATE users SET visited_on = ?", (TODAY - timedelta(days=5)).isoformat())
    page = site.get("/").text
    assert "New since your last visit" in page and page.count('<span class="new">New</span>') == 2


# ---- settings --------------------------------------------------------------------------------------------

def test_changing_name_email_and_password(site):
    member(site)
    assert "Asha R." in site.post("/settings/name", data={"name": "  Asha   R. "}).text
    page = site.post("/settings/email", data={"email": "new@example.com", "password": "wrong"})
    assert page.status_code == 422 and "not your current password" in page.text and 'value="new@example.com"' in page.text
    assert "is changed" in site.post("/settings/email", data={"email": "new@example.com", "password": PASSWORD}).text
    page = site.post("/settings/password", data={"password": PASSWORD, "new_password": "password1"})
    assert page.status_code == 422 and "easy to guess" in page.text

    other = TestClient(app)
    other.post("/login", data={"email": "new@example.com", "password": PASSWORD})
    assert other.get("/settings").status_code == 200
    assert "Other devices are logged out" in site.post(
        "/settings/password", data={"password": PASSWORD, "new_password": "coconut water train"}).text
    assert other.get("/settings").url.path == "/login" and site.get("/settings").url.path == "/settings"
    assert other.post("/login", data={"email": "new@example.com", "password": "coconut water train"}).url.path == "/"


def test_an_address_of_somebody_else_is_refused(site):
    sign_up(site)
    other = TestClient(app)
    sign_up(other, "ravi@example.com")
    page = other.post("/settings/email", data={"email": "Asha@example.com", "password": PASSWORD})
    assert page.status_code == 422 and "Another account uses this address" in page.text


def test_a_new_recovery_code_and_other_devices(site):
    code = sign_up(site)
    page = site.post("/settings/recovery", data={"password": PASSWORD}).text
    assert "Your new recovery code" in page and code not in page
    other = TestClient(app, headers={"User-Agent": "Mozilla/5.0 (Linux; Android 16) Chrome/143.0"})
    other.post("/login", data={"email": "asha@example.com", "password": PASSWORD})
    assert "Chrome on Android" in site.get("/settings").text
    assert "Chrome on Android" not in site.post("/settings/devices").text
    assert other.get("/settings").url.path == "/login"


def test_my_data(site):
    member(site, college="Test College")
    site.post(f"/jobs/{JOBS['fit'].id}/track")
    answer = site.get("/settings/data")
    data = json.loads(answer.text)
    assert "attachment" in answer.headers["content-disposition"] and answer.headers["cache-control"] == "no-store"
    assert data["profile"]["college"] == "Test College" and data["saved_and_applied"][0]["company"] == "Stripe"
    assert "scrypt" not in answer.text


def test_deleting_the_account(site, database):
    member(site)
    site.post(f"/jobs/{JOBS['fit'].id}/track")
    assert site.post("/settings/delete", data={"password": "wrong"}).status_code == 422
    page = site.post("/settings/delete", data={"password": PASSWORD})
    assert "everything in it is deleted" in page.text and site.get("/settings").url.path == "/login"
    with database.open() as db:
        for table in ("users", "sessions", "profiles", "tracked_jobs"):
            assert db.all(f"SELECT * FROM {table}") == [], table


# ---- one person never sees or changes another's things -----------------------------------------------------

def test_accounts_are_kept_apart(site):
    member(site, college="Ashas College")
    job = JOBS["fit"].id
    site.post(f"/jobs/{job}/track")
    site.post(f"/my-jobs/{job}", data={"stage": "applied", "note": "my secret note"})
    other = member(TestClient(app), "ravi@example.com")
    for page in ("/", "/profile", "/my-jobs", "/settings", "/settings/data", f"/jobs/{job}"):
        text = other.get(page).text
        assert "Ashas College" not in text and "secret note" not in text and "asha@example.com" not in text, page
    assert other.post(f"/my-jobs/{job}", data={"stage": "closed", "note": "x"}).status_code == 404
    other.post(f"/jobs/{job}/forget")
    assert "my secret note" in site.get("/my-jobs").text


PRIVATE = ["/profile", "/profile/edit/education", "/my-jobs", "/settings", "/settings/data"]
PRIVATE_FORMS = ["/profile/edit/education", "/settings/name", "/settings/email", "/settings/password",
                 "/settings/recovery", "/settings/devices", "/settings/delete", "/my-jobs/abc", "/jobs/abc/forget"]


def test_private_pages_need_a_login(site):
    for page in PRIVATE:
        assert site.get(page).url.path == "/login", page
    for form in PRIVATE_FORMS:
        assert site.post(form, data={"name": "x"}).url.path == "/login", form
    assert site.post("/profile/resume", content=pdf("x" * 50)).status_code == 401


def test_every_form_refuses_other_websites(site):
    """A page elsewhere must not be able to act in the name of somebody who is logged in here."""
    member(site)
    forms = ["/", "/count", "/start", "/signup", "/login", "/logout", "/forgot", "/profile/resume", "/companies/stripe/follow",
             f"/jobs/{JOBS['fit'].id}/track", *PRIVATE_FORMS]
    for form in forms:
        for headers in ({"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}, {"Origin": "https://evil.example"},
                        {"Origin": "null"}):
            assert site.post(form, data={"name": "Hacked"}, headers=headers).status_code == 403, (form, headers)
    assert "Asha Rao" in site.get("/settings").text and "Hacked" not in site.get("/settings").text
    for headers in ({"Sec-Fetch-Site": "same-origin"}, {"Origin": "http://testserver"}):
        assert site.post("/settings/name", data={"name": "Asha K"}, headers=headers).status_code == 200


def test_every_form_is_known_to_these_tests():
    """Fails when a form is added without checking who may use it."""
    known = {"/", "/count", "/resume", "/start", "/signup", "/login", "/logout", "/forgot", "/profile/resume",
             "/companies/{slug}/follow", "/jobs/{job_id}/track", "/profile/edit/{section}", "/my-jobs/{job_id}",
             "/jobs/{job_id}/forget", *(form for form in PRIVATE_FORMS if form.startswith("/settings"))}
    found = {route.path for module in (account, pytest.importorskip("web.browse"), pytest.importorskip("web.quick"),
                                       pytest.importorskip("web.profile_pages"), pytest.importorskip("web.home"))
             for route in module.router.routes if "POST" in route.methods}
    assert found == known


# ---- privacy and trouble ---------------------------------------------------------------------------------------

def test_personal_pages_are_not_kept_by_the_browser(site):
    member(site)
    for page in ("/", "/jobs", "/companies", "/profile", "/settings", "/privacy"):
        assert site.get(page).headers["cache-control"] == "no-store", page
    site.post("/logout")
    assert site.get("/").headers["cache-control"] == "private, no-cache"


def test_nothing_personal_is_logged(site, caplog):
    with caplog.at_level(logging.DEBUG):
        code = sign_up(site)
        site.post("/login", data={"email": "asha@example.com", "password": "my wrong password"})
        site.post("/profile/edit/contact", data={"phone": "9876543210", "about": "my secret plan"})
        site.get("/profile")
    for text in ("asha", PASSWORD, "wrong password", code, "98765", "secret plan"):
        assert text not in caplog.text


def test_what_people_type_cannot_become_html(site):
    nasty = '"><script>alert(1)</script>'
    page = site.post("/signup", data={"name": nasty, "email": nasty, "password": nasty, "save": nasty, "answers": nasty})
    assert "<script>alert" not in page.text
    sign_up(site)
    site.post("/settings/name", data={"name": nasty})
    site.post("/profile/edit/education", data={"grad_year": "2027", "college": nasty, "branch": nasty, "degree": nasty})
    site.post("/profile/edit/skills", data={"skills": ["Python", nasty], "other_skills": nasty, "more_skills": nasty})
    site.post("/profile/edit/experience", data={"work_title": nasty, "work_company": nasty, "work_start": nasty,
                                                "work_end": nasty, "work_details": nasty})
    site.post("/profile/edit/contact", data={"about": nasty, "headline": nasty, "city": nasty})
    for page in ("/", "/profile", "/settings", f"/jobs/{JOBS['fit'].id}", "/profile/edit/skills", "/profile/edit/experience",
                 f"/jobs?q={nasty}", f"/companies?q={nasty}", f"/login?next={nasty}&save={nasty}"):
        text = site.get(page).text
        assert "<script>alert" not in text and " style=" not in text, page


def test_characters_that_cannot_be_stored(site):
    member(site, college="Test\0 College 🚀")
    assert "Test College 🚀" in site.get("/profile").text
    for address in ("/my-jobs/%00", "/jobs/%00/forget", "/jobs/a%00b/forget"):
        assert site.post(address, data={"stage": "applied"}).status_code == 404, address
    assert site.get("/companies/%00").status_code == site.get("/jobs/%00").status_code == 404


def test_without_a_database_the_rest_still_works(site, monkeypatch):
    monkeypatch.setattr(pages, "accounts", None)
    page = site.get("/").text
    assert "Create profile" not in page and "Log in" not in page
    assert site.get("/jobs").status_code == site.get("/companies/stripe").status_code == 200
    assert 'class="keep"' not in site.get("/jobs").text
    for address in ("/signup", "/login", "/forgot"):
        answer = site.get(address)
        assert answer.status_code == 503 and "Accounts are not open yet" in answer.text
    assert site.get("/healthz").json()["accounts"] == "off"


def test_when_the_database_stops_answering(site, monkeypatch):
    member(site)
    assert site.get("/healthz").json()["accounts"] == "ok"

    class Silent:
        def open(self):
            raise DatabaseDown("no answer from secret-server")

    monkeypatch.setattr(pages, "accounts", Silent())
    page = site.get("/companies")
    assert page.status_code == 200 and "We cannot reach your account right now" in page.text
    answer = site.get("/profile")
    assert answer.status_code == 503 and "We cannot reach your account" in answer.text and "secret" not in answer.text
    assert site.get("/healthz").json()["accounts"] == "not reachable"


def test_addresses_of_forms_lead_to_their_page(site):
    member(site)
    assert site.get("/settings/email").url.path == "/settings"
    assert site.get("/logout").url.path == "/"
    assert site.get(f"/jobs/{JOBS['fit'].id}/track").url.path == f"/jobs/{JOBS['fit'].id}"


def test_search_engines_stay_out_of_personal_pages(site):
    text = site.get("/robots.txt").text
    assert "Disallow: /company-list?" in text
    assert "Disallow: /profile" in text and "Disallow: /companies?" in text and "Disallow: /companies\n" not in text
