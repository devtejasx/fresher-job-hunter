"""Read what a job asks for: experience, graduation batch and minimum marks.

This is the part that decides whether a fresher sees a job as "you can apply"
or "needs 5 years", so it is careful in three ways:

* It reads line by line, and separates what is REQUIRED from what is only
  "preferred" or "nice to have".
* It ignores years that are not about the candidate: "founded 12 years ago",
  "4-year degree", "2 years service agreement".
* It keeps the exact words it found, so the page can show the evidence.

If nothing is stated, it says so. It never guesses that a job is for freshers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# ------------------------------------------------------------- experience

STATED = "stated"        # the job says how many years
FRESHER = "fresher"      # the job says freshers / new graduates / interns can apply
TITLE = "title"          # not stated; the title implies a level ("Senior ...")
PREFERRED = "preferred"  # years appear only as "preferred"
UNKNOWN = "unknown"      # the job does not say


@dataclass(frozen=True)
class Experience:
    min_years: float | None
    max_years: float | None
    basis: str
    quote: str | None = None      # the exact words, when there are any


_NUM = r"(?<![\d.,/$₹-])(\d{1,2}(?:\.\d)?)"
_YEARS = r"(?:years?|yrs?|yoe)\b\.?(?:['’]s?)?"
_WORD_NUMBERS = {w: str(i) for i, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), start=1)}

# Every way to write a requirement. Group 1 = minimum, group 2 (if any) = maximum.
_MENTIONS = [
    # "2-4 years", "0 to 2 yrs", "3+ to 5 years", "1 year to 2 years"
    re.compile(rf"{_NUM}\s*\+?\s*(?:years?|yrs?)?\s*(?:-|–|—|~|to)\s*(\d{{1,2}}(?:\.\d)?)\s*\+?\s*{_YEARS}", re.I),
    # "5+ years", "5 or more years"
    re.compile(rf"{_NUM}\s*(?:\+|or\s+more|plus|more)\s*(?:relevant\s+|full\s+)?{_YEARS}", re.I),
    # "minimum 3 years", "at least 2 years", "more than 4 years"
    re.compile(rf"(?:minimum|min\.?|at\s*least|over|more\s+than|above)\s*(?:of\s*)?{_NUM}\s*\+?\s*{_YEARS}", re.I),
    # "3 years or more", "2 years plus"
    re.compile(rf"{_NUM}\s*{_YEARS}\s*(?:\+|or\s+more|and\s+above|or\s+above|plus|minimum)", re.I),
    # "2 years of hands-on Python experience", "3 years' experience", "1 year exp"
    re.compile(rf"{_NUM}\s*{_YEARS}\s+(?:of\s+)?(?:[\w/&,+#.’'()-]+\s+){{0,9}}?(?:experience|exp\b|expertise)", re.I),
    # "Experience: 3 years", "experience of 3 to 5 years"
    re.compile(rf"(?:experience|\bexp\b|\byoe\b)[^.\n\d]{{0,30}}?{_NUM}\s*(?:\+|(?:-|–|—|to)\s*(\d{{1,2}}(?:\.\d)?))?\s*{_YEARS}", re.I),
    # "Experience: 2-4", "YOE: 3+"
    re.compile(r"(?:experience|\bexp\b|\byoe\b)\s*(?:required|level|range)?\s*[:\-–]\s*(\d{1,2})\s*(?:(?:-|–|—|to)\s*(\d{1,2})|\+)(?!\d)", re.I),
]
# Directly after a number of years, these words mean it is not work experience.
_NOT_AFTER = re.compile(
    r"^\s*(?:of\s+)?(?:full[ -]?time\s+|regular\s+|continuous\s+)?(?:education|schooling|degrees?|diploma|courses?|"
    r"programs?|programmes?|college|university|stud(?:y|ies)|bonds?|contracts?|commitments?|agreements?|service agreement|"
    r"ago|old|in a row|of age|warranty|vesting|roadmap|plan|bachelor'?s?|b\.?\s?tech|b\.?\s?e|engineering degree)(?![a-z])", re.I)
_NOT_BEFORE = re.compile(
    r"(?:\b(?:last|past|next|first|every|each|previous|coming|within|in just|vesting over|grown?|growing for|"
    r"founded|established|since)\s*(?:the\s*)?(?:\w+\s*)?)$", re.I)
# Sentences about the company itself.
_ABOUT_COMPANY = re.compile(
    r"\b(?:founded|founders?|established|heritage|legacy|anniversary|years? in business|decades?|trusted by|our (?:team|company|"
    r"clients|customers|leadership|story)|we have been|we've been|has been (?:a|the|in)|track record of (?:growth|serving)|"
    r"employees|offices in|countries)\b", re.I)
_CANDIDATE = re.compile(r"\b(?:you|your|must|require[ds]?|requirements?|qualifications?|minimum|at least|candidates?|hands[- ]on|"
                        r"proven|professional|relevant|experience (?:in|with|as|of|building|working|developing))\b", re.I)

_PREFERRED_LINE = re.compile(
    r"\b(?:preferred|preferably|nice[- ]to[- ]have|good[- ]to[- ]have|bonus|is a plus|a plus\b|an advantage|added advantage|"
    r"desirable|desired|ideally|optional)\b", re.I)
_PREFERRED_HEADING = re.compile(
    # Not "desired": in these postings "Desired qualifications" is the real list.
    r"^(?:the\s+)?(?:preferred|nice[- ]to[- ]haves?|good[- ]to[- ]haves?|bonus|desirable|additional|brownie|plus points|"
    r"extra credit|it'?s a plus|what (?:would |will )?(?:sets? you apart|makes? you stand out))\b.{0,60}$", re.I)
_OTHER_HEADING = re.compile(
    r"^(?:(?:basic|minimum|required|mandatory|essential|primary|main|key|core|job|technical|must[- ]haves?|your|the|what|who|about|why|how|role|duties|responsibilit\w+|"
    r"requirements?|qualifications?|skills|experience|education|benefits|perks|location|compensation|we)\b).{0,60}$", re.I)

# "Freshers can apply", "recent graduates", "entry level" ...
_FRESHER_WORDS = re.compile(
    r"\bfreshers?\b(?!\s*(?:\w+\s+){0,2}(?:training|onboarding))|\bfresh (?:grad\w*|engineering grad\w*|talent)|"
    r"\b(?:recent|new|fresh)(?:ly)? (?:college |engineering |university )?(?:graduates?|grads?)\b|\bnew[- ]grads?\b|\bentry[- ]level\b|"
    r"\bno (?:prior |previous )?(?:work |professional )?experience (?:is )?(?:required|needed|necessary)\b|"
    r"\bcampus (?:hir\w+|recruit\w+|program\w*|graduates?)\b|\bfinal[- ]year students?\b|\bearly[- ]careers?\b", re.I)
_FRESHER_NOT_ABOUT_YOU = re.compile(
    r"\b(?:mentor\w*|coach\w*|train(?:ing)?|guid\w+|manag\w+|lead(?:ing)?|supervis\w+|onboard\w*|hire|hiring of|interview\w*|"
    r"veteran\w*|discriminat\w*|equal opportunity|not (?:for|suitable|open)|no freshers?|freshers? (?:do not|don't|need not|cannot|can't|please)|"
    r"not (?:an? )?entry)\b", re.I)
_FRESHER_TITLE = re.compile(
    r"\b(?:intern(?:ship)?s?|co-?op|apprentice\w*|trainee|graduate|new grad|fresh(?:er)?s?(?: grad\w*)?|campus|university|"
    r"early[- ]careers?|entry[- ]level|junior|jr)\b", re.I)

# Years a title implies when the text states none.
_TITLE_LEVELS: list[tuple[re.Pattern[str], float]] = [
    (re.compile(r"\b(?:distinguished|fellow|principal|chief)\b", re.I), 10),
    (re.compile(r"\b(?:staff|architect|vp|avp)\b", re.I), 8),
    (re.compile(r"\b(?:lead|expert)\b", re.I), 6),
    (re.compile(r"\b(?:senior|sr|snr|experienced)\b\.?", re.I), 5),
    (re.compile(r"\b(?:iv|v)\b|\b(?:engineer|sde|developer|swe|mts|e|l)[ -]?[4-9]\b", re.I), 7),
    (re.compile(r"\biii\b|\b(?:engineer|sde|developer|analyst|swe|mts|e|l)[ -]?3\b", re.I), 5),
    (re.compile(r"\bii\b|\b(?:engineer|sde|developer|analyst|swe|mts|e|l)[ -]?2\b", re.I), 2),
    # "Software Engineer I", "SDE-1", "Associate Engineer": the first rung.
    (re.compile(r"\b(?:engineer\w*|sde|developer|analyst|swe|researcher|administrator)\s*[-–]?\s*(?:i|1)\b|^associate\b", re.I), 0),
]


def _digits(text: str) -> str:
    """"three (3) years" -> "3 years", so one set of patterns is enough."""
    def replace(match: re.Match[str]) -> str:
        return _WORD_NUMBERS[match.group(1).casefold()] + match.group(3)
    words = "|".join(_WORD_NUMBERS)
    text = re.sub(rf"\b({words})(\s*\(\s*\d{{1,2}}\s*\+?\s*\))?(\s*\+?\s*(?:or more\s+)?(?:years?|yrs?)\b)", replace, text, flags=re.I)
    return re.sub(r"\(\s*(\d{1,2})\s*\)(?=\s*\+?\s*(?:years?|yrs?))", r"\1", text)


def _mentions(line: str) -> list[tuple[int, float, float | None, str]]:
    """Every number of years in a line that could be a requirement."""
    found: dict[int, tuple[int, float, float | None, str]] = {}
    for pattern in _MENTIONS:
        for match in pattern.finditer(line):
            low = float(match.group(1))
            high = float(match.group(2)) if pattern.groups > 1 and match.group(2) else None
            number_at = match.start(1)
            before, after = line[max(0, match.start() - 40): match.start()], line[match.end():]
            number_end = match.end(2) if high is not None else match.end(1)
            rest = re.sub(rf"^\s*\+?\s*{_YEARS}", "", line[number_end:], count=1, flags=re.I)
            # Nobody asks for 16+ years; that is a company describing itself.
            if low > 15 or _NOT_AFTER.search(after) or _NOT_AFTER.search(rest) or _NOT_BEFORE.search(before):
                continue
            if high is not None and high < low:
                high = None
            old = found.get(number_at)
            # Keep the version that knows the maximum, then the longer quote.
            if old is None or (high is not None and old[2] is None):
                found[number_at] = (number_at, low, high, match.group(0).strip(" -–:.,"))
    # "2-4 years" also matches as "4 years ...": drop numbers inside a range.
    kept: list[tuple[int, float, float | None, str]] = []
    for item in sorted(found.values()):
        if kept and item[0] < kept[-1][0] + len(kept[-1][3]):
            continue
        kept.append(item)
    return kept


# "3+ years experience preferred" - the years themselves are the preference.
_PREFERRED_AFTER = re.compile(
    r"^[^,;(\n]{0,70}\b(?:preferred|is a plus|a plus|(?:nice|good)[- ]to[- ]have|desirable|desired|bonus|an advantage)\b", re.I)


def _years_are_preferred(sentence: str, start: int, quote: str) -> bool:
    """Is the number of years itself optional?

    "Preferably 3+ years" and "3+ years preferred" are optional. In "3+ years of
    backend work, preferably in fintech" only the fintech part is optional.
    """
    return bool(_PREFERRED_LINE.search(sentence[:start])
                or _PREFERRED_AFTER.search(sentence[start + len(quote):]))


def _lines(text: str) -> list[tuple[str, bool]]:
    """Split into (sentence, in_preferred_section). Headings switch it on and off."""
    result: list[tuple[str, bool]] = []
    preferred_section = False
    for raw in text.splitlines():
        line = raw.strip(" \t•*·-–—▪●○◦")
        if not line:
            continue
        heading = line.rstrip(":").strip()
        if len(heading.split()) <= 9 and not heading.endswith("."):
            if _PREFERRED_HEADING.match(heading):
                preferred_section = True
                if not re.search(r"\d", heading):
                    continue
            elif line.endswith(":") or heading.isupper() or (_OTHER_HEADING.match(heading) and not re.search(r"\d", heading)):
                preferred_section = False
        for sentence in re.split(r"(?<=[.!?;])\s+(?=[A-Z0-9])", line):
            result.append((sentence, preferred_section))
    return result


def read_experience(title: str, description: str, internship: bool = False) -> Experience:
    """How much experience the job asks for, with the evidence.

    Order of trust: years in the title, then required years in the text, then
    explicit words such as "freshers", then what the title implies.
    """
    in_title = _mentions(_digits(title))
    if in_title:
        _, low, high, quote = in_title[0]
        return Experience(low, high, STATED, quote)
    if internship:
        return Experience(0, None, FRESHER, None)

    required: list[tuple[float, float | None, str]] = []
    preferred: list[tuple[float, float | None, str]] = []
    fresher_quote: str | None = None
    for sentence, optional_section in _lines(_digits(description)):
        if _ABOUT_COMPANY.search(sentence) and not _CANDIDATE.search(sentence):
            continue
        for start, low, high, quote in _mentions(sentence):
            optional = optional_section or _years_are_preferred(sentence, start, quote)
            (preferred if optional else required).append((low, high, quote))
        if fresher_quote is None and len(sentence) < 400:
            words = _FRESHER_WORDS.search(sentence)
            if words and not _FRESHER_NOT_ABOUT_YOU.search(sentence):
                fresher_quote = words.group(0)

    if required:
        starts_at_zero = [r for r in required if r[0] == 0]
        if starts_at_zero:
            low, high, quote = starts_at_zero[0]
        elif fresher_quote and min(r[0] for r in required) <= 1:
            # "1-2 years, freshers with good projects can apply"
            low, high, quote = 0, None, fresher_quote
        else:
            # Several numbers ("5+ years overall, 2+ with Kafka"): the largest
            # minimum is the real bar.
            low, high, quote = max(required, key=lambda r: r[0])
        return Experience(low, high, STATED if quote != fresher_quote else FRESHER, quote)

    if _FRESHER_TITLE.search(title):
        return Experience(0, None, FRESHER, _FRESHER_TITLE.search(title).group(0))
    level = next((years for pattern, years in _TITLE_LEVELS if pattern.search(title)), None)
    if preferred and level is not None and (level <= 2 or preferred[0][0] >= 3):
        # "System Administrator I ... preferred: 5+ years" is not an entry-level job.
        low, high, quote = preferred[0]
        return Experience(low, high, PREFERRED, quote)
    if level is not None and not (fresher_quote and level <= 2):
        return Experience(level, None, TITLE, None)
    if fresher_quote:
        return Experience(0, None, FRESHER, fresher_quote)
    if preferred:
        low, high, quote = preferred[0]
        return Experience(low, high, PREFERRED, quote)
    return Experience(None, None, UNKNOWN)


# ------------------------------------------------------- graduation batch

_BATCH_WORDS = re.compile(
    r"\b(?:batch(?:es)?|graduat\w*|pass(?:ed|ing)?[ -]?outs?|pass(?:ed|ing) (?:out )?(?:in|year)|class of|year of passing|yop|"
    r"completing (?:your|their) (?:degree|studies)|degree (?:in|by))\b", re.I)
_BATCH_YEAR = re.compile(r"(?<!\d)20(2[2-9]|3[0-2])(?!\d)")
_BATCH_RANGE = re.compile(r"(?<!\d)20(2[2-9]|3[0-2])\s*(?:-|–|—|to)\s*(?:20)?(2[2-9]|3[0-2])(?!\d)")
_BATCH_LATER = re.compile(r"(?<!\d)20(2[2-9]|3[0-2])\s*(?:or|and|&)\s*(?:later|after|onwards?|beyond|above)", re.I)


def _years_in(sentence: str) -> set[int]:
    """All years from 2022 to 2032 a sentence names, with ranges filled in."""
    years = {2000 + int(y) for y in _BATCH_YEAR.findall(sentence)}
    for match in _BATCH_RANGE.finditer(sentence):
        first, last = 2000 + int(match[1]), 2000 + int(match[2])
        if first <= last <= first + 4:
            years.update(range(first, last + 1))
    for match in _BATCH_LATER.finditer(sentence):
        years.update(range(2000 + int(match[1]), 2000 + int(match[1]) + 4))
    return years


def read_batches(title: str, description: str) -> list[int]:
    """Graduation years a job is limited to, e.g. [2026, 2027]. Empty = no limit stated."""
    in_title = _years_in(title) if _BATCH_WORDS.search(title) else set()
    if in_title:
        return sorted(in_title)  # "2027 Batch" in the title beats an old line below
    years: set[int] = set()
    for sentence, optional_section in _lines(description):
        if optional_section or not _BATCH_WORDS.search(sentence) or len(sentence) > 400:
            continue
        years |= _years_in(sentence)
    return sorted(years) if len(years) <= 5 else []


# -------------------------------------------------------- which colleges

_IIT = re.compile(r"\bIIT(?:s|ians?)?\b")
_TIER_1 = re.compile(r"\b(?:tier[ -]?(?:1|one|i)\b|top[ -]tier|premier)\s+(?:\w+\s+){0,2}(?:colleges?|institut\w+|universit\w+|schools?)", re.I)
_STUDY = re.compile(r"\b(?:degree|bachelor\w*|b\.?\s?tech|b\.?\s?e|graduat\w*|education|college|pursuing|institutes?|prefer\w*)\b", re.I)


def read_college(description: str) -> str | None:
    """A note if the job is limited to certain colleges, else None.

    Few jobs say this, but a visitor should know before spending an evening on
    the application.
    """
    for sentence, optional_section in _lines(description):
        if len(sentence) > 400 or not _STUDY.search(sentence) or _ABOUT_COMPANY.search(sentence):
            continue
        if _IIT.search(sentence):
            who = "IIT graduates"
        elif _TIER_1.search(sentence):
            who = "tier-1 college graduates"
        else:
            continue
        softer = optional_section or _PREFERRED_LINE.search(sentence)
        return f"{'Prefers' if softer else 'Asks for'} {who}"
    return None


# ------------------------------------------------------------ minimum marks

_CGPA = re.compile(
    r"(?<![\d.])(\d(?:\.\d{1,2})?)\s*(?:\+|/\s*10(?:\.0)?|and above|or above|or higher)?\s*(?:c\.?g\.?p\.?a|g\.?p\.?a)\b|"
    r"\b(?:c\.?g\.?p\.?a|g\.?p\.?a)\.?\s*(?:score\s*)?(?:of|:|>=?|≥|-|–|is|should be|must be|above|at least|minimum|min\.?|greater than)*\s*"
    r"(?:of\s*|at least\s*)?(\d(?:\.\d{1,2})?)(?![\d%])", re.I)
_PERCENT = re.compile(
    r"(?<!\d)([5-9]\d)\s*(?:%|percent|per cent)(?=[^.\n]{0,60}\b(?:academics?|aggregate|marks|throughout|10th|12th|x(?:ii)?th|graduation|"
    r"degree|b\.?\s?tech|b\.?\s?e)\b)|\b(?:academics?|aggregate|marks|throughout|10th|12th|percentage)\b[^.\n%]{0,50}?(?<!\d)([5-9]\d)\s*(?:%|percent|per cent)",
    re.I)


@dataclass(frozen=True)
class Marks:
    """A minimum score. ``cgpa`` is set only when it is on the 10-point scale."""

    cgpa: float | None
    quote: str


def read_marks(description: str) -> Marks | None:
    for sentence, optional_section in _lines(description):
        if optional_section or _PREFERRED_LINE.search(sentence) or len(sentence) > 400:
            continue
        match = _CGPA.search(sentence)
        if match:
            value = float(match.group(1) or match.group(2))
            # 3.0 or 3.5 is the American 4-point scale; it cannot be compared.
            if 5 <= value <= 10:
                return Marks(value, match.group(0).strip(" :-"))
            if 2 <= value <= 4:
                return Marks(None, match.group(0).strip(" :-"))
        match = _PERCENT.search(sentence)
        if match:
            return Marks(None, f"{match.group(1) or match.group(2)}%")
    return None
