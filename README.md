# Fresher Job Hunter

**A website that answers one question: "Which software openings am I eligible for?"**

A visitor fills in their graduation year, experience, CGPA, skills and cities. The site
compares that with what ~270 companies ask for and shows the software jobs and internships
in India they can apply to, with the reason for each one.

There is no sign-up, and nothing a visitor types is stored.

The project also has a second part: **email alerts for one person** (you), which use
Firecrawl to read company career pages. The two parts share code but work separately.

| | Website | Your email alerts |
|---|---|---|
| For | everyone who opens it | you |
| Reads | public job boards of 285 companies (free) | career pages with Firecrawl (credits) |
| Filters by | what each visitor fills in | `config/filters.toml` |
| Needs | nothing | Firecrawl key, Gmail App Password |

**Put it online: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)** (free, about 10 minutes).

## Try it on your computer

```powershell
cd C:\PROJECT\asd\fresher-job-hunter
.\.venv\Scripts\Activate.ps1
python main.py web              # then open http://127.0.0.1:8000
python main.py openings         # refresh the list of openings (~3 minutes, free)
```

First time on a new computer:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
```

## How the website works

```
job boards  ->  collect  ->  read the facts  ->  openings.json  ->  match  ->  page
            (once a day, python main.py openings)               (for every visitor)
```

### 1. Collect (`openings/`)

Many companies use a hiring tool that publishes their openings for programs to read:

| Board | How it is read |
|---|---|
| Greenhouse, Lever | their official public APIs |
| Ashby | the public careers pages, which carry standard schema.org job data |

`http_client.py` checks robots.txt before every page, spaces out requests, and retries when
a site says "slow down". Most important: **a failed request is never treated as "no jobs"**.
If a board cannot be read, its openings stay on the site for up to 5 days.

Left out on purpose: SmartRecruiters (its robots.txt does not allow it), companies that ask
not to be indexed, and job aggregators.

### 2. Read the facts

| File | What it works out |
|---|---|
| `roles.py` | which kind of software job it is, or that it is not one |
| `places.py` | Indian cities ("Bengaluru-VTP, India", "IND - Gurgaon"), remote or not |
| `requirements.py` | years of experience, graduation batch, minimum marks, college limits |
| `skills.py` | skills, using `config/skills.toml` |

The rules were tuned on ~3,000 real openings. They keep the exact words they found and never
guess: if a job does not state its experience, the site says "Experience not stated".

### 3. Match (`matching/`)

Openings are sorted into three groups:

| Group | Meaning |
|---|---|
| **You can apply to these** | the visitor meets the experience, batch and marks asked for |
| **Check these before you apply** | nothing rules them out, but something is open ("Experience not stated") |
| **One year short** | asks for up to one year more than they have |

Everything else is hidden, and the page says how many and why. If an opening fits except for
one wish, it becomes a suggestion: *"See more by adding Pune +8"*.

### 4. Show (`web/`)

FastAPI and Jinja2 templates. The page works without JavaScript; the small script adds the
live count and remembers answers in the visitor's own browser.

**Privacy:** the form is sent as POST, used once and forgotten. It is never stored, logged or
put in a web address. There are no cookies, no trackers and no third-party files.

## Change things without touching Python

| To... | Edit |
|---|---|
| add or remove a company | `config/boards.toml` (the file explains how) |
| add a skill | `config/skills.toml` |
| change your own alert filters | `config/filters.toml` |

Then run `python main.py openings`. Job texts are kept in `data/job_texts.json.gz`, so a new
skill is found in all openings without downloading them again.

## All commands

```powershell
# The website
python main.py openings             # refresh the list of openings (0 credits)
python main.py web                  # run the website on this computer

# Your email alerts (see docs/DEPLOYMENT.md, part 2)
python main.py run                  # find, store and email new jobs (~35 credits)
python main.py run --dry-run        # same, but emails are saved to data/outbox/
python main.py daily                # openings + run + daily digest
python main.py schedule             # keep running on a timer
python main.py alerts | digest      # one step only
python main.py status               # what is stored, on the site, and any problems
```

The step-by-step scripts from the learning phases are still in `scripts/`.

## Project layout

```
main.py           every command
config/           boards.toml, skills.toml (website) - filters.toml, companies.toml (alerts), settings
openings/         collect openings from job boards and read their facts
matching/         compare one visitor with every opening
web/              the website: app.py, form.py, templates/, static/, data/openings.json
scraper/ extraction/ discovery/ filters/ pipeline/     the Firecrawl pipeline
database/ notifications/     SQLite storage, Gmail alerts and digest
scheduler/        the tasks and the timer
.github/workflows/   refresh-openings (daily), tests (every push), daily-job-alerts (optional)
tests/            pytest: no network, no credits, no real email
docs/             DEPLOYMENT.md
```

## Tests

```powershell
python -m pytest            # about 10 seconds
```

They cover the traps found in real postings ("Indianapolis, Indiana" is not in India, "15 years
of full time education" is not work experience, "5+ years, preferably in fintech" does need 5
years), the daily refresh, every matching rule, the pages, safety (HTML injection, oversized
requests, nothing logged) and mistakes that would only show after going online.

## Being a good guest

- robots.txt is checked before every page, and requests to each site are spaced out.
- The site shows facts and links to the company's page. It does not copy job descriptions.
- It never applies for anyone, never logs in anywhere and never solves CAPTCHAs.
- Secrets live only in `.env` (git-ignored) or GitHub Secrets. The website needs none.
