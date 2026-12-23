"""Listing-row screens: decide, for free, which job pages are worth opening.

A screen takes one row from a listing page and returns ``None`` to open its
detail page (about 5 credits), or a short reason to skip it (0 credits).

Two screens are combined for a normal run::

    SkipKnownJobs  ->  filter_screen(config)
    "already stored?"   "right title and location?"
"""

from __future__ import annotations

import logging

from config.filters import FilterConfig
from database.repository import job_key
from extraction.job_extractor import ListingEntry
from filters.job_filter import Verdict, screen_listing
from pipeline.collect import Screen

logger = logging.getLogger(__name__)

ALREADY_STORED = "already in database"


def filter_screen(config: FilterConfig) -> Screen:
    """Screen rows with the Phase 3 title + location rules."""

    def screen(entry: ListingEntry) -> str | None:
        decision = screen_listing(entry.title, entry.location, config)
        if decision.verdict is Verdict.REJECTED:
            first = decision.rejections[0]
            logger.debug("Screened out %r: %s", entry.title, first.detail)
            return first.check  # category, used for statistics
        return None

    return screen


class SkipKnownJobs:
    """Skip jobs that are already in the database, then apply ``next_screen``.

    This is what makes repeat runs cheap: a job is opened (and paid for) once,
    ever. The keys of skipped jobs are kept in ``seen_keys`` so the caller can
    record that those jobs are still listed (``JobRepository.touch``).
    """

    def __init__(self, known_keys: set[str], next_screen: Screen) -> None:
        self._known = known_keys
        self._next = next_screen
        self.seen_keys: list[str] = []

    def __call__(self, entry: ListingEntry) -> str | None:
        key = job_key(entry.url)
        if key in self._known:
            self.seen_keys.append(key)
            return ALREADY_STORED
        return self._next(entry)
