"""Puts the list of companies together and writes the file the website reads.

    python main.py world

1. Take what Wikidata and Wikipedia know (sources.py).
2. Drop what is no company, and give every company a field (fields.py).
3. Correct and complete it by hand (config/company_list.toml).
4. Join it with the companies whose job boards we read, so the list can say
   "7 openings here".
5. Write web/data/world.sqlite, the best-known companies first.
"""

from __future__ import annotations

import logging
import math
import os
import re
import sqlite3
import time
import tomllib
import unicodedata
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from datetime import date
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from config.settings import PROJECT_ROOT, ConfigError
from openings.companies import load_facts, load_sites, slug_of
from world.fields import FIELDS, OTHER, field_of, is_company, says_something
from world.sources import LANGUAGES, MORE_LANGUAGES
from world.store import WORLD_FILE, host_of, plain

logger = logging.getLogger(__name__)

CONFIG_FILE = PROJECT_ROOT / "config" / "company_list.toml"

ADDED_FAME, HIRING_FAME = 28.0, 15.0            # as well known as a company with 9 Wikipedia articles
LONGEST_ABOUT = 140

# Names of countries the way people say them.
COUNTRY_NAMES = {
    "CN": "China", "NL": "Netherlands", "IE": "Ireland", "BS": "Bahamas", "GM": "Gambia", "CD": "DR Congo", "CG": "Congo",
    "FM": "Micronesia", "MO": "Macao", "PS": "Palestine", "CZ": "Czechia", "MF": "Saint Martin", "TL": "East Timor",
}
CITY_NAMES = {"Bangalore": "Bengaluru", "Gurgaon": "Gurugram", "Calcutta": "Kolkata", "Bombay": "Mumbai", "Madras": "Chennai",
              "Trivandrum": "Thiruvananthapuram", "Baroda": "Vadodara", "Cochin": "Kochi", "Mysore": "Mysuru"}
# The fields used for the hiring companies, in this list's words.
OUR_FIELDS = {
    "AI": "ai", "Cloud, IT and developer tools": "software", "Cybersecurity": "security", "Data and analytics": "software",
    "Fintech and banking": "payments", "Trading and investing": "investing", "Business software": "software",
    "Healthcare and life sciences": "software", "Shopping, travel and delivery": "internet",
    "Chips, hardware and telecom": "chips", "Marketing and advertising": "marketing", "Games and entertainment": "games",
    "Consulting and IT services": "it-services", "Industry, energy and vehicles": "software", "Learning, hiring and work": "software",
}


class FileInUse(Exception):
    """The list could not be replaced, because a program is reading it."""


@dataclass(frozen=True)
class Entry:
    """One company on the list."""

    name: str
    field: str
    about: str = ""
    country: str = ""            # two letters: "IN"
    city: str = ""
    site: str = ""
    staff: int | None = None
    founded: int | None = None
    fame: float = 0.0            # decides the order: the best known first
    slug: str = ""               # its page here, when we read its job board


@dataclass(frozen=True)
class ByHand:
    """config/company_list.toml"""

    drop: frozenset[str]
    keep: frozenset[str]
    move: dict[str, str]         # name -> field
    add: tuple[Entry, ...] = ()
    no_link: frozenset[str] = frozenset()        # websites that belong to somebody else now


def load_by_hand(path: Path = CONFIG_FILE) -> ByHand:
    """Raises:
        ConfigError: the file is missing, damaged or names a field that does not exist.
    """
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"Not found: {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path.name} is not valid TOML: {exc}") from None
    move: dict[str, str] = {}
    for key, names in data.get("move", {}).items():
        for name in names:
            if name in move:
                raise ConfigError(f'{path.name}: "{name}" is moved twice')
            move[name] = key
    added = []
    for key, companies in data.get("add", {}).items():
        for name, line in companies.items():
            parts = [part.strip() for part in line.split("|")]
            if len(parts) != 3:
                raise ConfigError(f'{path.name}: "{name}" needs: website | city | what it does')
            site, place, about = parts
            country, _, city = place.rpartition(":")
            added.append(Entry(name, key, about, country or "IN", city.strip(), f"https://{site}/", fame=ADDED_FAME))
    for key in {*move.values(), *(entry.field for entry in added)} - FIELDS.keys():
        raise ConfigError(f'{path.name}: there is no field "{key}"')
    return ByHand(frozenset(data.get("drop", {}).get("names", ())), frozenset(data.get("keep", {}).get("names", ())),
                  move, tuple(added), frozenset(data.get("no_link", {}).get("sites", ())))


