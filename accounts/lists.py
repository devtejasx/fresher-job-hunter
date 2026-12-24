"""The openings a person saved or applied to, and the companies they follow."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from accounts.database import Connection, moment
from accounts.profile import read_profile
from openings.models import Opening
from openings.places import describe_places
from utils.clock import IST

STAGES = {                       # in the order things happen
    "saved": "Saved",
    "applied": "Applied",
    "interview": "Interview",
    "offer": "Offer",
    "closed": "Not selected",
}
MAX_TRACKED = 500                # per person
MAX_FOLLOWED = 300
MAX_NOTE = 500


@dataclass(frozen=True)
class TrackedJob:
    """A saved opening. The title and company stay here after it is taken down."""

    job_id: str
    stage: str
    title: str
    company: str
    place: str
    url: str
    note: str
    added: date
    changed: date


def day_of(text: str) -> date:
    """The day in India of a saved moment."""
    return datetime.fromisoformat(text).astimezone(IST).date()


def track(db: Connection, user_id: str, job: Opening, stage: str = "saved") -> bool:
    """Put an opening on the list, or move it to another stage. False = the list is full."""
    count = db.one("SELECT COUNT(*) AS jobs FROM tracked_jobs WHERE user_id = ? AND job_id <> ?", user_id, job.id)
    if count and count["jobs"] >= MAX_TRACKED:
        return False
    db.run("""INSERT INTO tracked_jobs (user_id, job_id, stage, title, company, place, url, note, added_at, changed_at)
              VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, ?)
              ON CONFLICT (user_id, job_id) DO UPDATE SET stage = excluded.stage, changed_at = excluded.changed_at""",
           user_id, job.id, stage, job.title, job.company, describe_places(job.cities, job.remote), job.url,
           moment(), moment())
    return True


def move(db: Connection, user_id: str, job_id: str, stage: str, note: str) -> bool:
    """Change the stage and note of an opening that is already on the list."""
    return db.run("""UPDATE tracked_jobs SET note = ?, stage = ?,
                       changed_at = CASE WHEN stage = ? THEN changed_at ELSE ? END
                     WHERE user_id = ? AND job_id = ?""",
                  note[:MAX_NOTE], stage, stage, moment(), user_id, job_id) > 0


def untrack(db: Connection, user_id: str, job_id: str) -> None:
    db.run("DELETE FROM tracked_jobs WHERE user_id = ? AND job_id = ?", user_id, job_id)


def tracked(db: Connection, user_id: str) -> list[TrackedJob]:
    """Everything on the list, latest change first."""
    rows = db.all("SELECT * FROM tracked_jobs WHERE user_id = ? ORDER BY changed_at DESC, title", user_id)
    return [TrackedJob(row["job_id"], row["stage"], row["title"], row["company"], row["place"], row["url"],
                       row["note"], day_of(row["added_at"]), day_of(row["changed_at"])) for row in rows]


def stages(db: Connection, user_id: str) -> dict[str, str]:
    """Opening id -> stage, to mark openings on other pages."""
    return {row["job_id"]: row["stage"]
            for row in db.all("SELECT job_id, stage FROM tracked_jobs WHERE user_id = ?", user_id)}


def follow(db: Connection, user_id: str, company: str) -> bool:
    count = db.one("SELECT COUNT(*) AS companies FROM followed_companies WHERE user_id = ?", user_id)
    if count and count["companies"] >= MAX_FOLLOWED:
        return False
    db.run("INSERT INTO followed_companies (user_id, company, added_at) VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
           user_id, company, moment())
    return True


def unfollow(db: Connection, user_id: str, company: str) -> None:
    db.run("DELETE FROM followed_companies WHERE user_id = ? AND company = ?", user_id, company)


def followed(db: Connection, user_id: str) -> set[str]:
    return {row["company"] for row in db.all("SELECT company FROM followed_companies WHERE user_id = ?", user_id)}


def everything_about(db: Connection, user_id: str) -> dict[str, Any]:
    """All we keep about a person, for "Download my data"."""
    user = db.one("SELECT name, email, created_at, visited_on FROM users WHERE id = ?", user_id)
    profile = db.one("SELECT details, updated_at FROM profiles WHERE user_id = ?", user_id)
    return {
        "account": user,
        "profile": read_profile(profile["details"]).model_dump(mode="json") if profile else None,
        "saved_and_applied": db.all(
            """SELECT title, company, place, url, stage, note, added_at, changed_at
               FROM tracked_jobs WHERE user_id = ? ORDER BY added_at""", user_id),
        "followed_companies": sorted(followed(db, user_id)),
        "logged_in_on": db.all(
            "SELECT device, created_at, seen_at FROM sessions WHERE user_id = ? ORDER BY created_at", user_id),
    }
