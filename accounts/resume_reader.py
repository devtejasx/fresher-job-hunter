"""Fill the empty parts of a profile from the text of a resume.

Like ``matching/describe.py`` this is a set of plain rules, not AI: the text
never leaves this server. It only fills what is still empty, and the person
sees every value on the form before relying on it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date

from accounts.profile import FullProfile
from matching.describe import LONG_TEXT, MAX_TEXT, read_description
from openings.places import read_places

_PHONE = re.compile(r"(?<![\d.])(?:\+?91[\s-]{0,2}|0)?([6-9]\d{4})[\s-]?(\d{5})(?!\d)")
_GITHUB = re.compile(r"github\.com/([a-z0-9][a-z0-9-]{0,38})(?![\w-])", re.I)
_LINKEDIN = re.compile(r"linkedin\.com/in/([\w%-]{3,100})", re.I)
# Addresses that are somebody else's page, not the person's own website.
_NOT_THEIRS = re.compile(r"github\.com|linkedin\.com|mailto:|tel:|gmail\.com|google\.com|leetcode|hackerrank|kaggle|codechef|"
                         r"codeforces|geeksforgeeks|youtube|youtu\.be|medium\.com|twitter|x\.com|instagram|coursera|udemy|"
                         r"npmjs|pypi\.org|doi\.org|arxiv", re.I)

# The highest degree wins: a master's student also lists the bachelor's.
_DEGREES = tuple((name, re.compile(pattern)) for name, pattern in (
    ("M.Tech / M.E.", r"(?i:\bm\.?\s?tech\b|\bmaster of (?:technology|engineering)\b)|\bM\.E\b"),
    ("MCA", r"(?i:\bmca\b|\bmaster of computer applications?\b)"),
    ("MBA", r"(?i:\bmba\b|\bmaster of business administration\b)"),
    ("M.Sc", r"(?i:\bm\.?\s?sc\b|\bmaster of science\b)"),
    ("B.Tech / B.E.", r"(?i:\bb\.?\s?tech\b|\bbachelor(?:'?s)? (?:of|in) (?:technology|engineering)\b)|\bB\.\s?E\b|\bBE\b(?= in| \()"),
    ("BCA", r"(?i:\bbca\b|\bbachelor of computer applications?\b)"),
    ("B.Sc", r"(?i:\bb\.?\s?sc\b|\bbachelor of science\b)"),
    ("Diploma", r"(?i:\bdiploma\b)"),
))
_BRANCHES = tuple((name, re.compile(pattern, re.I)) for name, pattern in (
    ("Computer Science (AI and ML)", r"computer science[^\n]{0,30}\b(?:ai|artificial intelligence|machine learning)\b"),
    ("Computer Science", r"computer science|\bcse\b|computer engineering"),
    ("Information Science", r"information science|\bise\b"),
    ("Information Technology", r"information technology"),
    ("AI and Machine Learning", r"artificial intelligence (?:and|&) machine learning"),
    ("AI and Data Science", r"artificial intelligence (?:and|&) data science"),
    ("Data Science", r"(?:b\.?tech|degree|bachelor\w*|master\w*)[^\n]{0,30}data science"),
    ("Electronics and Communication", r"electronics (?:and|&) communication|\bece\b"),
    ("Electrical and Electronics", r"electrical (?:and|&) electronics|\beee\b"),
    ("Electrical", r"electrical engineering"),
    ("Mechanical", r"mechanical engineering"),
    ("Civil", r"civil engineering"),
))
_COLLEGE = re.compile(r"\b(?:university|college|institute|iit|nit|iiit|bits pilani|vit)\b", re.I)
_NOT_COLLEGE = re.compile(r"school|pre[- ]?university|\bp\.?u\.?\b|junior college|board|percent|%|intern|developer|engineer at", re.I)
_EDUCATION = re.compile(r"^\W*(?:education|academics?|educational qualifications?|academic details)\W*$", re.I | re.M)
_PIECES = re.compile(r"\s*[|•·\t]\s*|\s{3,}|\s+[-–—]\s+|,\s+(?=[A-Z])")
_CLASS_12 = re.compile(r"(?:class\s*(?:12|xii)\b|\b12th\b|\bxii\b|\bhsc\b|\bpuc\b|pre[- ]?university|intermediate|higher secondary)"
                       r"[^%]{0,90}?(?<![\d.])(\d{2}(?:\.\d{1,2})?)\s*%", re.I)
_CLASS_10 = re.compile(r"(?:class\s*(?:10|x)\b|\b10th\b|\bsslc\b|\bssc\b|matriculation|(?<!higher )secondary school)"
                       r"[^%]{0,90}?(?<![\d.])(\d{2}(?:\.\d{1,2})?)\s*%", re.I)


def _first(patterns: Iterable[tuple[str, re.Pattern[str]]], text: str) -> str:
    return next((name for name, pattern in patterns if pattern.search(text)), "")


def _college(text: str) -> str:
    """The piece of a line that names the college: "PES University | Bengaluru".

    A college can also be a customer in a project, so only one that stands next
    to a degree, or right under "Education", counts. Otherwise: leave it empty.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for number, line in enumerate(lines):
        if not _COLLEGE.search(line) or _NOT_COLLEGE.search(line) or len(line) > 200:
            continue
        nearby = "\n".join(lines[max(0, number - 1): number + 3])
        if not (_first(_DEGREES, nearby) or _EDUCATION.search("\n".join(lines[max(0, number - 2): number]))):
            continue
        for piece in _PIECES.split(line):
            if _COLLEGE.search(piece) and 3 <= len(piece) <= 80:
                return re.sub(r"\s*\(?\b20\d\d\b.*$", "", piece).strip(" ,.-–()")
    return ""


