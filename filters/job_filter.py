"""Decide whether a job is a fresher SDE job, and explain why.

Design: every rule is a small function that returns a ``Finding`` - which check
ran, whether it passed, and a human-readable sentence. The final verdict is
built from the findings, so EVERY decision can be printed and understood:

    REJECTED  - Senior Software Engineer @ Druva
      x seniority: title contains 'senior'
      x experience: needs 6+ years ('6 -9 years')

Two entry points:
  * ``screen_listing``: cheap check on title + location from the listing page,
    run BEFORE spending credits on the detail page.
  * ``evaluate_job``: full check on a complete ``JobPosting``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from config.filters import FilterConfig
from extraction.models import JobPosting
from filters.experience import parse_experience, parse_experience_from_description
from filters.text import find_phrases


class Verdict(str, Enum):
    ELIGIBLE = "eligible"   # confirmed open to freshers
    UNKNOWN = "unknown"     # passes every rule, but experience is not stated
    REJECTED = "rejected"   # fails at least one rule


@dataclass(frozen=True)
class Finding:
    """The result of one rule."""

    check: str    # "role", "seniority", "location", "education", "experience"
    ok: bool
    detail: str


@dataclass(frozen=True)
class FilterDecision:
    verdict: Verdict
    findings: tuple[Finding, ...]
    matched_skills: tuple[str, ...] = ()

    @property
    def rejections(self) -> list[Finding]:
        return [f for f in self.findings if not f.ok]

    def explain(self) -> list[str]:
        """One line per rule, marked with a tick or a cross."""
        return [f"{'+' if f.ok else 'x'} {f.check}: {f.detail}" for f in self.findings]


# --------------------------------------------------------------------- rules

def check_role(title: str, config: FilterConfig) -> Finding:
    excluded = find_phrases(title, config.roles.exclude)
    if excluded:
        return Finding("role", False, f"non-engineering role ('{excluded[0]}')")
    included = find_phrases(title, config.roles.include)
    if not included:
        return Finding("role", False, "title is not a target software role")
    return Finding("role", True, f"target role ('{included[0]}')")


def check_seniority(title: str, config: FilterConfig) -> Finding:
    senior = find_phrases(title, config.roles.seniority)
    if senior:
        return Finding("seniority", False, f"title contains '{senior[0]}'")
    return Finding("seniority", True, "no senior keywords in title")


def check_location(location: str | None, config: FilterConfig) -> Finding:
    rules = config.location
    if not location:
        return Finding("location", True, "location not stated")
    accepted = find_phrases(location, rules.accept)
    if accepted:
        return Finding("location", True, f"in India ('{accepted[0]}')")
    if find_phrases(location, rules.remote):
        if rules.accept_remote_without_country:
            return Finding("location", True, "remote (country not stated)")
        return Finding("location", False, "remote, but India not mentioned")
    return Finding("location", False, f"'{location}' is outside India")


def check_education(job: JobPosting, config: FilterConfig) -> Finding:
    if job.academic_cutoff and config.education.reject_cgpa_cutoff:
        return Finding("education", False, f"academic cutoff: '{job.academic_cutoff}'")
    return Finding("education", True, "no CGPA/percentage cutoff stated")


def check_experience(job: JobPosting, config: FilterConfig) -> tuple[Finding, bool]:
    """Return the finding and whether fresher eligibility is CONFIRMED.

    Sources, most trusted first:
      1. the AI's min/max years and the experience sentence it copied
      2. our own regex on that sentence
      3. our regex on the full description (only if 1 and 2 found nothing)
    If sources disagree, the HIGHER minimum wins - it is safer to skip a
    borderline job than to alert you about a 3-years-required job.
    """
    limit = config.experience.max_min_years
    text_match = parse_experience(job.experience_text)
    minimums = [m for m in (job.min_experience_years,
                            text_match.min_years if text_match else None) if m is not None]
    evidence = text_match.snippet if text_match else job.experience_text

    if not minimums:
        desc_match = parse_experience_from_description(job.description)
        if desc_match:
            minimums = [desc_match.min_years]
            evidence = desc_match.snippet

    if minimums:
        needed = max(minimums)
        quoted = f" ('{evidence}')" if evidence else ""
        if needed > limit:
            return Finding("experience", False, f"needs {needed:g}+ years{quoted}"), False
        return Finding("experience", True, f"open to freshers: min {needed:g} years{quoted}"), True

    # Not the full description: "you will mentor interns" must not count.
    fresher_words = find_phrases(
        " ".join(filter(None, [job.title, job.experience_text, job.employment_type,
                               job.summary])),
        config.experience.fresher_phrases,
    )
    if fresher_words:
        return Finding("experience", True, f"mentions '{fresher_words[0]}'"), True
    return Finding("experience", True, "experience not stated (unknown)"), False


def match_skills(job: JobPosting, config: FilterConfig) -> tuple[str, ...]:
    """Your target skills that appear in the job's skills or description."""
    text = " ".join([" ".join(job.skills), job.summary or "", job.description])
    return tuple(find_phrases(text, config.skills.target))


# ------------------------------------------------------------ entry points

def screen_listing(title: str, location: str | None, config: FilterConfig) -> FilterDecision:
    """Quick check using only what a listing page shows (title, location)."""
    findings = (
        check_role(title, config),
        check_seniority(title, config),
        check_location(location, config),
    )
    verdict = Verdict.REJECTED if any(not f.ok for f in findings) else Verdict.UNKNOWN
    return FilterDecision(verdict, findings)


def evaluate_job(job: JobPosting, config: FilterConfig) -> FilterDecision:
    """Full check of a complete job posting."""
    experience, confirmed = check_experience(job, config)
    findings = (
        check_role(job.title, config),
        check_seniority(job.title, config),
        check_location(job.location, config),
        check_education(job, config),
        experience,
    )
    if any(not f.ok for f in findings):
        verdict = Verdict.REJECTED
    elif confirmed:
        verdict = Verdict.ELIGIBLE
    else:
        verdict = Verdict.UNKNOWN
    return FilterDecision(verdict, findings, match_skills(job, config))
