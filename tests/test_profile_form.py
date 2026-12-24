"""What people type into the profile, and what a resume fills in."""

from datetime import date

import pytest

from accounts.profile import FullProfile
from accounts.resume_reader import fill_from_resume, read_details
from web.pages import Posted
from web.profile_form import (
    as_values,
    read_github,
    read_link,
    read_linkedin,
    read_phone,
    read_section,
)

TODAY = date(2026, 12, 24)


@pytest.mark.parametrize("typed, phone", [
    ("", ""), ("9876543210", "+91 98765 43210"), ("98765 43210", "+91 98765 43210"), ("+91-98765-43210", "+91 98765 43210"),
    ("09876543210", "+91 98765 43210"), ("(+91) 98765 43210", "+91 98765 43210"), ("+1 415 555 0123", "+14155550123"),
])
def test_phone_numbers(typed, phone):
    assert read_phone(typed) == phone


@pytest.mark.parametrize("typed", ["12345", "1234567890", "98765432101", "+91 1234567890", "call me", "98765 4321O", "+12"])
def test_wrong_phone_numbers(typed):
    with pytest.raises(ValueError):
        read_phone(typed)


@pytest.mark.parametrize("typed, link", [
    ("", ""), ("example.com/me", "https://example.com/me"), ("http://example.com", "http://example.com"),
    ("https://drive.google.com/file/d/1a_B/view?usp=sharing", "https://drive.google.com/file/d/1a_B/view?usp=sharing"),
])
def test_links(typed, link):
    assert read_link(typed) == link


@pytest.mark.parametrize("typed", [
    "javascript:alert(1)", "JAVASCRIPT:alert(1).com", "data:text/html,<b>.x", "mailto:a@b.com", "ftp://example.com", "example",
    "https://user:pw@example.com", "https://exa mple.com", 'https://example.com/"onclick=x', "http://[", "https://" + "a" * 300 + ".com",
    "//evil.example", "file:///C:/x.txt",
])
def test_links_that_are_refused(typed):
    with pytest.raises(ValueError, match="Write a web address"):
        read_link(typed)


@pytest.mark.parametrize("typed", ["asha-codes", "@asha-codes", "github.com/asha-codes", "https://www.github.com/asha-codes/chat?tab=x"])
def test_github(typed):
    assert read_github(typed) == "https://github.com/asha-codes"


@pytest.mark.parametrize("typed", ["linkedin.com/in/asha-rao", "https://in.linkedin.com/in/asha-rao/?locale=en", "in/asha-rao", "asha-rao"])
def test_linkedin(typed):
    assert read_linkedin(typed) == "https://www.linkedin.com/in/asha-rao"


def test_profiles_somewhere_else_are_refused():
    for typed in ("gitlab.com/asha", "https://github.com/", "asha rao"):
        with pytest.raises(ValueError):
            read_github(typed)
    for typed in ("linkedin.com/company/stripe", "https://www.linkedin.com/feed/", "a", "asha rao"):
        with pytest.raises(ValueError):
            read_linkedin(typed)


def section(name: str, *pairs: tuple[str, str], old: FullProfile | None = None):
    return read_section(name, Posted(pairs), old or FullProfile())


def test_marks():
    sent = section("education", ("cgpa", " 7,85 "), ("class12", "91.4%"), ("class10", "100"), ("backlogs", "3"), ("degree", "BCA"))
    assert (sent.profile.cgpa, sent.profile.class12, sent.profile.class10, sent.profile.backlogs) == (7.85, 91.4, 100, 3)
    sent = section("education", ("cgpa", "78"), ("class12", "ninety"), ("class10", "101"), ("grad_year", "1999"),
                   ("backlogs", "-1"), ("degree", "PhD in Magic"))
    assert set(sent.errors) == {"cgpa", "class12", "class10", "grad_year"} and sent.profile is None
    assert sent.values["cgpa"] == "78" and sent.values["class12"] == "ninety"       # shown again as typed
    assert sent.values["degree"] == "" and sent.values["backlogs"] == ""


def test_an_emptied_field_is_forgotten():
    old = FullProfile(cgpa=8, college="Test College", skills=("Python",))
    sent = section("education", ("cgpa", ""), ("college", ""), old=old)
    assert sent.profile.cgpa is None and sent.profile.college == "" and sent.profile.skills == ("Python",)


def test_typed_skills_and_skills_we_do_not_know():
    sent = section("skills", ("skills", "Python"), ("skills", "Witchcraft"), ("more_skills", "reactjs, public speaking, python"),
                   ("other_skills", "Tally"))
    assert sent.profile.skills == ("Python", "React") and sent.profile.other_skills == ("Tally", "public speaking")