# ------------------------------------------------------------- tidying up

_LATIN = re.compile(r"[A-Za-zÀ-ɏ]")
_ADDRESS = re.compile(r"https?://(?:[a-z0-9_-]+\.)+[a-z]{2,24}(?::\d+)?(?:/\S*)?", re.IGNORECASE)
_LEGAL = re.compile(r"\b(inc|llc|ltd|limited|corp|corporation|company|co|plc|ag|se|sa|gmbh|nv|bv|ab|asa|as|spa|pvt|private|group|holdings?|the)\b")
# "Company", "Japanese business", "company in Prague, Czech Republic" say nothing.
# "Japanese software company" looks the same, but names a field, so it stays.
_EMPTY_LINE = re.compile(
    r"(an? |the )?([\w'’-]+[ -]){0,4}?(compan(y|ies)|business|enterprise|corporation|organi[sz]ation|firm|brand|trademark|company listed on .*)"
    r"( (in|from|based in|of|headquartered in|registered in|founded in|located in) .{0,60})?\.?", re.IGNORECASE)


# Some head offices are given as a building instead of a city.
_BUILDING = re.compile(r"\d|\b(Place|Cent(er|re)|Tower|Building|Street|Avenue|Road|Campus|Park|Plaza|Square|House|Headquarters|Station|Airport|University)\b")


def same_name(name: str) -> str:
    """Two spellings of one company give the same result: "Stripe, LLC", "Stripe"."""
    words = re.sub(r"[^a-z0-9 ]+", " ", plain(name).replace(".", "").replace("&", " and "))
    return "".join(_LEGAL.sub(" ", words).split()) or words.replace(" ", "")


def best_name(facts: dict[str, Any]) -> str:
    """The title of its English Wikipedia article is the name people use."""
    title = re.sub(r"\s*\([^)]*\)$", "", next(iter(facts.get("title", [])), ""))
    english = facts.get("name", {})
    names = [title, english.get("en", ""), english.get("mul", "")]
    names += [facts.get("name_elsewhere", {}).get(language, "") for language in ("en-gb", *MORE_LANGUAGES)]
    name = next((name for name in names if _LATIN.search(name)), "")
    return " ".join(unicodedata.normalize("NFKC", name).split())[:90]


def tidy_about(text: str) -> str:
    """One line, with a capital, without the ones that say nothing."""
    text = " ".join(text.split()).strip(" .")
    if not text or (_EMPTY_LINE.fullmatch(text) and not says_something(text)):
        return ""
    if len(text) > LONGEST_ABOUT:
        text = text[:LONGEST_ABOUT].rsplit(" ", 1)[0].rstrip(",;:") + " …"
    return text[0].upper() + text[1:]


def best_site(sites: list[str]) -> str:
    """The shortest address is usually the front page for everyone."""
    good = [site for site in sites if _ADDRESS.fullmatch(site) and len(site) < 200]
    return min(good, key=lambda site: (len(urlsplit(site).path) > 1, site.startswith("http:"), len(site)), default="")


def _numbers(values: list[str]) -> list[int]:
    return [int(float(value)) for value in values if re.fullmatch(r"\d+(\.0+)?", value)]


