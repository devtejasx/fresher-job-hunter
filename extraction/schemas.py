"""Schemas that tell Firecrawl's AI WHAT to extract from a page.

Firecrawl turns these pydantic classes into JSON Schema and sends them, with a
prompt, to its language model. The ``description=`` text on each field is read
by the AI, so it is written as instructions.

Important design choice: almost every field is optional (``| None``). If a page
does not state the experience requirement, we WANT ``None`` ("unknown") rather
than a guess. Phase 3 relies on telling "unknown" apart from "0 years".

These classes describe the AI's raw answer. They are NOT trusted yet;
``extraction.models.JobPosting`` validates and cleans them.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

LISTING_PROMPT = (
    "This is a company careers page that lists job openings. Return every job "
    "opening shown on the page with its title, location and the link to its "
    "own detail page. Copy text exactly as shown. Do not invent jobs or links; "
    "use null when a value is not on the page."
)

DETAIL_PROMPT = (
    "This page describes ONE job opening. Extract its details from the job "
    "description, not from application-form questions. Copy the title, "
    "location and experience requirement exactly as written, keeping their "
    "original capitalization. Use null for anything the page does not state - "
    "never guess. Write dates as YYYY-MM-DD."
)


class ListingItem(BaseModel):
    """One row on a careers listing page."""

    title: str = Field(description="Job title exactly as shown on the page")
    location: str | None = Field(
        default=None, description="Location text as shown, e.g. 'Bengaluru, India' or 'Remote'"
    )
    url: str | None = Field(
        default=None, description="The href of the link to this job's own detail page"
    )


class ListingPage(BaseModel):
    """Everything on a careers listing page."""

    jobs: list[ListingItem] = Field(
        default_factory=list, description="Every job opening listed on the page"
    )


class JobDetail(BaseModel):
    """The details of a single job posting."""

    title: str | None = Field(default=None, description="Job title")
    company: str | None = Field(default=None, description="Hiring company name")
    location: str | None = Field(
        default=None, description="Work location(s), including 'Remote' if stated"
    )
    experience_required: str | None = Field(
        default=None,
        description="Experience requirement copied exactly, e.g. '0-2 years' or "
        "'3+ years'. null if the page does not mention experience.",
    )
    min_experience_years: float | None = Field(
        default=None, description="Minimum years of experience required as a number. "
        "0 for freshers/new graduates. null if not stated."
    )
    max_experience_years: float | None = Field(
        default=None, description="Maximum years of experience as a number, null if not stated"
    )
    employment_type: str | None = Field(
        default=None, description="Full-time, Part-time, Internship, Contract, etc."
    )
    skills: list[str] = Field(
        default_factory=list,
        description="Technical skills, languages and tools the job asks for, as short "
        "names of 1-4 words each, e.g. 'Python', 'PostgreSQL', 'REST APIs'",
    )
    academic_cutoff: str | None = Field(
        default=None,
        description="ONLY a numeric minimum score, copied exactly, e.g. '7.0 CGPA and "
        "above' or '60% throughout 10th, 12th and graduation'. A degree requirement "
        "without a number (e.g. 'B.Tech in CS') is NOT a cutoff: use null.",
    )
    posted_date: str | None = Field(default=None, description="Date posted, YYYY-MM-DD")
    application_deadline: str | None = Field(
        default=None, description="Last date to apply, YYYY-MM-DD"
    )
    apply_url: str | None = Field(
        default=None, description="href of the 'Apply' link or button, if any"
    )
    summary: str | None = Field(
        default=None, description="2-3 sentence plain summary of the role"
    )
