"""Turn stored jobs into email text: a subject, a plain-text body and an HTML body.

Every email has BOTH bodies. Email apps show the HTML version; the plain-text
version is a fallback, and it also lowers the chance of landing in spam.

Safety: job titles, company names and summaries come from websites. Before any
of that text goes into HTML it is passed through ``html.escape``, so a title
like ``<script>...`` is shown as text and never runs as code. Subjects are
squashed onto one line, because a line break inside an email header could be
used to inject extra headers.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime

from database.repository import StoredJob
from filters.job_filter import Verdict
from utils.clock import IST

SUBJECT_PREFIX = "[Fresher Jobs]"
MAX_SUBJECT_CHARS = 150
MAX_SUMMARY_CHARS = 400
FOOTER = ("Sent by fresher-job-hunter, your personal job-alert tool. It never applies "
          "for you: always check the details on the company's own page before applying.")


@dataclass(frozen=True)
class RenderedEmail:
    subject: str
    text: str
    html: str


# ---------------------------------------------------------------- helpers

def one_line(text: str | None, limit: int | None = None) -> str:
    """Collapse all whitespace (including line breaks) into single spaces."""
    value = re.sub(r"\s+", " ", text or "").strip()
    if limit is not None and len(value) > limit:
        value = value[: limit - 1].rstrip() + "…"
    return value


def esc(text: str | None) -> str:
    """Escape web-sourced text for HTML."""
    return html.escape(text or "", quote=True)


def ist(moment: datetime) -> str:
    return moment.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")


def _years(stored: StoredJob) -> str:
    job = stored.job
    if job.experience_text:
        return one_line(job.experience_text, 120)
    low, high = job.min_experience_years, job.max_experience_years
    if low is None:
        return "not stated"
    return f"{low:g}-{high:g} years" if high is not None else f"{low:g}+ years"


def _facts(stored: StoredJob) -> list[tuple[str, str]]:
    """Label/value pairs shown for each job (empty values are left out)."""
    job = stored.job
    facts = [
        ("Location", one_line(job.location) or "not stated"),
        ("Experience", _years(stored)),
        ("Type", one_line(job.employment_type)),
        ("Your skills", ", ".join(stored.matched_skills)),
        ("Posted", job.posted_date.isoformat() if job.posted_date else ""),
        ("Apply by", job.application_deadline.isoformat() if job.application_deadline else ""),
        ("First seen", ist(stored.first_seen_at)),
    ]
    return [(label, value) for label, value in facts if value]


def _job_title(stored: StoredJob) -> str:
    return f"{one_line(stored.job.title)} @ {one_line(stored.job.company)}"


# ------------------------------------------------------------ job blocks

def job_text(stored: StoredJob, number: int) -> str:
    lines = [f"{number}. {_job_title(stored)}  [{stored.verdict.value}]"]
    lines += [f"   {label}: {value}" for label, value in _facts(stored)]
    if stored.job.summary:
        lines.append(f"   About: {one_line(stored.job.summary, MAX_SUMMARY_CHARS)}")
    lines.append(f"   Apply: {stored.job.apply_url}")
    lines += [f"     {reason}" for reason in stored.reasons]
    return "\n".join(lines)


def job_html(stored: StoredJob) -> str:
    job = stored.job
    badge_colour = "#1a7f37" if stored.verdict is Verdict.ELIGIBLE else "#9a6700"
    facts = "".join(
        f"<div><b>{esc(label)}:</b> {esc(value)}</div>" for label, value in _facts(stored)
    )
    summary = (f"<p style='margin:8px 0'>{esc(one_line(job.summary, MAX_SUMMARY_CHARS))}</p>"
               if job.summary else "")
    reasons = "".join(f"<li>{esc(reason)}</li>" for reason in stored.reasons)
    return f"""
<div style="border:1px solid #d0d7de;border-radius:8px;padding:14px;margin:0 0 14px">
  <div style="font-size:17px;font-weight:bold">{esc(one_line(job.title))}</div>
  <div style="color:#57606a;margin:2px 0 8px">{esc(one_line(job.company))}
    <span style="background:{badge_colour};color:#fff;border-radius:10px;padding:1px 8px;
    font-size:12px;margin-left:6px">{esc(stored.verdict.value)}</span></div>
  {facts}
  {summary}
  <a href="{esc(job.apply_url)}" style="display:inline-block;margin:8px 0;padding:7px 14px;
     background:#0969da;color:#fff;text-decoration:none;border-radius:6px">Open the job page</a>
  <div style="color:#57606a;font-size:13px">Why this job matched:</div>
  <ul style="font-size:13px;color:#57606a;margin:4px 0">{reasons}</ul>
