"""The search box and its filters."""

from datetime import date, timedelta

import pytest

from openings.search import Search, prepare, search
from tests.test_matching import opening

TODAY = date(2026, 12, 24)
JOBS = [
    opening("react", title="Frontend Engineer", role="frontend", skills=["React", "TypeScript"], posted=TODAY),
    opening("java", title="Software Developer", role="software", skills=["Java"], cities=["Pune"], posted=TODAY - timedelta(days=10)),
    opening("reactive", title="SDE 1", role="backend", company="Reactive Labs", skills=["Go"], min_years=1, posted=TODAY - timedelta(days=40)),
    opening("ml", title="AI Research Intern", role="ml", kind="internship", skills=["Machine learning"], cities=[], remote=True, posted=TODAY),
    opening("senior", title="Senior Maintenance Engineer", role="devops", skills=["AWS"], min_years=6, posted=TODAY),
    opening("unsaid", title="QA Analyst", role="qa", skills=["C++"], min_years=None, posted=None, first_seen=TODAY),
    opening("closed", title="Frontend Developer", deadline=TODAY - timedelta(days=1), posted=TODAY),
]


def found(text: str = "", **wish) -> list[str]:
    jobs = search([prepare(job) for job in JOBS], Search(text=text, **wish), TODAY)
    return [job.url.rsplit("/", 1)[-1] for job in jobs]


@pytest.mark.parametrize("text, ids", [
    ("", ["react", "java", "reactive", "ml", "senior", "unsaid"]),          # not the one whose deadline has passed
    ("react", ["react", "reactive"]), ("ReactJS", ["react", "reactive"]),
    ("developer", ["react", "java", "reactive", "senior"]),                   # engineer, SDE and developer are one thing
    ("ml", ["ml"]), ("ai", ["ml"]),                                           # not "mAIntenance"
    ("c++", ["unsaid"]), ("go", ["reactive"]),
    ("software jobs in poona", []), ("java developer in pune", ["java"]), ("bangalore frontend", ["react"]),
    ("front-end", ["react"]), ("remote internship", ["ml"]), ("trainee", ["ml"]), ("jobs in the for", ["react", "java", "reactive", "ml", "senior", "unsaid"]),
    ("%$()[]*", ["react", "java", "reactive", "ml", "senior", "unsaid"]),
])
def test_words(text, ids):
    assert found(text) == ids


def test_words_in_the_title_come_first():
    jobs = [opening("mentions", title="Backend Engineer", skills=["React"]), opening("is", title="React Engineer")]
    assert [job.title for job in search([prepare(job) for job in jobs], Search(text="react"), TODAY)] == ["React Engineer", "Backend Engineer"]


@pytest.mark.parametrize("wish, ids", [
    ({"cities": ("Pune",)}, ["java"]), ({"remote": True}, ["ml"]), ({"cities": ("Pune",), "remote": True}, ["java", "ml"]),
    ({"roles": ("qa", "ml")}, ["ml", "unsaid"]), ({"kinds": ("internship",)}, ["ml"]),
    ({"years": "0"}, ["react", "java", "ml"]), ({"years": "1"}, ["react", "java", "reactive", "ml"]),
    ({"posted": "7"}, ["react", "ml", "senior", "unsaid"]), ({"years": "nonsense"}, ["react", "java", "reactive", "ml", "senior", "unsaid"]),
])
def test_filters(wish, ids):
    assert found(**wish) == ids


def test_counting_filters():
    assert Search(text="x").filters == 0
    assert Search(cities=("Pune", "Goa"), remote=True, years="0", posted="7").filters == 5
