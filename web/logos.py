"""Which companies have a logo in web/static/logos/ (see scripts/fetch_logos.py).

Everybody else gets a coloured tile with the first letter of the name.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from openings.companies import slug_of
from world.store import host_of

LOGO_DIR = Path(__file__).resolve().parent / "static" / "logos"


@lru_cache(maxsize=1)
def _files() -> frozenset[str]:
    return frozenset(path.relative_to(LOGO_DIR).as_posix() for path in LOGO_DIR.rglob("*.webp"))


@lru_cache(maxsize=4096)
def logo(name: str) -> str | None:
    """The address of a hiring company's logo."""
    file = f"{slug_of(name)}.webp"
    return f"/static/logos/{file}" if file in _files() else None


@lru_cache(maxsize=4096)
def world_logo(site: str, slug: str = "") -> str | None:
    """The address of a logo for the Company list. Those files are named after the website."""
    for file in ([f"{slug}.webp"] if slug else []) + [f"world/{host_of(site)}.webp"]:
        if file in _files():
            return f"/static/logos/{file}"
    return None
