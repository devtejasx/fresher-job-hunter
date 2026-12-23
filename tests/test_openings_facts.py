"""Reading facts out of job postings. Examples are shortened from real openings."""

from datetime import date

import pytest

from openings.collectors import RawJob, html_to_lines, parse_day
from openings.facts import build_opening, is_wanted, job_part, read_kind
from openings.places import read_places
from openings.requirements import (
    FRESHER,
    PREFERRED,
    STATED,
    TITLE,
    UNKNOWN,
    read_batches,
    read_college,
    read_experience,
    read_marks,
)
from openings.roles import role_of
from openings.skills import load_skills

TODAY = date(2026, 12, 24)
SKILLS = load_skills()


# ---- roles -----------------------------------------------------------------

@pytest.mark.parametrize("title, role", [
    ("Software Engineer, Backend", "backend"),
    ("Backend Engineer - AI Platform", "backend"),            # the job, not the team
    ("Software Development Engineer 2, Frontend", "frontend"),
    ("Java Full Stack Developer", "fullstack"),
    ("Senior Android Engineer", "mobile"),
    ("Data Analyst", "data"),
    ("Machine Learning Intern", "ml"),
    ("Site Reliability Engineer", "devops"),
    ("SDET 2 - Platform", "qa"),
    ("Security Researcher - Intern", "security"),
    ("SoC RTL Design Engineer", "embedded"),
    ("Technical Support Engineer", "support"),
    ("Forward-Deployed Engineer - India", "solutions"),
    ("Member of Technical Staff - FlashArray", "software"),
    ("SDE2 - Customer Experience (L2)", "software"),
    ("Senior Salesforce Developer, Service Cloud", "software"),
])
def test_software_titles_get_a_role(title, role):
    assert role_of(title) == role


@pytest.mark.parametrize("title", [
    "Account Executive", "Engineering Manager", "Product Manager", "Mechanical Design Engineer",
    "Generative AI Associate - Flexible Hours", "AI Data Specialist - Hindi", "Data Entry Intern",
    "Head of Engineering", "UI/UX Designer", "Junior Electrical Engineer (Data Centre)",
])
def test_other_jobs_are_left_out(title):
    assert role_of(title) is None


# ---- places ----------------------------------------------------------------

@pytest.mark.parametrize("locations, workplace, cities, remote", [
    (["Bengaluru-VTP, India"], None, ("Bengaluru",), False),
    (["IND - Gurgaon"], None, ("Delhi NCR",), False),
    (["Remote - India"], None, (), True),
    (["Bangalore, India", "Pune, India"], "hybrid", ("Bengaluru", "Pune"), False),
    (["Chennai"], "remote", ("Chennai",), True),
])
def test_indian_places(locations, workplace, cities, remote):
    places = read_places(locations, workplace)
    assert places.in_india and places.cities == cities and places.remote is remote


@pytest.mark.parametrize("location", ["Indianapolis, Indiana", "Hyderabad, Sindh, Pakistan",
                                      "Remote", "San Francisco", ""])
def test_places_outside_india(location):
    assert not read_places([location]).in_india


# ---- experience ------------------------------------------------------------

@pytest.mark.parametrize("title, text, low, high, basis", [
    ("Engineer", "0-2 years of experience", 0, 2, STATED),
    ("Engineer", "5 or more years of relevant experience", 5, None, STATED),
    ("Engineer", "Minimum of 5 years’ programming experience", 5, None, STATED),
    ("Engineer", "three (3) years of experience in Java", 3, None, STATED),
    ("Engineer", "1 year to 2 years of experience in SQL", 1, 2, STATED),
    ("Engineer", "EXPERIENCE - 3 to 12 years, level set by experience", 3, 12, STATED),
    # several numbers: the largest minimum is the real bar
    ("Engineer", "5+ years of software experience\n2+ years with Kafka", 5, None, STATED),
    # only the industry is optional here, not the years
    ("Engineer", "5+ years in hardware engineering, preferably in aerospace", 5, None, STATED),
    ("Engineer", "Preferred Qualifications\n3+ years in security", 3, None, PREFERRED),
    ("Engineer", "Nice to have\n2+ years in AI\nMandatory skills\nMinimum of 4 years", 4, None, STATED),
    ("Backend Developer (5-7 Yrs)", "Great team", 5, 7, STATED),
    ("Engineer", "Desired Qualifications\n4- 8 years of relevant experience", 4, 8, STATED),
    ("Engineer", "What will make you successful\n5-8 years building backends", 5, 8, STATED),
    ("Engineer", "8 years+ experience along with a BS", 8, None, STATED),
    ("System Administrator I", "Preferred qualifications:\n5+ years supporting users", 5, None, PREFERRED),
    # freshers
    ("SDE", "Freshers are welcome, as are candidates with 1–2 years of experience", 0, None, FRESHER),
    ("Graduate Engineer Trainee", "Join us", 0, None, FRESHER),
    # nothing stated: the title gives a hint, or we say we do not know
    ("Senior Software Engineer", "Join us", 5, None, TITLE),
    ("SDE II", "Join us", 2, None, TITLE),
    ("Software Engineer I", "Join us", 0, None, TITLE),
    ("Software Engineer", "Join us", None, None, UNKNOWN),
])
def test_experience(title, text, low, high, basis):
    found = read_experience(title, text)
    assert (found.min_years, found.max_years, found.basis) == (low, high, basis)


