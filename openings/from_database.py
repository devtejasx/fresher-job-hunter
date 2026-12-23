"""Bring jobs found by the Firecrawl pipeline onto the website.

Companies with a public job board are read directly (openings/collectors.py).
For the others, the Firecrawl pipeline (``python main.py run``) reads their own
careers page and stores the jobs in SQLite. This module hands those jobs to the
website, so both kinds of company appear in one list.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from database.repository import JobRepository
from openings.collectors import RawJob

# A job not seen on its careers page for this long is treated as closed.
STILL_OPEN_DAYS = 3


def jobs_from_database(repo: JobRepository, now: datetime) -> list[RawJob]:
    """Stored jobs that were still listed in the last few days."""
    oldest = now - timedelta(days=STILL_OPEN_DAYS)
    jobs = []
    for stored in repo.list_jobs():
        if stored.last_seen_at < oldest:
            continue
        job = stored.job
        text = "\n".join(filter(None, [
            job.experience_text and f"Experience: {job.experience_text}",
            job.academic_cutoff and f"Minimum marks: {job.academic_cutoff}",
            job.description or job.summary,
            job.skills and "Skills: " + ", ".join(job.skills),
        ]))
        jobs.append(RawJob(
            source="firecrawl",
            company=job.company,
            title=job.title,
            url=job.source_url,
            locations=tuple(filter(None, [job.location])),
            employment=job.employment_type,
            posted=job.posted_date,
            deadline=job.application_deadline,
            description=text,
        ))
    return jobs
