# Job Hunter

**A website that answers one question: "Which software openings am I eligible for?"**

**Open it: <https://fresher-job-hunter.vercel.app>**

![Your companies](docs/dashboard.png)

You create a profile once: education, skills, experience, what you want, contact details. The
site compares it with what about 280 companies ask for, and shows **how many companies have an
opening for you**, which ones, and why. It is a job portal for software freshers in India:

* **Your companies**: one circle per company that is hiring. Filled means you can apply today.
* **Hiring now**: what each of these companies does, where it is, what it asks for and every opening.
* **Company list**: 122,000 companies in 212 countries and territories, sorted into finance,
  service-based IT, product-based IT and 17 other groups.
* **Search**: all openings, by role, skill, company, city, experience and date.
* **My jobs**: save openings, mark where you applied, keep notes, follow companies.
* **Ready to paste**: marks, links and phone number, one tap to copy into a company's form.
* **Accounts**: sign up, log in, log out, settings, download or delete everything.

Without an account there is still the **quick check**: describe yourself in a sentence, upload a
resume or answer five short steps, and see matching openings. Nothing about that is stored.

The project also has a second part: **email alerts for one person** (you), which use
Firecrawl to read company career pages. The two parts share code but work separately.

| | Website | Your email alerts |
|---|---|---|
| For | everyone who opens it | you |
| Reads | public job boards of 285 companies (free) | career pages with Firecrawl (credits) |
| Filters by | each person's profile | `config/filters.toml` |
| Needs | a database for the accounts (free) | Firecrawl key, Gmail App Password |

**Put your own copy online: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)** (free, about 15 minutes).

## Try it on your computer

