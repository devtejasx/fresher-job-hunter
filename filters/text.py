"""Whole-word, case-insensitive phrase matching used by every filter rule.

Why not just ``"lead" in title.lower()``?  Because then "lead" matches
"leading", "sr" matches "src", and "hr" matches "three". We match whole words:
the phrase may not have a letter or digit directly before or after it.

We use ``(?<!\\w)`` / ``(?!\\w)`` instead of ``\\b`` so phrases that end in a
symbol, like "c++" or "node.js", still work.
"""

from __future__ import annotations

import re
from functools import lru_cache

# Separators that should count as spaces: "SDE-2" -> "sde 2", "Backend/Platform".
_SEPARATORS = re.compile(r"[-_/|,;:()\[\]–—]+")
_SPACES = re.compile(r"\s+")


def normalize(text: str | None) -> str:
    """Lowercase, turn separators into spaces, collapse repeated spaces."""
    if not text:
        return ""
    return _SPACES.sub(" ", _SEPARATORS.sub(" ", text.casefold())).strip()


@lru_cache(maxsize=1024)
def _phrase_pattern(phrase: str) -> re.Pattern[str]:
    words = [re.escape(word) for word in normalize(phrase).split()]
    return re.compile(r"(?<!\w)" + r"\s+".join(words) + r"(?!\w)")


def find_phrases(text: str | None, phrases: list[str]) -> list[str]:
    """Return the phrases (in list order) that appear in ``text`` as whole words."""
    clean = normalize(text)
    if not clean:
        return []
    return [p for p in phrases if _phrase_pattern(p).search(clean)]