def to_entry(facts: dict[str, Any], by_hand: ByHand) -> Entry | None:
    """One company from what the sources say. None = leave it out."""
    name, site = best_name(facts), best_site(facts.get("site", []))
    if not name or not site or name in by_hand.drop:
        return None
    kinds, about = facts.get("kind", []), next(iter(facts.get("about", [])), "")
    staff = max((number for number in _numbers(facts.get("staff", [])) if number < 5_000_000), default=0)
    cities = facts.get("city", [])
    if name not in by_hand.keep and not is_company(kinds, about, runs_itself=bool(staff or cities or facts.get("listed"))):
        return None
    elsewhere = facts.get("about_elsewhere", {})
    what = by_hand.move.get(name) or field_of(
        kinds=kinds, industries=facts.get("industry", []), about=about, makes=facts.get("makes", [])[:4], name=name,
        lists=facts.get("lists", ()), foreign="" if about else next((elsewhere[one] for one in LANGUAGES if one in elsewhere), ""))
    # The country of the head office fits the city we show next to it.
    countries = [*facts.get("home_country", []), *facts.get("country", [])]
    years = [year for year in _numbers(facts.get("founded", [])) if 700 < year <= date.today().year]
    articles = max(_numbers(facts.get("articles", [])), default=0)
    return Entry(
        name=name, field=what, about=tidy_about(about), site="" if host_of(site) in by_hand.no_link else site, country=countries[0] if countries else "",
        city=next((CITY_NAMES.get(city, city)[:60] for city in cities if not _BUILDING.search(city)), ""), staff=staff or None, founded=min(years, default=None),
        fame=articles * 3 + 12 * math.log10(1 + staff))


def merge(entries: list[Entry]) -> list[Entry]:
    """One company, one line. The better known of two entries stays."""
    kept: dict[tuple[str, str], Entry] = {}
    for entry in sorted(entries, key=lambda entry: -entry.fame):
        key = (same_name(entry.name), entry.country)
        first = kept.setdefault(key, entry)
        if first is not entry and first.field == OTHER != entry.field:
            kept[key] = replace(first, field=entry.field, about=first.about or entry.about)
    return list(kept.values())


def add_by_hand(entries: list[Entry], by_hand: ByHand) -> list[Entry]:
    """The hand-written companies win over the same company from Wikidata."""
    places = {(same_name(entry.name), entry.country): number for number, entry in enumerate(entries)}
    result = list(entries)
    for new in by_hand.add:
        number = places.get((same_name(new.name), new.country))
        if number is None:
            result.append(new)
        else:
            old = result[number]
            result[number] = replace(old, field=new.field, about=new.about, site=new.site, city=new.city or old.city,
                                     fame=max(old.fame, new.fame))
    return result


def add_hiring(entries: list[Entry], facts: dict[str, tuple[str, str]], sites: dict[str, str], move: dict[str, str]) -> list[Entry]:
    """Mark the companies whose job boards we read, and add the ones that are missing."""
    by_name: dict[str, int] = {}
    by_host: dict[str, list[int]] = {}
    for number, entry in enumerate(entries):
        known = by_name.setdefault(same_name(entry.name), number)
        if entries[known].fame < entry.fame:
            by_name[same_name(entry.name)] = number
        by_host.setdefault(host_of(entry.site), []).append(number)
    result = list(entries)
    for name, (our_field, about) in facts.items():
        site, short = sites.get(name, ""), same_name(name)
        same_site = by_host.get(site, []) if site else []
        number = by_name.get(short)
        if number is not None and site and number not in same_site and not _related(host_of(entries[number].site), site):
            number = None                                          # another company with this name
        if number is None:
            number = next((one for one in same_site if short[:4] in same_name(entries[one].name)), None)
        about = about.rstrip(".")
        if number is None:
            result.append(Entry(name, move.get(name) or OUR_FIELDS.get(our_field, "software"), about,
                                site=f"https://{site}/" if site else "", fame=HIRING_FAME, slug=slug_of(name)))
        else:
            old = result[number]
            what = move.get(name) or (OUR_FIELDS.get(our_field, "software") if old.field == OTHER else old.field)
            result[number] = replace(old, name=name, about=about, field=what, slug=slug_of(name),
                                     site=f"https://{site}/" if site else old.site, fame=old.fame + HIRING_FAME)
    return result


def _related(one: str, other: str) -> bool:
    """Two addresses of one company: "pos.toasttab.com" and "toasttab.com". Not
    "novo.co" and "novo.dk": that is a bank and a maker of medicines."""
    return one == other or one.endswith(f".{other}") or other.endswith(f".{one}")


# ------------------------------------------------------------ writing it down

