"""Looks companies up in web/data/world.sqlite. The website only reads that file.

It uses nothing from build.py and sources.py: those need packages that the
website does not have online.
"""

from __future__ import annotations

import sqlite3
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from functools import cached_property
from pathlib import Path
from urllib.parse import urlsplit

from config.settings import PROJECT_ROOT

WORLD_FILE = PROJECT_ROOT / "web" / "data" / "world.sqlite"
MAX_WORDS = 6


def plain(text: str) -> str:
    """"Société Générale" -> "societe generale", for searching and for A to Z."""
    text = unicodedata.normalize("NFKD", text.replace("ß", "ss").replace("ø", "o").replace("Ø", "O").replace("ł", "l").replace("Ł", "L"))
    return " ".join("".join(letter for letter in text if not unicodedata.combining(letter)).casefold().split())


def host_of(site: str) -> str:
    return (urlsplit(site).hostname or "").removeprefix("www.")


@dataclass(frozen=True)
class WorldCompany:
    id: int
    name: str
    about: str
    field: str
    country: str
    city: str
    site: str
    staff: int | None
    founded: int | None
    slug: str


_COLUMNS = "id, name, about, field, country, city, site, staff, founded, slug"


@dataclass(frozen=True)
class Wish:
    """What somebody looks for in the list."""

    text: str = ""
    fields: tuple[str, ...] = ()          # empty = every field
    country: str = ""                     # empty = the whole world
    hiring: bool = False                  # only companies with openings on this site
    by_name: bool = False                 # A to Z instead of the best known first


def _like(word: str) -> str:
    """The characters % and _ mean "anything" to LIKE, so mark them as plain letters."""
    return word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class WorldList:
    """The list of companies. Every question opens the file for a moment."""

    def __init__(self, path: Path = WORLD_FILE) -> None:
        self._path = path

    @property
    def exists(self) -> bool:
        return self._path.exists()

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(f"{self._path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
        try:
            yield db
        finally:
            db.close()

    @cached_property
    def counts(self) -> dict[tuple[str, str], int]:
        """{("banks", "IN"): 90, ...}"""
        with self._open() as db:
            return {(field, country): count for field, country, count in db.execute("SELECT * FROM counts")}

    @cached_property
    def countries(self) -> dict[str, tuple[str, int]]:
        """{"IN": ("India", 1900), ...}, most companies first."""
        with self._open() as db:
            rows = db.execute("SELECT code, name, companies FROM countries ORDER BY companies DESC, name").fetchall()
        return {code: (name, count) for code, name, count in rows}

    @cached_property
    def total(self) -> int:
        return sum(self.counts.values())

    @cached_property
    def collected(self) -> date:
        with self._open() as db:
            return date.fromisoformat(db.execute("SELECT value FROM facts WHERE name = 'collected'").fetchone()[0])

    def count(self, fields: Sequence[str] = (), country: str = "") -> int:
        """How many companies a field has, everywhere or in one country."""
        return sum(count for (field, land), count in self.counts.items()
                   if (not fields or field in fields) and (not country or land == country))

    def look(self, wish: Wish, start: int = 0, size: int = 40) -> tuple[list[WorldCompany], int]:
        """One page of the companies that match, and how many there are in all."""
        where, values = [], []
        if wish.fields:
            where.append(f"field IN ({', '.join('?' * len(wish.fields))})")
            values += wish.fields
        if wish.country:
            where.append("country = ?")
            values.append(wish.country)
        if wish.hiring:
            where.append("slug != ''")
        text = plain(wish.text)
        for word in text.split()[:MAX_WORDS]:
            where.append(r"(find LIKE ? ESCAPE '\' OR about LIKE ? ESCAPE '\' OR city LIKE ? ESCAPE '\')")
            values += [f"%{_like(word)}%"] * 3
        condition = " WHERE " + " AND ".join(where) if where else ""
        order, extra = ("find" if wish.by_name else "id"), []
        if text and not wish.by_name:             # the name itself first, then names that start with it
            order = r"CASE WHEN find = ? THEN 0 WHEN find LIKE ? ESCAPE '\' THEN 1 WHEN find LIKE ? ESCAPE '\' THEN 2 ELSE 3 END, id"
            extra = [text, f"{_like(text)}%", f"%{_like(text)}%"]
        with self._open() as db:
            total = (db.execute(f"SELECT count(*) FROM companies{condition}", values).fetchone()[0]
                     if text or wish.hiring else self.count(wish.fields, wish.country))
            rows = db.execute(f"SELECT {_COLUMNS} FROM companies{condition} ORDER BY {order} LIMIT ? OFFSET ?",
                              [*values, *extra, size, start]).fetchall()
        return [WorldCompany(*row) for row in rows], total

    def best_known(self, fields: Sequence[str], size: int = 6, country: str = "") -> list[WorldCompany]:
        return self.look(Wish(fields=tuple(fields), country=country), size=size)[0]
