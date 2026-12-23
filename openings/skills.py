"""Find known skills in text, using the dictionary in ``config/skills.toml``.

The same dictionary reads job descriptions and whatever a visitor types or
pastes, so "reactjs", "React.js" and "React" always mean the same skill.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from config.settings import PROJECT_ROOT, ConfigError

DEFAULT_SKILLS_FILE: Path = PROJECT_ROOT / "config" / "skills.toml"

_GAPS = re.compile(r"[\s-]+")
_INPUT_SEPARATORS = re.compile(r"[,;/|\n\t•·]+")
_WORDS = re.compile(r"[A-Za-z0-9+#.]+")
# Skill names that are also everyday words; inside a sentence they need their
# usual spelling ("Golang", "Spring Boot") to count.
_EVERYDAY = frozenset(("go", "express", "spring", "rest", "rag", "swift", "=js", "networking", "statistics"))
SENTENCE = 600            # characters; a longer text is a document, not a sentence
MAX_ENTRIES = 400         # between commas; a long resume has about 150


@dataclass(frozen=True)
class _Skill:
    name: str
    any_case: tuple[str, ...]          # found in lowercase text
    exact: tuple[str, ...]             # found only with these capitals
    patterns: tuple[re.Pattern[str], ...]


def _joins(char: str) -> bool:
    """Would this neighbour make the word part of a longer one?"""
    return char.isalnum() or char in "_+#"


def _position(text: str, word: str) -> int:
    """Where ``word`` stands on its own in ``text``, or -1.

    "java" is not found in "javascript", and "c" is not found in "c++".
    """
    at = text.find(word)
    while at != -1:
        end = at + len(word)
        if not (at and _joins(text[at - 1])) and not (end < len(text) and _joins(text[end])):
            return at
        at = text.find(word, at + 1)
    return -1


class SkillBook:
    """All known skills and the spellings that recognise them."""

    def __init__(self, groups: dict[str, dict[str, list[str]]]) -> None:
        self.groups: dict[str, tuple[str, ...]] = {
            group: tuple(skills) for group, skills in groups.items()
        }
        self.names: tuple[str, ...] = tuple(n for names in self.groups.values() for n in names)
        if len(set(self.names)) != len(self.names):
            raise ConfigError("skills.toml lists the same skill twice")
        self._skills = [_read_skill(name, spellings)
                        for skills in groups.values() for name, spellings in skills.items()]
        # Everything a visitor may type for a skill, in lowercase.
        self._typed: dict[str, str] = {}
        for skill in self._skills:
            for spelling in (skill.name, *skill.any_case, *skill.exact):
                self._typed.setdefault(_GAPS.sub(" ", spelling.casefold()), skill.name)

    def find(self, text: str | None) -> list[str]:
        """Skills mentioned in ``text``, in the order they first appear."""
        if not text:
            return []
        clean = _GAPS.sub(" ", text)
        lower = clean.lower()
        hits: list[tuple[int, str]] = []
        for skill in self._skills:
            found = [_position(lower, word) for word in skill.any_case]
            found += [_position(clean, word) for word in skill.exact]
            for pattern in skill.patterns:
                match = pattern.search(text)
                found.append(match.start() if match else -1)
            found = [at for at in found if at != -1]
            if found:
                hits.append((min(found), skill.name))
        return [name for _, name in sorted(hits)]

    def from_visitor(self, text: str | None) -> tuple[list[str], list[str]]:
        """Read what a visitor typed: "python, c, reactjs" or a pasted resume.

        Short entries between commas are matched directly, so a lone "c" or
        "go" works here although it is ignored inside a job description.
        Returns (known skills, entries we do not know).
        """
        found = self.find(text)
        unknown: list[str] = []
        for entry in _INPUT_SEPARATORS.split(text or "", MAX_ENTRIES)[:MAX_ENTRIES]:
            entry = _GAPS.sub(" ", entry).strip(" .()")
            if not entry or len(entry) > 30 or len(entry.split()) > 3:
                continue  # part of a sentence, not a skill entry
            name = self._typed.get(entry.casefold())
            if name:
                found.append(name)
            elif not self.find(entry):
                unknown.append(entry)
        if text and len(text) <= SENTENCE:
            found += self._named_in(text)
        return list(dict.fromkeys(found)), list(dict.fromkeys(unknown))

    def _named_in(self, sentence: str) -> list[str]:
        """Skills written loosely in a short sentence: "i know react and c"."""
        words = [word.strip(".").casefold() for word in _WORDS.findall(sentence)]
        found = []
        for size in (3, 2, 1):
            for start in range(len(words) - size + 1):
                phrase = " ".join(words[start: start + size])
                if phrase in self._typed and phrase not in _EVERYDAY:
                    found.append(self._typed[phrase])
        return found

    def canonical(self, names: Iterable[str]) -> list[str]:
        """Keep only known skill names, once each, with the right capitals."""
        found = (self._typed.get(_GAPS.sub(" ", name.strip().casefold())) for name in names)
        return list(dict.fromkeys(name for name in found if name))


def _read_skill(name: str, spellings: list[str]) -> _Skill:
    any_case, exact, patterns = [], [], []
    for spelling in spellings:
        if spelling.startswith("re:"):
            try:
                patterns.append(re.compile(spelling[3:], re.M))
            except re.error as exc:
                raise ConfigError(f"skills.toml: bad pattern for {name!r}: {exc}") from None
        elif spelling.startswith("="):
            exact.append(_GAPS.sub(" ", spelling[1:]))
        else:
            any_case.append(_GAPS.sub(" ", spelling.lower()))
    return _Skill(name, tuple(any_case), tuple(exact), tuple(patterns))


@lru_cache(maxsize=4)
def load_skills(path: Path = DEFAULT_SKILLS_FILE) -> SkillBook:
    """Read and check the skills file (once; later calls reuse the result).

    Raises:
        ConfigError: if the file is missing, not valid TOML, or badly shaped.
    """
    try:
        with path.open("rb") as file:
            groups = tomllib.load(file)
    except FileNotFoundError:
        raise ConfigError(f"Skills file not found: {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path.name} is not valid TOML: {exc}") from None
    for group, skills in groups.items():
        if not isinstance(skills, dict) or not all(
            isinstance(spellings, list) and spellings for spellings in skills.values()
        ):
            raise ConfigError(f"{path.name}: [{group}] must hold lines like \"Python\" = [\"python\"]")
    return SkillBook(groups)
