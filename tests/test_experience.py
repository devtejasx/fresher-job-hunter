import pytest

from filters.experience import parse_experience, parse_experience_from_description


@pytest.mark.parametrize("text, low, high", [
    ("0-2 years of experience", 0, 2),
    ("2–3 years of experience in Deep Learning", 2, 3),
    ("1 to 3 yrs", 1, 3),
    ("3+ years", 3, None),
    ("Minimum 2 years of experience", 2, None),
    ("at least 1 year of exp", 1, None),
    ("2 years or more", 2, None),
    ("3 years' experience with Java", 3, None),
    ("6 -9 years", 6, 9),
])
def test_requirements_are_found(text, low, high):
    match = parse_experience(text)
    assert match is not None
    assert (match.min_years, match.max_years) == (low, high)


@pytest.mark.parametrize("text", [
    "We are 10 years old",
    "6 months internship",
    "2026-2027 batch graduates",
    "B.Tech in Computer Science",
    "",
    None,
])
def test_non_requirements_are_ignored(text):
    assert parse_experience(text) is None


def test_first_stated_requirement_wins():
    match = parse_experience("0-1 years preferred; 3+ years in leadership is a plus")
    assert (match.min_years, match.max_years) == (0, 1)


def test_description_only_trusts_experience_sentences():
    description = "Founded 12+ years ago, we serve 5+ years of data.\nYou have 2-4 years of experience."
    match = parse_experience_from_description(description)
    assert (match.min_years, match.max_years) == (2, 4)
