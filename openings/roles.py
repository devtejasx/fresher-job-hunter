"""Decide from a job title which kind of software job it is, if any.

``role_of("Software Engineer, Backend")`` -> ``"backend"``
``role_of("Backend Engineer - AI Platform")`` -> ``"backend"`` (not "ml")
``role_of("Account Executive")`` -> ``None``: not a software job, so not shown.

How a title is read:

1. The part before the first comma, dash or bracket is the job itself; the rest
   is usually the team: "SDE 2 - Customer Experience" is a software job.
2. Titles of other professions, and people-manager titles, are dropped.
3. A specific role in the first part wins; otherwise one anywhere in the title.
4. Otherwise "Software Engineer", "SDE", "Developer" ... is general software.

The word lists were tuned against ~3,000 real titles from Indian openings.
"""

from __future__ import annotations

import re

# Key -> the name visitors see. The order is the order on the form.
ROLES: dict[str, str] = {
    "backend": "Backend",
    "frontend": "Frontend",
    "fullstack": "Full stack",
    "mobile": "Mobile apps",
    "data": "Data and analytics",
    "ml": "AI and ML",
    "devops": "Cloud and DevOps",
    "qa": "Testing and QA",
    "security": "Security",
    "embedded": "Embedded and VLSI",
    "support": "Technical support",
    "solutions": "Solutions engineering",
    "software": "General software",
}

# A plain "Software Engineer" job fits people looking for any of these too.
GENERAL_SOFTWARE_FITS = frozenset({"backend", "frontend", "fullstack", "software"})


def _words(pattern: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![a-z0-9])(?:{pattern})(?![a-z0-9])", re.I)


_NOT_SOFTWARE = _words(
    r"sales|presales|pre-sales|account (?:executive|manager|director)|business development|bdr|sdr|"
    r"marketing|marketer|seo|content|copywriter|writer|recruit\w*|talent|hr|human resources|people (?:ops|partner)|"
    r"customer success|customer experience|customer support (?:associate|executive|specialist)|"
    r"product (?:manager|owner|marketing|designer|specialist|analyst)|program manager|project manager|"
    r"scrum master|agile coach|designer|ux|graphics?|video (?:editor|producer)|motion|finance|accountant|accounting|accounts|audit\w*|"
    r"gtm|payroll|tax|legal|counsel|compliance|paralegal|procurement|supply chain|logistics|warehouse|facilities|"
    r"admin(?:istrative)? assistant|executive assistant|office|operations (?:associate|executive|analyst|manager)|"
    r"annotat\w+|labell?ing|moderat\w+|transcri\w+|linguist|translator|teacher|tutor|trainer|"
    r"data entry|ai data specialist|3d design|campaign|civil|mechanical|electrical (?:design|maintenance|engineer)|chemical|structural|geotechnical|transportation|"
    r"clinical|medical|pharma\w*|nurse|biolog\w+|chemist|actuar\w+|underwriter|trader|"
    r"business analyst|financial analyst|risk analyst|research associate|market research"
)
# People managers. "Technical lead" is still a hands-on job, so it stays.
_MANAGER = _words(
    r"manager|director|vp|avp|svp|vice president|head|chief|cto|president|partner|general manager"
)

# A title that starts with one of these is a software job whatever follows the dash.
_SOFTWARE_HEAD = _words(r"software|sde[ -]?\d?|swe|sdet|(?:backend|back-end|frontend|front-end|full[ -]?stack|platform|data|ml|"
                        r"machine learning|ai|devops|security|android|ios|java|python|principal|senior|staff) (?:engineer|developer)|"
                        r"data (?:scientist|analyst)|developer|programmer|mts")

# "AI Associate" or "Reference Data" alone is not enough: the title must also
# name a technical job.
_TECH_NOUN = _words(r"engineer\w*|enginner|developer|scientists?|researchers?|architect|analyst|programmer|interns?|internship|trainee|"
                    r"apprentice|sde[ -]?\d?|swe|sdet|technical staff|mts|modell?er|tester|administrator|admin|dba|lead|consultant|"
                    r"specialist|research|development|pentester|desk")

