"""When the automatic runs happen (Phase 6), read from ``.env``.

    RUN_EVERY_HOURS=24     how often to look for new jobs
    DIGEST_TIME=20:00      daily digest time, India time (IST), 24-hour clock
    RUN_ON_START=true      also look for jobs right after the scheduler starts

Credits: each search costs about 5 credits per company (the listing pages)
plus 5 per NEW job opened. With 6 companies that is ~35 credits per run, so
running every 24 hours uses roughly 1,000 credits a month. Run more often only
if you have more credits.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from config.settings import PROJECT_ROOT, ConfigError


@dataclass(frozen=True)
class ScheduleSettings:
    run_every_hours: int = 24
    digest_hour: int = 20
    digest_minute: int = 0
    run_on_start: bool = True


def get_schedule_settings(env_file: Path | None = None) -> ScheduleSettings:
    """Read and validate the schedule.

    Raises:
        ConfigError: if a value is not valid.
    """
    load_dotenv(env_file or PROJECT_ROOT / ".env")

    raw_hours = os.getenv("RUN_EVERY_HOURS", "").strip() or "24"
    if not raw_hours.isdigit() or not 1 <= int(raw_hours) <= 168:
        raise ConfigError(f"RUN_EVERY_HOURS must be a whole number from 1 to 168, got {raw_hours!r}")

    raw_time = os.getenv("DIGEST_TIME", "").strip() or "20:00"
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", raw_time)
    if not match or int(match[1]) > 23 or int(match[2]) > 59:
        raise ConfigError(f"DIGEST_TIME must look like 20:00 (24-hour, IST), got {raw_time!r}")

    raw_start = os.getenv("RUN_ON_START", "").strip().casefold() or "true"
    if raw_start not in {"true", "false", "1", "0", "yes", "no"}:
        raise ConfigError(f"RUN_ON_START must be true or false, got {raw_start!r}")

    return ScheduleSettings(
        run_every_hours=int(raw_hours),
        digest_hour=int(match[1]),
        digest_minute=int(match[2]),
        run_on_start=raw_start in {"true", "1", "yes"},
    )