def _marks(pattern: re.Pattern[str], text: str) -> float | None:
    match = pattern.search(text)
    return float(match.group(1)) if match and float(match.group(1)) >= 33 else None


def read_details(text: str, links: Iterable[str]) -> dict[str, object]:
    """Contact details and education. Only what was found is in the answer."""
    addresses = [*links, *re.findall(r"https?://[^\s,;|)>\]]+", text)]
    everything = "\n".join([text, *addresses])
    found: dict[str, object] = {
        "degree": _first(_DEGREES, text), "branch": _first(_BRANCHES, text), "college": _college(text),
        "class12": _marks(_CLASS_12, text), "class10": _marks(_CLASS_10, text)}
    if match := _PHONE.search(text):
        found["phone"] = f"+91 {match.group(1)} {match.group(2)}"
    if match := _GITHUB.search(everything):
        found["github"] = f"https://github.com/{match.group(1)}"
    if match := _LINKEDIN.search(everything):
        found["linkedin"] = f"https://www.linkedin.com/in/{match.group(1)}"
    own = next((address.rstrip("./") for address in addresses
                if address.startswith("http") and len(address) <= 200 and not _NOT_THEIRS.search(address)), "")
    found["website"] = own
    return {name: value for name, value in found.items() if value}


_LABELS = {"grad_year": "graduation year", "cgpa": "CGPA", "degree": "degree", "branch": "branch",
           "college": "college", "class12": "class 12 marks", "class10": "class 10 marks", "phone": "phone number",
           "city": "city", "github": "GitHub", "linkedin": "LinkedIn", "website": "website"}


def fill_from_resume(profile: FullProfile, text: str, links: Iterable[str],
                     today: date) -> tuple[FullProfile, list[str]]:
    """The profile with its empty fields filled in, and what was found ("CGPA", "12 skills")."""
    text = text[:MAX_TEXT]
    # A very short resume would be read as a sentence, in which a city is a wish.
    described = read_description(text if len(text) > LONG_TEXT else text.ljust(LONG_TEXT + 1, "\n") + ".", today)
    details = read_details(text, links)
    details.update({name: value for name, value in (("grad_year", described.grad_year), ("cgpa", described.cgpa)) if value})
    top = read_places(text.splitlines()[:6]).cities          # an address stands at the top
    if top:
        details["city"] = top[0]

    new = {name: value for name, value in details.items() if getattr(profile, name) in ("", None)}
    found = [_LABELS[name] for name in _LABELS if name in new]
    skills = [skill for skill in described.skills if skill not in profile.skills]
    if skills:
        new["skills"] = (*profile.skills, *skills)[:60]
        found.append(f"{len(skills)} skill{'' if len(skills) == 1 else 's'}")
    return profile.model_copy(update=new), found
