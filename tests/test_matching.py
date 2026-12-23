"""Which openings a visitor sees, in which group, and with which explanation."""

from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from matching.matcher import State, match, years_text
from matching.profile import Profile
from openings.models import Opening
from openings.requirements import FRESHER, PREFERRED, STATED, TITLE, UNKNOWN

TODAY = date(2026, 12, 24)


def opening(id_="1", **fields) -> Opening:
    values = {"id": id_, "board": "lever:acme", "company": "ACME", "title": f"Job {id_}",
              "url": f"https://a.com/{id_}", "role": "backend", "kind": "fulltime",
              "cities": ["Bengaluru"], "min_years": 0, "max_years": 2, "years_basis": STATED,
              "skills": ["Python", "SQL"], "posted": TODAY - timedelta(days=3), "first_seen": TODAY}
    values.update(fields)
    return Opening(**values)


def where(job: Opening, **profile) -> str:
    """The group one opening lands in: fit, check, near or hidden:<reason>."""
    result = match(Profile(**profile), [job], TODAY)
    for group in ("fit", "check", "near"):
        if getattr(result, group):
            return group
    return "hidden:" + next(iter(result.hidden), "closed")


# ---- what the job asks for ---------------------------------------------------

@pytest.mark.parametrize("job, years, expected", [
    (dict(min_years=0, max_years=2), 0, "fit"),
    (dict(min_years=1, max_years=3), 0, "near"),               # one year short
    (dict(min_years=2, max_years=None), 0, "hidden:experience"),
    (dict(min_years=2, max_years=None), 3, "fit"),
    (dict(min_years=0, max_years=2), 5, "hidden:experience"),  # asks for people with less
    (dict(min_years=0, max_years=2), 3, "fit"),                # just above is fine
    (dict(min_years=0, years_basis=FRESHER, max_years=None), 0, "fit"),
    (dict(min_years=0, years_basis=FRESHER, max_years=None), 4, "hidden:experience"),
    (dict(min_years=None, max_years=None, years_basis=UNKNOWN), 0, "check"),
    (dict(min_years=5, max_years=None, years_basis=TITLE), 0, "hidden:experience"),
    (dict(min_years=5, max_years=None, years_basis=TITLE), 6, "check"),
    (dict(min_years=0, max_years=None, years_basis=TITLE), 0, "check"),
    (dict(min_years=4, max_years=None, years_basis=PREFERRED), 0, "hidden:experience"),
])
def test_experience(job, years, expected):
    assert where(opening(**job), years=years) == expected


def test_batch():
    job = opening(batches=[2026, 2027])
    assert where(job, grad_year=2027) == "fit"
    assert where(job, grad_year=2025) == "hidden:batch"
    assert where(job) == "check"                               # year not answered: ask


def test_marks():
    job = opening(cgpa=8.0)
    assert where(job, cgpa=8.4) == "fit"
    assert where(job, cgpa=6.4) == "hidden:marks"
    assert where(job) == "check"
    assert where(opening(marks_quote="60%"), cgpa=8.4) == "check"   # a CGPA is not a percentage


def test_things_the_form_cannot_know_go_to_check():
    assert where(opening(college="Asks for IIT graduates")) == "check"
    assert where(opening(posted=TODAY - timedelta(days=500))) == "check"
    assert where(opening(), grad_year=2029) == "check"         # full-time, still two years to go
    assert where(opening(kind="internship"), grad_year=2029) == "fit"


def test_closed_openings_are_not_shown():
    assert where(opening(deadline=TODAY - timedelta(days=1))) == "hidden:closed"


def test_every_shown_opening_explains_itself():
    result = match(Profile(grad_year=2027), [opening(batches=[2027])], TODAY)
    checks = {c.about: (c.state, c.text) for c in result.fit[0].checks}
    assert checks == {"experience": (State.MET, "0-2 years asked"),
                      "batch": (State.MET, "For 2027 graduates")}


# ---- what the visitor wants ----------------------------------------------------

def test_place():
    assert where(opening(), cities=("Bengaluru",)) == "fit"
    assert where(opening(), cities=("Bangalore",)) == "fit"    # other spelling
    assert where(opening(), cities=("Pune",)) == "hidden:wishes"
    assert where(opening(cities=[], remote=True), remote=True) == "fit"
    assert where(opening(cities=[], remote=True), cities=("Pune",)) == "hidden:wishes"
    assert where(opening(cities=[]), cities=("Pune",)) == "fit"  # "India", city not stated


def test_role_and_kind():
    assert where(opening(role="data"), roles=("backend",)) == "hidden:wishes"
    assert where(opening(role="software"), roles=("backend",)) == "fit"   # general SDE job
    assert where(opening(role="software"), roles=("data",)) == "hidden:wishes"
    assert where(opening(kind="internship"), kinds=("fulltime",)) == "hidden:wishes"
    assert where(opening(kind="contract"), kinds=("fulltime",)) == "fit"


def test_suggestions_count_openings_one_wish_away():
    jobs = [opening("1", cities=["Pune"]), opening("2", cities=["Pune", "Chennai"]),
            opening("3", role="data"),
            opening("4", role="data", cities=["Pune"]),         # two wishes away: not counted
            opening("5", cities=["Pune"], min_years=9)]         # not eligible anyway
    result = match(Profile(cities=("Bengaluru",), roles=("backend",)), jobs, TODAY)
    assert [(s.field, s.value, s.count) for s in result.suggestions] == [
        ("cities", "Pune", 2), ("cities", "Chennai", 1), ("roles", "data", 1)]


# ---- skills and order ------------------------------------------------------------

def test_shared_and_missing_skills():
    found = match(Profile(skills=("python", "git")), [opening()], TODAY).fit[0]
    assert found.have == ("Python",) and found.missing == ("SQL",)


def test_better_skill_match_comes_first():
    jobs = [opening("none", skills=["Go", "Rust", "C"]), opening("both", skills=["Python", "SQL"]),
            opening("one", skills=["Python", "Go"])]
    result = match(Profile(skills=("Python", "SQL")), jobs, TODAY)
    assert [m.opening.id for m in result.fit] == ["both", "one", "none"]


def test_newer_comes_first_when_all_else_is_equal():
    jobs = [opening("old", posted=TODAY - timedelta(days=80)), opening("new", posted=TODAY)]
    assert [m.opening.id for m in match(Profile(), jobs, TODAY).fit] == ["new", "old"]


# ---- the profile -------------------------------------------------------------------

def test_profile_ignores_unknown_choices_and_cleans_skills():
    profile = Profile(roles=("backend", "astronaut"), cities=("bangalore", "Atlantis"),
                      skills=("reactjs", "React", "juggling"))
    assert (profile.roles, profile.cities, profile.skills) == (("backend",), ("Bengaluru",), ("React",))


@pytest.mark.parametrize("bad", [{"cgpa": 78}, {"grad_year": 1950}, {"years": -1}, {"kinds": ("x",)}])
def test_impossible_answers_are_refused(bad):
    with pytest.raises(ValidationError):
        Profile(**bad)


def test_years_text():
    assert [years_text(0, 2), years_text(3, None), years_text(1, 1), years_text(2, 2)] == \
        ["0-2 years", "3+ years", "1 year", "2 years"]