@pytest.mark.parametrize("text", [
    "Founded 12 years ago, we have 30+ years of combined experience as founders",
    "A 4-year degree in Computer Science",
    "15 years of full time education",
    "You sign a 2 years service agreement",
    "You will mentor freshers and interns",
    "In the last 3 years we have grown fast",
])
def test_years_that_are_not_requirements(text):
    assert read_experience("Software Engineer", text).basis == UNKNOWN


def test_internships_need_no_experience():
    assert read_experience("SDE Intern", "3+ years of company history", internship=True).min_years == 0


# ---- batch, marks, college ---------------------------------------------------

@pytest.mark.parametrize("title, text, years", [
    ("SDE", "Open to 2026 and 2027 graduates", [2026, 2027]),
    ("SDE", "Batch: 2025-2027 pass outs", [2025, 2026, 2027]),
    ("Quant Researcher - 2027 Batch", "Graduation year should be 2026", [2027]),
    ("SDE", "Founded in 2024", []),
])
def test_batches(title, text, years):
    assert read_batches(title, text) == years


def test_marks():
    assert read_marks("Minimum 7.5 CGPA").cgpa == 7.5
    assert read_marks("60% throughout academics").quote == "60%"
    assert read_marks("GPA of 3.5 or higher").cgpa is None      # American 4-point scale
    assert read_marks("We keep 99% uptime") is None


def test_college_notes():
    assert read_college("B.Tech from an IIT") == "Asks for IIT graduates"
    assert read_college("A degree from a Tier 1 college") == "Asks for tier-1 college graduates"
    assert read_college("IITians are preferred") == "Prefers IIT graduates"
    assert read_college("Founded by IIT graduates") is None


# ---- skills ------------------------------------------------------------------

@pytest.mark.parametrize("text, skills", [
    ("Java, JavaScript or Go. Go beyond and react quickly.", ["Java", "JavaScript", "Go"]),
    ("Experience with C, C++ and .NET Core", ["C", "C++", ".NET"]),
    ("C-level talks, the R&D team, excel at work", []),
    ("React.js, Node.js and MongoDB", ["React", "Node.js", "MongoDB"]),
])
def test_skills_in_job_text(text, skills):
    assert SKILLS.find(text) == skills


def test_skills_typed_by_a_visitor():
    found, unknown = SKILLS.from_visitor("python, c, reactjs, Tally")
    assert set(found) == {"Python", "C", "React"} and unknown == ["Tally"]


def test_skills_from_a_pasted_resume():
    resume = "Built REST APIs in Node.js and PostgreSQL at a startup.\nLanguages: Python, C++"
    found, _ = SKILLS.from_visitor(resume)
    assert set(found) == {"REST APIs", "Node.js", "PostgreSQL", "Python", "C++"}


# ---- the whole opening -------------------------------------------------------

def raw(**fields) -> RawJob:
    values = {"source": "lever", "company": "ACME", "title": "SDE 1", "url": "https://a.com/1",
              "locations": ("Bengaluru, India",), "description": "0-1 years. Python and SQL."}
    values.update(fields)
    return RawJob(**values)


def test_build_opening():
    opening = build_opening(raw(posted=date(2026, 12, 1)), "lever:acme", today=TODAY)
    assert (opening.company, opening.role, opening.kind) == ("ACME", "software", "fulltime")
    assert opening.cities == ["Bengaluru"] and opening.skills == ["Python", "SQL"]
    assert (opening.min_years, opening.max_years) == (0, 1)
    assert opening.first_seen == TODAY


def test_unwanted_jobs_are_not_built():
    assert build_opening(raw(title="Sales Manager"), "x", today=TODAY) is None
    assert build_opening(raw(locations=("London",)), "x", today=TODAY) is None
    assert build_opening(raw(deadline=date(2026, 12, 1)), "x", today=TODAY) is None  # closed
    assert not is_wanted(raw(title="Sales Manager"))


def test_kind_of_job():
    assert read_kind("SDE Intern", None) == "internship"
    assert read_kind("SDE", "Intern") == "internship"
    assert read_kind("QA Engineer - Contract", None) == "contract"
    assert read_kind("International Platform Engineer", "Full-time") == "fulltime"


def test_skills_named_in_about_us_are_ignored():
    text = ("About us\nWe work with Salesforce and SAP.\nAbout the role\n"
            + "You will write Java services.\n" + "More about the work. " * 40)
    assert "Salesforce" not in job_part(text) and "Java" in job_part(text)


def test_html_and_dates():
    assert html_to_lines("<p>One&nbsp;two</p><ul><li>𝗧𝗵𝗿𝗲𝗲</li></ul>") == "One two\nThree"
    assert parse_day("2026-12-16T05:40:18-05:00") == date(2026, 12, 16)
    assert parse_day(1795675777902) == date(2026, 11, 26)
    assert parse_day("soon") is None and parse_day(None) is None