```powershell
cd C:\PROJECT\asd\fresher-job-hunter
.\.venv\Scripts\Activate.ps1
python main.py web              # then open http://127.0.0.1:8000
python main.py openings         # refresh the list of openings (~3 minutes, free)
python main.py world            # build the company list again (once or twice a year, free)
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
            (once a day, python main.py openings)                     ^
                                             accounts database  ->  profile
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

### 3. Understand the visitor, then match (`matching/`)

`describe.py` turns *"Final year, 7.8 CGPA. Python and React. Bengaluru or remote"* into answers:
class of 2027, CGPA 7.8, two skills, one city, remote. It is not AI. It uses the same word lists
as the job reader, so it is instant, free and predictable, and the page always shows what was
understood. From a resume it only takes the year, marks and skills: a city there is an address,
not a wish.

`matcher.py` then sorts the openings into three groups:

![The results](docs/results.png)

| Group | Meaning |
|---|---|
| **You can apply to these** | the visitor meets the experience, batch and marks asked for |
| **Check these before you apply** | nothing rules them out, but something is open ("Experience not stated") |
| **One year short** | asks for up to one year more than they have |

Everything else is hidden, and the page says how many and why. If an opening fits except for
one wish, it becomes a suggestion: *"See more by adding Pune +8"*.

### 4. The company database (`openings/companies.py`)

![The company database](docs/companies.png)

Put together whenever the openings are refreshed, from two files: `config/company_facts.toml` (what
each company does, in one plain line, and its field) and `openings.json` (what it is hiring for
today). `openings/search.py` is the search box: it knows that "reactjs" is React, "bangalore" is
Bengaluru, and that a developer, an engineer and an SDE are the same job.

### 5. The company list (`world/`)

![The company list](docs/company-list.png)

| File | What it does |
|---|---|
| `sources.py` | asks Wikidata, the free database behind Wikipedia, which companies have a website and an article |
| `fields.py` | decides what each one does: its type, industry, description, products and name all vote |
| `build.py` | corrects and completes it with `config/company_list.toml`, and writes `web/data/world.sqlite` |
| `store.py` | the searches the website does in that file |

There is no complete list of every company on earth; this one has the companies Wikidata knows, plus
about 150 Indian ones added by hand. Is a company in the wrong field or missing? Change
`config/company_list.toml` and run `python main.py world` (2 to 4 minutes, no internet needed within a month
of the last time). `python -m scripts.fetch_logos --world` fetches the logos of the best known ones.

### 6. Accounts (`accounts/`)

| File | What it does |
|---|---|
| `database.py` | opens the database and creates its tables: a SQLite file on your computer, Postgres online |
| `security.py` | password hashes, recovery codes, random keys |
| `users.py` | sign up, log in, stay logged in, log out, delete |
| `limits.py` | stops people from guessing passwords |
| `profile.py` | the profile, what is still missing, and the details ready to paste |
| `resume_reader.py` | fills the empty parts of a profile from a resume |
| `lists.py` | saved openings and followed companies |

On your computer everything is in `data/accounts.db` (git-ignored). Six tables: `users`, `sessions`,
`profiles`, `tracked_jobs`, `followed_companies` and `attempts`.

The site sends no email. So instead of a "forgot password" email, everyone gets a **recovery code**
once, when they sign up. It works one time and is then replaced by a new one.

### 7. Show (`web/`)

FastAPI and Jinja2 templates. Every page works without JavaScript; the scripts add live filters,
saving without leaving the page, copy buttons and the resume upload.

| File | What it does |
|---|---|
| `app.py` | puts the parts together, security headers, pages for when something goes wrong |
| `home.py` | the first page: quick check, or your companies when you are logged in |
| `quick.py`, `form.py` | the quick check without an account |
| `account.py` | sign up, log in, log out, forgotten password, settings |
| `profile_pages.py`, `profile_form.py` | the profile, step by step |
| `browse.py` | search, openings, hiring companies, My jobs |
| `world_pages.py`, `logos.py` | the company list, and which companies have a logo |
| `pages.py` | what all pages share: who is visiting, forms, messages |
| `templates/`, `static/` | the pages, styles, scripts, font and drawings |

### How accounts are protected

* Passwords are stored as slow, salted hashes (scrypt), never as text. Easy ones are refused.
* The login cookie cannot be read by scripts and is only sent over HTTPS. The database holds a hash
  of it, so a stolen copy of the database logs nobody in.
* After 10 wrong passwords an account rests for 15 minutes for that visitor.
* Forms sent from other websites are refused, and only this site's own scripts can run.
* Changing the password logs out all other devices. Important changes ask for the password again.
* Nobody but the person can see a profile. One click downloads everything, one deletes it.

## Change things without touching Python

| To... | Edit |
|---|---|
| add or remove a company | `config/boards.toml` (the file explains how) |
| change what the site says about a company | `config/company_facts.toml` |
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
openings/         collect openings from job boards, read their facts, companies, search
matching/         understand one visitor and compare them with every opening
accounts/         sign up, log in, profiles, saved jobs and their database
web/              the website: pages, templates/, static/, data/openings.json
scraper/ extraction/ discovery/ filters/ pipeline/     the Firecrawl pipeline
database/ notifications/     SQLite storage, Gmail alerts and digest
scheduler/        the tasks and the timer
.github/workflows/   refresh-openings (daily), tests (every push), daily-job-alerts (optional)
tests/            pytest: no network, no credits, no real email
docs/             DEPLOYMENT.md
```

## Tests

```powershell
python -m pytest            # about a minute
```

They cover the traps found in real postings ("Indianapolis, Indiana" is not in India, "15 years
of full time education" is not work experience, "5+ years, preferably in fintech" does need 5
years), the daily refresh, visitors' sentences and resumes, every matching rule, the whole way from
signing up to deleting an account, safety (password guessing, forms from other websites, HTML
injection, one person never sees another's data, nothing logged) and mistakes that would only show
after going online. GitHub runs the accounts tests on Postgres as well.

## Being a good guest

- robots.txt is checked before every page, and requests to each site are spaced out.
- The site shows facts and links to the company's page. It does not copy job descriptions.
- It never applies for anyone, never logs in anywhere and never solves CAPTCHAs.
- Secrets live only in `.env` (git-ignored), GitHub Secrets or Vercel's settings, never in the code.
