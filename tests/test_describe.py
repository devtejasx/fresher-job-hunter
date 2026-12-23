"""What we understand from a visitor's sentence or resume."""

import time
from datetime import date

import pytest

from matching.describe import LONG_TEXT, Described, read_description

TODAY = date(2026, 12, 24)


def read(text: str) -> Described:
    return read_description(text, TODAY)


def test_a_typical_sentence():
    found = read("I graduate in 2027 with 7.8 CGPA. I know Python, React and SQL, "
                 "and I can work in Bengaluru or remote.")
    assert found.grad_year == 2027 and found.cgpa == 7.8
    assert set(found.skills) == {"Python", "React", "SQL"}
    assert found.cities == ("Bengaluru",) and found.remote
    assert found.years is None and found.kinds == () and found.roles == ()


@pytest.mark.parametrize("text, year", [
    ("Final year CSE", 2027),                       # finals in December: results next June
    ("3rd year student", 2028),
    ("pre-final year", 2028),
    ("second year B.Tech", 2029),
    ("2026 batch", 2026),
    ("passed out in 2025", 2025),
    ("2026 graduate, java", 2026),
    ("B.Tech CSE, 2023 - 2027", 2027),              # the end of the degree
    ("python, 2027", 2027),                         # one lone year can only mean this
    ("2025 or 2026", None),                         # two: we do not guess
    ("python developer", None),
])
def test_graduation_year(text, year):
    assert read(text).grad_year == year


def test_final_year_changes_after_the_results():
    assert read_description("final year", date(2027, 5, 1)).grad_year == 2027
    assert read_description("final year", date(2027, 8, 1)).grad_year == 2028


@pytest.mark.parametrize("text, years", [
    ("fresher", 0), ("no experience", 0), ("1 year experience", 1), ("two years of experience in java", 2),
    ("1.5 years at a startup", 1.5), ("4 year degree", None), ("java", None),
])
def test_experience(text, years):
    assert read(text).years == years


@pytest.mark.parametrize("text, cgpa", [
    ("7.8 CGPA", 7.8), ("cgpa: 8", 8), ("8.25/10", 8.25), ("78%", None), ("3.5 GPA", None),
])
def test_marks(text, cgpa):
    assert read(text).cgpa == cgpa


@pytest.mark.parametrize("text, roles", [
    ("backend developer jobs", ("backend",)),
    ("AI internship", ("ml",)), ("internship in AI", ("ml",)),
    ("a role in data", ("data",)), ("data analyst", ("data",)),
    ("work as a frontend engineer", ("frontend",)),
    ("I know machine learning", ()),                # a skill, not a wish
])
def test_kind_of_work(text, roles):
    assert read(text).roles == roles


@pytest.mark.parametrize("text, kinds", [
    ("looking for an internship", ("internship",)),
    ("full-time or internship", ("fulltime", "internship")),
    ("did an internship at a bank", ()),            # already done, not a wish
])
def test_full_time_or_internship(text, kinds):
    assert read(text).kinds == kinds


def test_loosely_written_skills():
    assert set(read("i know react and c").skills) == {"React", "C"}
    assert read("I want to go to Pune and rest").skills == ()       # Go, REST: everyday words here
    assert read("golang, rest api").skills == ("Go", "REST APIs")


def test_a_resume_only_gives_year_marks_and_skills():
    resume = """Asha Example, Pune. B.Tech in Computer Science, Example University, 2023 - 2027. CGPA: 8.1
    Backend Developer Intern, Example Labs, 6 months. Built REST APIs with FastAPI and PostgreSQL.
    """ + "Worked with a team on Docker and Git. " * 20
    assert len(resume) > LONG_TEXT
    found = read(resume)
    assert found.grad_year == 2027 and found.cgpa == 8.1
    assert {"FastAPI", "PostgreSQL", "Docker"} <= set(found.skills)
    # Pune is an address here and the internship is over: neither is a wish.
    assert found.cities == () and found.kinds == () and found.roles == () and found.years is None


def test_hostile_text_is_read_quickly():
    """Without a limit, 10,000 tiny entries took two seconds."""
    start = time.perf_counter()
    for text in ("/10 " * 10_000, "8/10" * 10_000, "2023 - " * 6_000, "cgpa of " * 5_000):
        read(text)
    assert time.perf_counter() - start < 2


@pytest.mark.parametrize("text", ["", "   ", "hello there", "?" * 50_000])
def test_nothing_to_understand(text):
    assert not read(text)
