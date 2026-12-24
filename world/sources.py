"""Asks Wikidata and Wikipedia which companies there are.

Wikidata (https://www.wikidata.org) is a free database that anyone may use for
anything (licence CC0). It answers questions written in SPARQL, a relative of
SQL: "give me every item that is a kind of business and has a website".

Both services are free for everyone, so we are careful with them: one question
at a time, pauses in between, and every answer is kept in data/world/ for a
month. Building the list again after a change in config/ asks nothing at all.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import requests

from config.settings import PROJECT_ROOT

logger = logging.getLogger(__name__)

KEEP_DIR = PROJECT_ROOT / "data" / "world"
KEEP_DAYS = 30
WIKIDATA = "https://query-next.wikidata.org/sparql"
WIKIPEDIA = "https://en.wikipedia.org/w/api.php"
USER_AGENT = "company-list-builder/1.0 (python-requests)"
WIKIDATA_PAUSE, WIKIPEDIA_PAUSE = 1.0, 10.0          # seconds
TIMEOUT = 110

_PREFIXES = """
PREFIX wd: <http://www.wikidata.org/entity/>
PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX schema: <http://schema.org/>
PREFIX wikibase: <http://wikiba.se/ontology#>
"""

# Kinds of places that Wikidata also calls a business, but nobody looks for in a
# list of companies: schools, libraries, single hotels and restaurants, museums,
# cinemas, theatres, pubs, galleries, parks, hospitals, clubs, foundations ...
_PLACES = ("Q2385804 Q7075 Q27686 Q11707 Q33506 Q41253 Q24354 Q212198 Q1007870 Q194195 Q22698 Q16917 Q5 "
           "Q847017 Q1076486 Q955824 Q327333 Q157031 Q79913 Q7278 Q1530022 Q3917681 Q178790")
# ... except when it is a whole chain (restaurants, hotels, shops) or an insurer.
_CHAINS = "Q18534542 Q18509232 Q1631129 Q507619"
# Social networks, websites and the like count when they have staff.
_ONLINE = "Q3220391 Q202833 Q35127 Q4117139"


def _items(ids: str) -> str:
    return " ".join(f"wd:{one}" for one in ids.split())


# "Which companies": in Wikidata's words, anything that is a kind of business or
# company, has an industry, or is on a stock exchange - with a website of its own,
# at least one Wikipedia article in any language, and not closed.
_COMPANIES = f"""{{ SELECT DISTINCT ?c WHERE {{
  {{ ?c wdt:P31/wdt:P279* wd:Q4830453 }} UNION {{ ?c wdt:P31/wdt:P279* wd:Q783794 }}
  UNION {{ ?c wdt:P452 ?industry }} UNION {{ ?c wdt:P414 ?exchange }}
  ?c wdt:P856 ?website ; wikibase:sitelinks ?articles . FILTER(?articles > 0)
  MINUS {{ ?c wdt:P576 ?closed }}
  MINUS {{ VALUES ?place {{ {_items(_PLACES)} }} ?c wdt:P31/wdt:P279* ?place }}
}} }}"""
_CHAINS_AND_SITES = f"""{{ SELECT DISTINCT ?c WHERE {{
  {{ VALUES ?chain {{ {_items(_CHAINS)} }} ?c wdt:P31/wdt:P279* ?chain }}
  UNION {{ VALUES ?online {{ {_items(_ONLINE)} }} ?c wdt:P31/wdt:P279* ?online ; wdt:P1128 ?staff }}
  ?c wdt:P856 ?website ; wikibase:sitelinks ?articles . FILTER(?articles > 0)
  MINUS {{ ?c wdt:P576 ?closed }}
}} }}"""

# Names and descriptions in these languages help when there is no English one.
LANGUAGES = ("de", "fr", "es", "it", "nl", "sv", "nb", "da", "pt", "pl", "cs")
MORE_LANGUAGES = (*LANGUAGES, "en-gb", "fi", "hu", "ro", "tr", "id", "et", "ca", "hr", "sk", "sl", "lv", "lt")


def _in(variable: str, languages: tuple[str, ...]) -> str:
    return "FILTER(" + " || ".join(f'LANG({variable}) = "{one}"' for one in languages) + ")"


# What we want to know about them. Every question gives rows of ?c and ?v
# (and ?g, the language, when that matters).
_FACTS: dict[str, str] = {
    "articles": "?c wikibase:sitelinks ?v",
    "kind": "?c wdt:P31 ?v",
    "industry": "?c wdt:P452 ?v",
    "makes": "?c wdt:P1056 ?v",
    "site": "?c wdt:P856 ?v",
    "country": "?c wdt:P17/wdt:P297 ?v",
    "home_country": "?c wdt:P159/wdt:P17/wdt:P297 ?v",
    "city": '?c wdt:P159 ?p . ?p rdfs:label ?v FILTER(LANG(?v) = "en")',
    "staff": "?c wdt:P1128 ?v",
    "founded": "?c wdt:P571 ?d BIND(YEAR(?d) AS ?v)",
    "listed": "?c wdt:P414 ?v",
    "title": "?a schema:about ?c ; schema:isPartOf <https://en.wikipedia.org/> ; schema:name ?v",
    "name": "?c rdfs:label ?v " + _in("?v", ("en", "mul")),
    "about": '?c schema:description ?v FILTER(LANG(?v) = "en")',
    "name_elsewhere": "?c rdfs:label ?v " + _in("?v", MORE_LANGUAGES),
    "about_elsewhere": "?c schema:description ?v " + _in("?v", LANGUAGES),
}
_WITH_LANGUAGE = ("name", "name_elsewhere", "about_elsewhere")

# Lists that people keep on Wikipedia: (category, how many levels deep, field).
WIKIPEDIA_LISTS: tuple[tuple[str, int, str], ...] = (
    ("Information technology consulting firms", 3, "it-services"),
    ("Information technology companies of India", 0, "it-services"),
    ("Outsourcing companies", 0, "outsourcing"),
    ("Business process outsourcing companies", 2, "outsourcing"),
    ("Financial technology companies", 1, "payments"),
    ("Payment service providers", 0, "payments"),
    ("Software companies of India", 1, "software"),
    ("Online companies of India", 1, "internet"),
    ("Web design companies", 0, "web-agencies"),
    ("Digital marketing companies", 0, "marketing"),
)
_SKIP_SUBLISTS = ("people", "defunct", "former", "stub", "founders", "products", "logos", "images")


class SourceError(Exception):
    """A source did not answer. The list on the website stays as it is."""


class Kept:
    """Answers on this computer, so that nothing is asked twice in a month."""

    def __init__(self, folder: Path = KEEP_DIR, *, ask_again: bool = False) -> None:
        self._folder = folder
        self._oldest = time.time() - (0 if ask_again else KEEP_DAYS * 24 * 3600)

    def get(self, question: str, ask: Callable[[], str]) -> str:
        file = self._folder / f"{hashlib.sha256(question.encode()).hexdigest()[:20]}.txt"
        if file.exists() and file.stat().st_mtime > self._oldest:
            return file.read_text(encoding="utf-8")
        answer = ask()
        self._folder.mkdir(parents=True, exist_ok=True)
        file.write_text(answer, encoding="utf-8", newline="")
        return answer


def ask_wikidata(query: str, kept: Kept, session: requests.Session) -> list[dict[str, str]]:
    def ask() -> str:
        time.sleep(WIKIDATA_PAUSE)
        try:
            answer = session.post(WIKIDATA, data={"query": _PREFIXES + query}, timeout=TIMEOUT,
                                  headers={"Accept": "text/csv"})
        except requests.RequestException as exc:
            raise SourceError(f"Wikidata did not answer: {type(exc).__name__}") from exc
        if answer.status_code != 200:
            raise SourceError(f"Wikidata answered {answer.status_code}: {answer.text[:200]}")
        return answer.content.decode("utf-8")

    return list(csv.DictReader(io.StringIO(kept.get(query, ask))))


def ask_wikipedia(kept: Kept, session: requests.Session, **question: Any) -> dict[str, Any]:
    question = {"format": "json", "formatversion": 2, "maxlag": 5, **question}

    def ask() -> str:
        for _ in range(5):
            time.sleep(WIKIPEDIA_PAUSE)
            try:
                answer = session.get(WIKIPEDIA, params=question, timeout=30)
            except requests.RequestException as exc:
                raise SourceError(f"Wikipedia did not answer: {type(exc).__name__}") from exc
            if answer.status_code != 429:
                break
            wait = int(answer.headers.get("retry-after", 30))
            logger.info("Wikipedia asks us to wait %d seconds.", wait)
            time.sleep(wait + 5)
        if answer.status_code != 200:
            raise SourceError(f"Wikipedia answered {answer.status_code}")
        return answer.text

    return json.loads(kept.get(json.dumps(question, sort_keys=True), ask))


def _members(category: str, deeper: int, seen: set[str], ask: Callable[..., dict[str, Any]]) -> Iterator[str]:
    """The Wikidata numbers of all pages in a category and the ones below it."""
    if category in seen:
        return
    seen.add(category)
    more: dict[str, Any] = {}
    while True:
        answer = ask(action="query", generator="categorymembers", gcmtitle=category, gcmtype="page|subcat",
                     gcmlimit=500, prop="pageprops", ppprop="wikibase_item", **more)
        for page in answer.get("query", {}).get("pages", []):
            if page["ns"] == 14:                                      # a category in this category
                if deeper and not any(word in page["title"].lower() for word in _SKIP_SUBLISTS):
                    yield from _members(page["title"], deeper - 1, seen, ask)
            elif number := page.get("pageprops", {}).get("wikibase_item"):
                yield number
        if "continue" not in answer:
            return
        more = answer["continue"]


def _number(address: str) -> str:
    """"http://www.wikidata.org/entity/Q95" -> "Q95"."""
    return address.rsplit("/", 1)[-1]


def collect(*, ask_again: bool = False) -> dict[str, dict[str, Any]]:
    """Everything we found out: {"Q95": {"name": {"en": "Google"}, "kind": ["public company"], ...}}.

    Raises:
        SourceError: Wikidata or Wikipedia did not answer.
    """
    kept, session = Kept(ask_again=ask_again), requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    found: dict[str, dict[str, Any]] = {}
    for fact, pattern in _FACTS.items():
        for which in (_COMPANIES, _CHAINS_AND_SITES):
            language = "(LANG(?v) AS ?g)" if fact in _WITH_LANGUAGE else ""
            for row in ask_wikidata(f"SELECT DISTINCT ?c ?v {language} WHERE {{ {which} {pattern} }}", kept, session):
                company = found.setdefault(_number(row["c"]), {})
                if fact in _WITH_LANGUAGE:
                    company.setdefault(fact, {})[row["g"]] = row["v"]
                elif row["v"] not in (values := company.setdefault(fact, [])):
                    values.append(row["v"])
        logger.info("Wikidata: %s of %d companies", fact.replace("_", " "), len(found))

    # Kinds, industries and products came as numbers. Ask for their names.
    numbers = sorted({_number(value) for company in found.values()
                      for fact in ("kind", "industry", "makes") for value in company.get(fact, [])})
    names: dict[str, str] = {}
    for start in range(0, len(numbers), 2500):
        some = _items(" ".join(one for one in numbers[start:start + 2500] if one.startswith("Q")))
        query = f"SELECT ?c ?v (LANG(?v) AS ?g) WHERE {{ VALUES ?c {{ {some} }} ?c rdfs:label ?v {_in('?v', ('en', 'mul'))} }}"
        for row in ask_wikidata(query, kept, session):
            if row["g"] == "en" or _number(row["c"]) not in names:
                names[_number(row["c"])] = row["v"]
    for company in found.values():
        for fact in ("kind", "industry", "makes"):
            company[fact] = [names[one] for value in company.get(fact, []) if (one := _number(value)) in names]

    for category, deeper, field in WIKIPEDIA_LISTS:
        members = set(_members(f"Category:{category}", deeper, set(),
                               lambda **question: ask_wikipedia(kept, session, **question)))
        for number in members & found.keys():
            found[number].setdefault("lists", []).append(field)
        logger.info("Wikipedia: %s, %d companies", category, len(members))
    return found


def country_names(*, ask_again: bool = False) -> dict[str, str]:
    """{"IN": "India", ...}"""
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    names: dict[str, str] = {}
    for row in ask_wikidata('SELECT ?c ?v (LANG(?v) AS ?g) WHERE { ?land wdt:P297 ?c ; rdfs:label ?v MINUS { ?land wdt:P576 ?closed } '
                            + _in("?v", ("en", "mul")) + " }", Kept(ask_again=ask_again), session):
        if row["g"] == "en" or row["c"] not in names:
            names[row["c"]] = row["v"]
    return names
