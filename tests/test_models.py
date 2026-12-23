from datetime import date

import pytest
from pydantic import ValidationError

from extraction.models import JobPosting

BASE = {
    "title": "Software Engineer I",
    "company": "CRED",
    "apply_url": "https://jobs.lever.co/cred/1/apply",
    "source_url": "https://jobs.lever.co/cred/1",
}


def test_ai_placeholders_become_none():
    job = JobPosting(**BASE, location="  Not specified ", academic_cutoff="N/A")
    assert job.location is None
    assert job.academic_cutoff is None


def test_dates_are_parsed_or_dropped():
    job = JobPosting(**BASE, posted_date="2026-12-01", application_deadline="next Friday")
    assert job.posted_date == date(2026, 12, 1)
    assert job.application_deadline is None


def test_skills_are_cleaned_and_deduplicated():
    job = JobPosting(**BASE, skills=[" Python ", "python", "", "Java", 7])
    assert job.skills == ["Python", "Java"]


def test_academic_cutoff_needs_a_number():
    assert JobPosting(**BASE, academic_cutoff="B.Tech in Computer Science").academic_cutoff is None
    assert JobPosting(**BASE, academic_cutoff="7.0 CGPA and above").academic_cutoff == \
        "7.0 CGPA and above"


def test_sentence_long_skills_are_dropped():
    sentence = "Deep expertise in PostgreSQL administration and performance tuning."
    assert JobPosting(**BASE, skills=["PostgreSQL", sentence]).skills == ["PostgreSQL"]


def test_bad_experience_max_is_dropped():
    job = JobPosting(**BASE, min_experience_years=3, max_experience_years=0)
    assert job.min_experience_years == 3
    assert job.max_experience_years is None


def test_invalid_url_is_rejected():
    with pytest.raises(ValidationError):
        JobPosting(**{**BASE, "apply_url": "javascript:apply()"})


def test_negative_experience_is_rejected():
    with pytest.raises(ValidationError):
        JobPosting(**BASE, min_experience_years=-1)
