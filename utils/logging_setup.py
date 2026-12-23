"""One function that configures logging for every script.

Logs go to two places:
  * the terminal, so you see progress while it runs
  * logs/app.log, so you can read what happened later (e.g. after a scheduled run)

The file "rotates": at 1 MB it is renamed app.log.1 and a fresh file starts,
keeping at most 3 old files, so logs can never fill your disk.
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from config.settings import PROJECT_ROOT

LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
DEFAULT_LOG_FILE: Path = PROJECT_ROOT / "logs" / "app.log"


def setup_logging(level: str = "INFO", log_file: Path = DEFAULT_LOG_FILE) -> None:
    """Send log messages to the terminal and to a rotating log file."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(
        log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    logging.basicConfig(
        level=level,
        format=LOG_FORMAT,
        handlers=[logging.StreamHandler(), file_handler],
        force=True,  # replace any earlier configuration
    )
    # These libraries log every HTTP request at INFO; keep them quieter.
    for noisy in ("httpx", "httpcore", "urllib3", "requests"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
