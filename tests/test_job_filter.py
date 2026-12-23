import pytest

from config.filters import load_filter_config
from extraction.models import JobPosting
from filters.job_filter import Verdict, evaluate_job, screen_listing
from filters.text import find_phrases

CONFIG = load_filter_config()  # the real config/filters.toml


def job(**fields) -> JobPosting:
    base = {"title": "Software Engineer", "company": "ACME", "location": "Bengaluru, India",
            "apply_url": "https://jobs.lever.co/acme/1", "source_url": "https://jobs.lever.co/acme/1"}
    base.update(fields)
    return JobPosting(**base)


# ---- whole-word matching -------------------------------------------------

def test_phrases_match_whole_words_only():
    assert find_phrases("Team Lead - Backend", ["lead"]) == ["lead"]
    assert find_phrases("Leading fintech", ["lead"]) == []
    assert find_phrases("SDE-2", ["sde 2"]) == ["sde 2"]
    assert find_phrases("C++ and Node.js", ["c++", "node.js"]) == ["c++", "node.js"]
    assert find_phrases("MySQL", ["sql"]) == []


# ---- listing screen (title + location only) ------------------------------

@pytest.mark.parametrize("title", [
    "Software Engineer", "SDE 1", "Software Development Engineer - I", "Backend Developer",
    "Associate Software Engineer", "Graduate Engineer Trainee", "Software Engineering Intern",
    "Python Developer", "Member of Technical Staff",
])
def test_target_titles_pass(title):
    assert screen_listing(title, "Bengaluru", CONFIG).verdict is Verdict.UNKNOWN


@pytest.mark.parametrize("title, check", [
    ("Senior Software Engineer", "seniority"),
    ("Sr. Backend Developer", "seniority"),
    ("SDE II", "seniority"),
    ("SDE-2", "seniority"),
    ("Lead Software Engineer", "seniority"),
    ("Engineering Manager", "seniority"),
    ("Staff Software Engineer", "seniority"),
    ("Trainee - Recruitment Coordinator", "role"),
    ("Intern", "role"),
    ("Sales Engineer", "role"),
    ("Product Designer", "role"),
])
def test_wrong_titles_are_rejected(title, check):
    decision = screen_listing(title, "Bengaluru", CONFIG)
    assert decision.verdict is Verdict.REJECTED
    assert check in [f.check for f in decision.rejections]


@pytest.mark.parametrize("location, ok", [
    ("Hybrid in Bangalore, India", True),
    ("Gurugram", True),
    ("Remote", True),            # accept_remote_without_country = true
    (None, True),                # unknown is not a reason to reject
    ("Basking Ridge, New Jersey", False),
    ("Singapore", False),
])
def test_locations(location, ok):
    decision = screen_listing("Software Engineer", location, CONFIG)
    assert (decision.verdict is not Verdict.REJECTED) is ok


# ---- full evaluation -----------------------------------------------------

def test_confirmed_fresher_job_is_eligible():
    decision = evaluate_job(job(experience_text="0-1 years", min_experience_years=0,
                                skills=["Python", "SQL"]), CONFIG)
    assert decision.verdict is Verdict.ELIGIBLE
    assert decision.matched_skills == ("python", "sql")


def test_fresher_phrase_confirms_eligibility():
    decision = evaluate_job(job(experience_text="Freshers can apply"), CONFIG)
    assert decision.verdict is Verdict.ELIGIBLE


def test_no_experience_info_is_unknown_not_eligible():
    assert evaluate_job(job(), CONFIG).verdict is Verdict.UNKNOWN


def test_two_plus_years_is_rejected():
    decision = evaluate_job(job(experience_text="2+ years of experience"), CONFIG)
    assert decision.verdict is Verdict.REJECTED


def test_higher_minimum_wins_when_ai_and_text_disagree():
    # AI said 0, but the copied sentence says 3+: be safe and reject.
    decision = evaluate_job(job(min_experience_years=0, experience_text="3+ years"), CONFIG)
    assert decision.verdict is Verdict.REJECTED


def test_description_is_used_when_nothing_else_is_known():
    decision = evaluate_job(job(description="About us.\nYou have 3-5 years of experience."), CONFIG)
    assert decision.verdict is Verdict.REJECTED


def test_mentoring_interns_in_description_does_not_mean_fresher():
    decision = evaluate_job(job(description="You will mentor interns and new hires."), CONFIG)
    assert decision.verdict is Verdict.UNKNOWN


def test_cgpa_cutoff_is_rejected():
    decision = evaluate_job(job(experience_text="0-2 years", academic_cutoff="7.5 CGPA"), CONFIG)
    assert decision.verdict is Verdict.REJECTED
    assert decision.rejections[0].check == "education"


def test_every_decision_is_explained():
    lines = evaluate_job(job(experience_text="0-2 years"), CONFIG).explain()
    assert any(line.startswith("+ experience") for line in lines)
    assert len(lines) == 5