def test_long_texts_are_cut_and_lists_are_limited():
    pairs = [(f"project_{name}", "x" * 5000) for _ in range(30) for name in ("name", "details")]
    pairs += [("project_link", "")] * 30
    sent = section("experience", *pairs)
    assert len(sent.profile.projects) == 8 and len(sent.profile.projects[0].details) == 1500
    assert len(section("contact", ("about", "y" * 9000)).profile.about) == 1000


def test_values_are_shown_the_way_people_write_them():
    values = as_values(FullProfile(cgpa=8.0, grad_year=2027, years=1, remote=True, cities=("Pune",)))
    assert (values["cgpa"], values["grad_year"], values["years"], values["remote"], values["cities"]) == ("8", "2027", "1", True, ["Pune"])
    assert values["class10"] == "" and values["work"] == []


# ---- resumes --------------------------------------------------------------------------------------

RESUME = """ASHA RAO
Bengaluru, India | +91 98765-43210 | asha@example.com | LinkedIn | GitHub
Backend developer who likes simple systems.
EDUCATION
Vidya Institute of Technology, Bengaluru - B.Tech, Computer Science and Engineering 2023 - 2027
CGPA: 8.12 / 10
Sunrise Pre-University College, Class XII (CBSE) 91.4%, 2023
Hill View School, Class X (CBSE) 94 %, 2021
EXPERIENCE
Backend intern at the College of Arts, built an app for 300 students
SKILLS
Python, Java, SQL, React, Docker, Git, Linux, Kafka
""" + "Some more lines about projects that go on for a while, so this counts as a document. " * 5
LINKS = ("https://www.linkedin.com/in/asha-rao-dev/", "https://github.com/asha-codes", "https://github.com/asha-codes/mess",
         "https://asharao.dev/", "mailto:asha@example.com")


def test_a_resume_fills_the_empty_fields():
    profile, found = fill_from_resume(FullProfile(), RESUME, LINKS, TODAY)
    assert profile.college == "Vidya Institute of Technology"               # not the school, not the customer
    assert (profile.degree, profile.branch, profile.grad_year) == ("B.Tech / B.E.", "Computer Science", 2027)
    assert (profile.cgpa, profile.class12, profile.class10) == (8.12, 91.4, 94)
    assert (profile.phone, profile.city) == ("+91 98765 43210", "Bengaluru")
    assert profile.github == "https://github.com/asha-codes" and profile.website == "https://asharao.dev"
    assert profile.linkedin == "https://www.linkedin.com/in/asha-rao-dev"
    assert {"Python", "Java", "SQL", "React", "Docker", "Git", "Linux", "Kafka"} <= set(profile.skills)
    assert profile.cities == () and profile.kinds == ()                     # an address is not a wish
    assert found[0] == "graduation year" and found[-1].endswith(" skills")


def test_a_resume_never_replaces_an_answer():
    mine = FullProfile(college="My College", cgpa=9, skills=("C++",), phone="+91 90000 00000")
    profile, found = fill_from_resume(mine, RESUME, LINKS, TODAY)
    assert (profile.college, profile.cgpa, profile.phone, profile.skills[0]) == ("My College", 9, "+91 90000 00000", "C++")
    assert "college" not in found and "CGPA" not in found
    assert fill_from_resume(profile, RESUME, LINKS, TODAY)[1] == []         # the same file again: nothing new


@pytest.mark.parametrize("text, name, value", [
    ("M.Tech in CSE, 2026. B.Tech, 2024", "degree", "M.Tech / M.E."),
    ("Master of Computer Applications", "degree", "MCA"),
    ("BE (Electronics and Communication)", "degree", "B.Tech / B.E."),
    ("to be in time", "degree", None), ("bachelor party planning", "degree", None),
    ("B.E. Electronics & Communication", "branch", "Electronics and Communication"),
    ("ID 98765432101234", "phone", None), ("Phone 5876543210", "phone", None), ("+91-9876543210", "phone", "+91 98765 43210"),
    ("Education\nIIT Madras | 2022 - 2026", "college", "IIT Madras"),
    ("Client: Test University portal", "college", None),
    ("12th: 88.5%", "class12", 88.5), ("SSLC - 90%", "class10", 90), ("Class XII with 5 friends", "class12", None),
    ("https://leetcode.com/asha", "website", None),
])
def test_single_details(text, name, value):
    assert read_details(text, ()).get(name) == value
