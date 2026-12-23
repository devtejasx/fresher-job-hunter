"""Turn the free text of a job's location into Indian cities we can compare.

Boards write places in every possible way: "Bangalore", "Bengaluru-VTP, India",
"IND - Gurgaon", "Remote - India". ``read_places`` turns all of them into the
same few city names, so a visitor who picks Bengaluru finds every one.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from filters.text import find_phrases, normalize

# City name we show -> spellings and areas that mean the same place.
# Neighbouring cities people commute between are one entry (Delhi NCR, Mumbai).
CITIES: dict[str, list[str]] = {
    "Bengaluru": ["bengaluru", "bangalore", "bengalore", "banglore", "whitefield", "koramangala"],
    "Hyderabad": ["hyderabad", "secunderabad", "gachibowli", "hitec city"],
    "Pune": ["pune", "hinjewadi", "hinjawadi"],
    "Mumbai": ["mumbai", "navi mumbai", "thane", "bombay"],
    "Chennai": ["chennai", "madras"],
    "Delhi NCR": ["delhi", "new delhi", "gurugram", "gurgaon", "noida", "greater noida",
                  "faridabad", "ghaziabad", "delhi ncr"],
    "Kolkata": ["kolkata", "calcutta"],
    "Ahmedabad": ["ahmedabad", "gandhinagar", "gift city"],
    "Kochi": ["kochi", "cochin", "ernakulam"],
    "Thiruvananthapuram": ["thiruvananthapuram", "trivandrum"],
    "Coimbatore": ["coimbatore"],
    "Jaipur": ["jaipur"],
    "Indore": ["indore"],
    "Chandigarh": ["chandigarh", "mohali", "panchkula"],
    "Nagpur": ["nagpur"],
    "Bhubaneswar": ["bhubaneswar", "bhubaneshwar"],
    "Mysuru": ["mysuru", "mysore"],
    "Vadodara": ["vadodara", "baroda"],
    "Visakhapatnam": ["visakhapatnam", "vizag"],
    "Lucknow": ["lucknow"],
    "Goa": ["goa"],
}

# Words that mean "in India" without naming a city.
_INDIA = ["india", "ind", "bharat", "karnataka", "telangana", "maharashtra", "tamil nadu",
          "haryana", "uttar pradesh", "kerala", "gujarat", "west bengal", "andhra pradesh",
          "rajasthan", "madhya pradesh", "odisha"]
_REMOTE = ["remote", "work from home", "wfh", "anywhere", "home based"]
# "Hyderabad, Pakistan" is not our Hyderabad.
_ELSEWHERE = ["pakistan", "sindh"]


@dataclass(frozen=True)
class Places:
    """Where a job can be done, limited to India."""

    in_india: bool
    cities: tuple[str, ...] = ()
    remote: bool = False            # can be done from anywhere in India


def read_places(locations: Iterable[str], workplace: str | None = None) -> Places:
    """Read all of a job's locations together.

    A job counts as Indian only if the text names India, an Indian state or an
    Indian city. Plain "Remote" does not count: it usually means "remote inside
    the company's own country".
    """
    cities: list[str] = []
    in_india = False
    remote = workplace == "remote"
    for text in locations:
        if find_phrases(text, _ELSEWHERE):
            continue
        found = [city for city, names in CITIES.items() if find_phrases(text, names)]
        cities += [city for city in found if city not in cities]
        here = bool(found) or bool(find_phrases(text, _INDIA))
        in_india = in_india or here
        if here and find_phrases(text, _REMOTE):
            remote = True
    if not in_india:
        return Places(in_india=False)
    return Places(True, tuple(cities), remote)


def describe_places(cities: Iterable[str], remote: bool) -> str:
    """Short text for the page: "Bengaluru, Pune or remote"."""
    parts = list(cities)
    if remote:
        parts.append("Remote")
    return ", ".join(parts) if parts else "India (city not stated)"


def city_from_text(text: str) -> str | None:
    """The city a visitor means by ``text``, e.g. "bangalore" -> "Bengaluru"."""
    clean = normalize(text)
    return next((city for city, names in CITIES.items()
                 if clean == city.casefold() or clean in names), None)