_TABLES = """
CREATE TABLE companies (
    id INTEGER PRIMARY KEY,      -- 1 is the best known
    name TEXT NOT NULL,
    find TEXT NOT NULL,          -- the name in small letters, without accents
    about TEXT NOT NULL,
    field TEXT NOT NULL,         -- see fields.py
    country TEXT NOT NULL,       -- "IN", or empty when it is not known
    city TEXT NOT NULL,
    site TEXT NOT NULL,
    staff INTEGER,
    founded INTEGER,
    slug TEXT NOT NULL           -- its page here, when we read its job board
);
CREATE TABLE counts (field TEXT NOT NULL, country TEXT NOT NULL, companies INTEGER NOT NULL, PRIMARY KEY (field, country)) WITHOUT ROWID;
CREATE TABLE countries (code TEXT PRIMARY KEY, name TEXT NOT NULL, companies INTEGER NOT NULL) WITHOUT ROWID;
CREATE TABLE facts (name TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
"""
_INDEXES = """
CREATE INDEX by_field ON companies (field, country);
CREATE INDEX by_country ON companies (country);
CREATE INDEX by_name ON companies (find);
CREATE INDEX by_slug ON companies (slug) WHERE slug != '';
"""


def put_in_place(new: Path, path: Path, tries: int = 5) -> None:
    """Windows refuses this while a program, like the website, reads the old file.

    Raises:
        FileInUse: it stayed that way.
    """
    for turn in range(tries):
        try:
            new.replace(path)
            return
        except PermissionError:
            if turn < tries - 1:
                time.sleep(1)
    raise FileInUse(f"{path.name} is in use. Stop the website (Ctrl+C), then run the command again")


def write(entries: list[Entry], country_names: dict[str, str], path: Path = WORLD_FILE, *, collected: date | None = None) -> None:
    """Write everything into a new file, then put it in place of the old one."""
    entries = sorted(entries, key=lambda entry: (-entry.fame, plain(entry.name)))
    names = {**country_names, **COUNTRY_NAMES}
    new = path.with_suffix(".new")
    new.unlink(missing_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(new)
    try:
        db.executescript(_TABLES)
        db.executemany("INSERT INTO companies VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            (number, one.name, plain(one.name), one.about, one.field, one.country if one.country in names else "", one.city,
             one.site, one.staff, one.founded, one.slug) for number, one in enumerate(entries, 1)))
        db.executescript(_INDEXES)
        db.execute("INSERT INTO counts SELECT field, country, count(*) FROM companies GROUP BY field, country")
        db.executemany("INSERT INTO countries VALUES (?, ?, ?)", (
            (code, names[code], count) for code, count in
            db.execute("SELECT country, count(*) FROM companies WHERE country != '' GROUP BY country").fetchall()))
        db.execute("INSERT INTO facts VALUES ('collected', ?)", ((collected or date.today()).isoformat(),))
        db.commit()
        db.execute("VACUUM")
    finally:
        db.close()
    put_in_place(new, path)


def _all_entries(found: dict[str, dict[str, Any]], by_hand: ByHand) -> list[Entry]:
    """Deciding on 170,000 companies takes a minute, so all processors help."""
    work = partial(to_entry, by_hand=by_hand)
    if len(found) < 5000:
        return [entry for entry in map(work, found.values()) if entry]
    with ProcessPoolExecutor(min(os.cpu_count() or 1, 8)) as pool:
        return [entry for entry in pool.map(work, found.values(), chunksize=2000) if entry]


def build(found: dict[str, dict[str, Any]], by_hand: ByHand | None = None) -> list[Entry]:
    """The whole list, from the answers of the sources."""
    by_hand = by_hand or load_by_hand()
    entries = _all_entries(found, by_hand)
    logger.info("%d of %d are companies with a name we can read", len(entries), len(found))
    entries = add_by_hand(merge(entries), by_hand)
    names = {entry.name for entry in entries}
    entries = add_hiring(entries, load_facts(), load_sites(), by_hand.move)
    for name in sorted(set(by_hand.move) - names):
        logger.info('config/company_list.toml moves "%s", which is not on the list', name)
    count = Counter(entry.field for entry in entries)
    logger.info("%d companies, %d of them without a known field", len(entries), count[OTHER])
    return entries