</div>"""


def _page(heading: str, body: str) -> str:
    return f"""<!DOCTYPE html>
<html><body style="font-family:Segoe UI,Arial,sans-serif;max-width:640px;margin:auto;
color:#1f2328;font-size:14px;line-height:1.45">
<h2 style="margin:12px 0">{esc(heading)}</h2>
{body}
<p style="color:#57606a;font-size:12px;border-top:1px solid #d0d7de;padding-top:8px">
{esc(FOOTER)}</p>
</body></html>"""


def _subject(text: str) -> str:
    return one_line(f"{SUBJECT_PREFIX} {text}", MAX_SUBJECT_CHARS)


def _count(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


# --------------------------------------------------------------- emails

def render_alert(jobs: list[StoredJob]) -> RenderedEmail:
    """The instant email: 'N new fresher jobs found'."""
    if not jobs:
        raise ValueError("render_alert needs at least one job")
    first = _job_title(jobs[0])
    more = f" and {len(jobs) - 1} more" if len(jobs) > 1 else ""
    subject = _subject(f"{_count(len(jobs), 'new job')}: {first}{more}")
    heading = f"{_count(len(jobs), 'new fresher job')} found"
    text = "\n\n".join([heading, *(job_text(j, n) for n, j in enumerate(jobs, 1)), FOOTER])
    return RenderedEmail(subject, text, _page(heading, "".join(job_html(j) for j in jobs)))


def render_digest(
    new_jobs: list[StoredJob],
    period_start: datetime,
    period_end: datetime,
    counts: dict[str, int],
    run_stats: dict[str, int],
) -> RenderedEmail:
    """The daily summary: jobs found since the last digest, plus system health."""
    day = period_end.astimezone(IST).strftime("%d %b %Y")
    eligible = [j for j in new_jobs if j.verdict is Verdict.ELIGIBLE]
    unknown = [j for j in new_jobs if j.verdict is Verdict.UNKNOWN]
    found = _count(len(new_jobs), "new job") if new_jobs else "no new jobs"
    subject = _subject(f"Daily digest {day}: {found}")
    heading = f"Daily digest - {day}"
    period = f"Period: {ist(period_start)} to {ist(period_end)}"
    health = (f"Runs: {run_stats['runs']} ({run_stats['failed']} failed) | "
              f"Firecrawl credits used: {run_stats['credits']} | "
              f"Database: {counts['total']} jobs, {counts['eligible']} eligible, "
              f"{counts['unknown']} unknown")
    if run_stats["runs"] == 0:
        health += " | WARNING: no scraping runs in this period - is the scheduler running?"

    sections = [
        ("Open to freshers", eligible),
        ("Right role, experience not stated (check the page)", unknown),
    ]
    text_parts = [heading, period]
    html_parts = [f"<p style='color:#57606a'>{esc(period)}</p>"]
    if not new_jobs:
        text_parts.append("No new matching jobs in this period.")
        html_parts.append("<p>No new matching jobs in this period.</p>")
    for title, group in sections:
        if group:
            text_parts.append(f"== {title}: {len(group)} ==")
            text_parts += [job_text(j, n) for n, j in enumerate(group, 1)]
            html_parts.append(f"<h3>{esc(title)}: {len(group)}</h3>")
            html_parts += [job_html(j) for j in group]
    text_parts += [health, FOOTER]
    html_parts.append(f"<p style='font-size:13px;color:#57606a'>{esc(health)}</p>")
    return RenderedEmail(subject, "\n\n".join(text_parts), _page(heading, "".join(html_parts)))


def render_test(now: datetime) -> RenderedEmail:
    """A tiny email that proves the Gmail settings work."""
    text = (f"Your fresher-job-hunter email settings work.\nSent at {ist(now)}.\n\n"
            "You will get job alerts at this address.")
    return RenderedEmail(_subject("Test email - settings work"), f"{text}\n\n{FOOTER}",
                         _page("Email settings work", f"<p>{esc(text)}</p>".replace("\n", "<br>")))
