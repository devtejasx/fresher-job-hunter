"""Keep the job texts we already downloaded, so rules can change for free.

``data/job_texts.json.gz`` holds the last text of every opening. When you edit
``config/skills.toml`` or improve a rule, the next refresh works out the facts
again from this file instead of asking ~1,500 pages again. It is only a cache:
delete it and the next refresh simply downloads the texts again.
"""

from __future__ import annotations

import gzip
import logging
import os
from collections.abc import Collection
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from config.settings import PROJECT_ROOT
from openings.collectors import RawJob

logger = logging.getLogger(__name__)

DEFAULT_CACHE_FILE: Path = PROJECT_ROOT / "data" / "job_texts.json.gz"
_JOBS = TypeAdapter(dict[str, RawJob])


class TextCache:
    """Raw jobs by opening id. ``get`` answers only if the job has not changed."""

    def __init__(self, jobs: dict[str, RawJob] | None = None) -> None:
        self._jobs = dict(jobs or {})

    def get(self, job_id: str, changed: str) -> RawJob | None:
        job = self._jobs.get(job_id)
        return job if job is not None and job.changed == changed else None

    def put(self, job_id: str, job: RawJob) -> None:
        self._jobs[job_id] = job

    def keep_only(self, job_ids: Collection[str]) -> None:
        """Forget jobs that are no longer listed."""
        self._jobs = {i: job for i, job in self._jobs.items() if i in job_ids}

    def __len__(self) -> int:
        return len(self._jobs)


def load_cache(path: Path = DEFAULT_CACHE_FILE) -> TextCache:
    try:
        return TextCache(_JOBS.validate_json(gzip.decompress(path.read_bytes())))
    except FileNotFoundError:
        return TextCache()
    except (OSError, EOFError, ValidationError) as exc:
        logger.warning("%s cannot be read, starting an empty one (%s)", path.name, type(exc).__name__)
        return TextCache()


def save_cache(cache: TextCache, path: Path = DEFAULT_CACHE_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(gzip.compress(_JOBS.dump_json(cache._jobs), compresslevel=6))
    os.replace(temporary, path)