# Specific roles, most distinctive first: "Android QA Engineer" is a QA job.
_SPECIFIC: list[tuple[str, re.Pattern[str]]] = [
    ("qa", _words(r"qa|qe|sdet|quality (?:assurance|engineer\w*)|software quality|test(?:ing)?(?: automation)? engineer\w*|"
                  r"tester|testing|engineer in test|developer in test|automation (?:test\w*|engineer|qa)|test (?:lead|architect|analyst)")),
    ("security", _words(r"(?:cyber|application|product|cloud|information|network|infrastructure|offensive|platform)[ -]?security|"
                        r"cybersecurity|appsec|infosec|devsecops|security (?:engineer\w*|analyst|researcher|architect|operations|consultant|intern)|"
                        r"penetration tester|pentest\w*|vulnerability|soc analyst|threat|malware|(?:iam|identity) engineer")),
    ("support", _words(r"(?:technical|application|product|customer|production|it|desktop|cloud|software|l1|l2|l3|tier \d) support|"
                       r"support (?:engineer|analyst|technician)|technical services? engineer|"
                       r"it (?:operations )?engineer|service desk|help ?desk|noc (?:engineer|analyst)|escalation engineer")),
    ("solutions", _words(r"solutions? (?:engineer|architect|consultant|developer)|forward[ -]deployed|deployment engineer|"
                         r"implementation (?:engineer|consultant|specialist)|integrations? (?:engineer|specialist|developer)|"
                         r"customer engineer|partner engineer|onboarding engineer|technical (?:consultant|account engineer)|field engineer|"
                         r"developer (?:advocate|relations)")),
    ("mobile", _words(r"android|ios|mobile|react native|flutter|kotlin|swift")),
    ("embedded", _words(r"embedded (?:software|firmware|systems?|linux|c|engineer\w*|developer|hardware|interns?)|firmware|hardware|fpga|vlsi|rtl|asic|"
                        r"soc design|physical design|(?:logic\w*|layout|circuit|board|ic|memory) design|design verification|"
                        r"verification engineer|silicon|analog|mixed signal|pcb|device driver|bios|robotics|post[ -]silicon|"
                        r"signal integrity|layout engineer|dft|sta engineer|cad engineer")),
    ("ml", _words(r"machine learning|ml|mlops|ai|a\.i\.|artificial intelligence|deep learning|nlp|computer vision|llm|genai|gen ai|"
                  r"generative|data scientists?|data science|applied scientist|research (?:scientist|engineer)|prompt engineer|"
                  r"perception|speech")),
    ("data", _words(r"data(?! cent)|dataops|analytics|business intelligence|bi|etl|elt|database|dba|sql|big data|power bi|tableau|"
                    r"snowflake|databricks|quant\w* (?:researcher|analyst|research)|reporting (?:engineer|developer)")),
    ("devops", _words(r"devops|dev ops|sre|site reliab\w+|reliability engineer|infrastructure|infra|kubernetes|platform ?ops|"
                      r"cloud (?:\w+ )?(?:engineer\w*|ops|operations|architect|admin\w*|developer|sre)|platform engineer\w*|"
                      r"systems? (?:engineer\w*|admin\w*|reliability)|sysadmin|network(?:ing)? (?:development )?(?:engineer|admin\w*|analyst)|"
                      r"(?:linux|unix|windows) (?:engineer|admin\w*)|release engineer|"
                      r"build engineer|production engineer|storage engineer|observability")),
    ("fullstack", _words(r"full[ -]?stack|mern|mean stack|fsd")),
    ("frontend", _words(r"front[ -]?end|ui (?:engineer|developer)|ui/ux (?:engineer|developer)|web (?:developer|engineer)|react(?:\.?js)?|angular|"
                        r"vue|javascript|typescript|wordpress|webflow|shopify developer")),
    ("backend", _words(r"back[ -]?end|server[ -]side|java|python|node(?:\.?js)?|golang|go developer|\.net|dotnet|c#|c\+\+|php|ruby|rust|scala|"
                       r"api|apis|distributed systems?|microservices|kernel|compiler")),
]

_GENERAL = _words(
    r"software|sde|sde[ -]?\d|swe|sdet|developer|programmer|technical staff|mts|smts|amts|"
    r"(?:associate|graduate|trainee|junior|staff|senior|principal|lead|founding|product|application|applications|core|r&d|member) engineer|"
    r"engineer(?:ing)? (?:intern|trainee)|technology (?:analyst|intern)|graduate engineer(?:ing)? trainee|engineer trainee|"
    r"computer scien\w+|quant\w* (?:developer|engineer)|algorithm\w*|performance engineer|tech(?:nical|nology)? lead|"
    r"(?:technical|application|web) architect|engineer (?:i|ii|iii|iv|1|2|3|4)|software development|coding|blockchain|salesforce|servicenow|sap|erp"
)

_HEAD_END = re.compile(r"\s[-–—|]\s|[,(\[:]|\s+[-–—]|[-–—]\s+")


# "Go" is also an everyday word, so only the capitalised language counts.
_GO = re.compile(r"(?<![A-Za-z])Go(?![A-Za-z-])")


def role_of(title: str) -> str | None:
    """The role key for a job title, or None if it is not a software job."""
    title = title.strip()
    head = _HEAD_END.split(title, maxsplit=1)[0] or title
    if _MANAGER.search(head) or _NOT_SOFTWARE.search(head):
        return None
    if not _SOFTWARE_HEAD.search(head) and (_NOT_SOFTWARE.search(title) or _MANAGER.search(title)):
        return None
    if _TECH_NOUN.search(title):
        for text in (head, title):
            for role, pattern in _SPECIFIC:
                if pattern.search(text):
                    return role
            if _GO.search(text):
                return "backend"
    return "software" if _GENERAL.search(title) else None
