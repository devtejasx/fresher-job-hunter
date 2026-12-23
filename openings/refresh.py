"""Bring the website's list of openings up to date.

What happens on each run:

1. Read every board's list of jobs (free, about one request per company).
2. Keep only software jobs in India.
3. Read the full text of the ones that are new or were edited. Yesterday's
   facts are kept for the rest, so a daily run needs few requests. If the rules
   changed (say, a new skill), facts are worked out again from the saved texts.
4. Jobs that left a board leave the website.

If a board cannot be read today, its openings from last time stay on the site
for a few days. A hiccup at one company never empties its list.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta

from openings.collectors import COLLECTORS, Board, RawJob
from openings.facts import build_opening, facts_version, is_wanted
from openings.http_client import FetchError, PoliteClient
from openings.models import BoardStatus, Opening, Snapshot, opening_id
from openings.text_cache import TextCache

logger = logging.getLogger(__name__)

# Boards read at the same time, per type. PoliteClient still spaces out the
# requests to each site; these numbers only keep the threads busy.
WORKERS = {"greenhouse": 4, "lever": 1, "ashby": 3}
# How long a company's openings stay on the site while its board cannot be read.
KEEP_UNREAD_DAYS = 5


@dataclass
class RefreshReport:
    boards_read: int = 0
    boards_failed: dict[str, str] = field(default_factory=dict)   # name -> why
    new: list[Opening] = field(default_factory=list)
    kept: int = 0
    gone: int = 0
    texts_read: int = 0
    texts_failed: int = 0


@dataclass
class _BoardResult:
    board: Board
    openings: list[Opening] = field(default_factory=list)
    problem: str | None = None
    texts_read: int = 0
    texts_failed: int = 0


def _fingerprint(job: RawJob) -> str:
    """Changes when the company edits the job, so we know to read it again."""
    if job.changed:
        return job.changed
    seen = "|".join([job.title, *job.locations, job.workplace or "", job.employment or ""])
    return hashlib.sha256(seen.encode()).hexdigest()[:10]


def _read_board(
    client: PoliteClient, board: Board, known: dict[str, Opening], reuse_facts: bool,
    texts: TextCache, today: date,
) -> _BoardResult:
    collector = COLLECTORS[board.ats]
    result = _BoardResult(board)
    try:
        jobs = collector.list_jobs(client, board)
    except FetchError as exc:
        result.problem = str(exc)
        return result
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        # The board answered, but not in the shape we expect.
        result.problem = f"unexpected data: {type(exc).__name__}: {exc}"
        return result

    for job in jobs:
        if not is_wanted(job):
            continue
        id_ = opening_id(job.url)
        old = known.get(id_)
        job = replace(job, changed=_fingerprint(job))
        if job.description is None:
            if old and reuse_facts and old.changed == job.changed:
                result.openings.append(old)
                continue
            try:
                saved = texts.get(id_, job.changed)
                if saved is None:
                    saved = collector.add_description(client, job)
                    texts.put(id_, saved)
                    result.texts_read += 1
                # The name comes from boards.toml, which may have been edited since.
                job = replace(saved, company=board.name)
            except FetchError as exc:
                logger.warning("%s: could not read %r: %s", board.name, job.title, exc)
                result.texts_failed += 1
                if old:
                    result.openings.append(old)
                continue  # a new job is tried again on the next run
        opening = build_opening(job, board.key, today=today,
                                first_seen=old.first_seen if old else None)
        if opening:
            result.openings.append(opening)
    return result


def refresh(
    boards: list[Board],
    previous: Snapshot | None,
    client: PoliteClient,
    texts: TextCache,
    *,
    now: datetime,
    extra_jobs: Iterable[RawJob] = (),
) -> tuple[Snapshot, RefreshReport]:
    """Read all boards and return the new snapshot plus what changed.

    Args:
        previous: yesterday's list (for first-seen dates and unchanged jobs).
        texts: saved job texts; new ones are added, closed jobs are removed.
        extra_jobs: jobs found another way (the Firecrawl pipeline).
    """
    today = now.date()
    known = {o.id: o for o in previous.openings} if previous else {}
    version = facts_version()
    reuse_facts = previous is not None and previous.facts_version == version
    report = RefreshReport()

    by_type: dict[str, list[Board]] = {}
    for board in boards:
        by_type.setdefault(board.ats, []).append(board)
    results: list[_BoardResult] = []
    pools = {ats: ThreadPoolExecutor(WORKERS.get(ats, 1), thread_name_prefix=ats) for ats in by_type}
    try:
        futures = [pools[ats].submit(_read_board, client, board, known, reuse_facts, texts, today)
                   for ats, group in by_type.items() for board in group]
        results = [future.result() for future in futures]
    finally:
        for pool in pools.values():
            pool.shutdown(wait=True, cancel_futures=True)

    statuses: dict[str, BoardStatus] = {}
    openings: dict[str, Opening] = {}
    for result in results:
        board, found = result.board, result.openings
        old_status = previous.boards.get(board.key) if previous else None
        checked: date | None = today
        report.texts_read += result.texts_read
        report.texts_failed += result.texts_failed
        if result.problem:
            report.boards_failed[board.name] = result.problem
            checked = old_status.checked if old_status else None
            recent = checked is not None and today - checked <= timedelta(days=KEEP_UNREAD_DAYS)
            found = [o for o in known.values()
                     if o.board == board.key and recent and not (o.deadline and o.deadline < today)]
            logger.warning("%s: %s; keeping %d earlier openings", board.name, result.problem, len(found))
        else:
            report.boards_read += 1
        statuses[board.key] = BoardStatus(name=board.name, checked=checked, openings=len(found),
                                          problem=result.problem)
        for opening in found:
            openings.setdefault(opening.id, opening)

    for job in extra_jobs:
        old = known.get(opening_id(job.url))
        opening = build_opening(job, f"{job.source}:{job.company}", today=today,
                                first_seen=old.first_seen if old else None)
        if opening:
            openings.setdefault(opening.id, opening)

    texts.keep_only(openings.keys())
    unique = _without_repeats(openings.values())
    report.new = [o for o in unique if o.id not in known]
    report.kept = len(unique) - len(report.new)
    report.gone = len(known.keys() - {o.id for o in unique})
    snapshot = Snapshot(facts_version=version, refreshed_at=now, boards=statuses,
                        openings=unique)
    return snapshot, report


def _without_repeats(openings: Iterable[Opening]) -> list[Opening]:
    """Some companies post the same job several times (once per team, or on two
    boards). Same company, title, places and type = one opening on the site."""
    unique: dict[tuple[object, ...], Opening] = {}
    for opening in openings:
        key = (opening.company.casefold(), opening.title.casefold(), opening.kind,
               opening.remote, *sorted(opening.cities))
        kept = unique.get(key)
        # Keep the one we have known longest, so "first seen" stays right.
        if kept is None or (opening.first_seen, opening.id) < (kept.first_seen, kept.id):
            unique[key] = opening
    return list(unique.values())
