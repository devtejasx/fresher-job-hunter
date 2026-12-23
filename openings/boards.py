"""Load the list of job boards from ``config/boards.toml``."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from config.settings import PROJECT_ROOT, ConfigError
from openings.collectors import COLLECTORS, Board

DEFAULT_BOARDS_FILE: Path = PROJECT_ROOT / "config" / "boards.toml"
_TOKEN = re.compile(r"[\w.%-]+")


def load_boards(path: Path = DEFAULT_BOARDS_FILE) -> list[Board]:
    """Read and check the boards file.

    Raises:
        ConfigError: missing file, bad TOML, unknown board type or bad name.
    """
    try:
        with path.open("rb") as file:
            sections = tomllib.load(file)
    except FileNotFoundError:
        raise ConfigError(f"Boards file not found: {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path.name} is not valid TOML: {exc}") from None

    boards = []
    for ats, companies in sections.items():
        if ats not in COLLECTORS:
            raise ConfigError(f"{path.name}: unknown board type [{ats}]; use one of {sorted(COLLECTORS)}")
        for token, name in companies.items():
            if not isinstance(name, str) or not name.strip():
                raise ConfigError(f"{path.name}: {token} needs a company name in quotes")
            if not _TOKEN.fullmatch(token):
                raise ConfigError(f"{path.name}: {token!r} is not a valid board name")
            boards.append(Board(ats=ats, token=token, name=name.strip()))
    return boards
