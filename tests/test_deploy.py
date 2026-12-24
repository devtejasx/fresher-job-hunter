"""Mistakes that would only show up after putting the website online."""

import re
import subprocess
import sys
import tomllib
from pathlib import Path, PurePosixPath

from config.settings import PROJECT_ROOT

# Files the live website cannot work without.
NEEDED = ["web/app.py", "web/data/openings.json", "web/templates/start.html", "web/static/site.css",
          "web/static/portal.css", "web/static/portal.js", "web/static/fonts/archivo.woff2",
          "web/static/skyline-morning.svg", "config/skills.toml", "config/company_facts.toml",
          "matching/matcher.py", "matching/describe.py", "web/resume.py", "accounts/database.py",
          "pyproject.toml"]


def ignored(path: str, patterns: list[str]) -> bool:
    """Small version of the .gitignore rules, enough for our own files."""
    parts = PurePosixPath(path).parts
    for pattern in patterns:
        if pattern.startswith("/"):
            if PurePosixPath(path).is_relative_to(pattern[1:]):
                return True
        elif any(PurePosixPath(part).match(pattern) for part in parts):
            return True
    return False


def test_vercelignore_keeps_the_site_and_drops_secrets():
    lines = (PROJECT_ROOT / ".vercelignore").read_text(encoding="utf-8").splitlines()
    patterns = [line.strip() for line in lines if line.strip() and not line.startswith("#")]
    assert [p for p in NEEDED if ignored(p, patterns)] == []
    for private in (".env", ".env.local", "data/jobs.db", "data/accounts.db", "logs/app.log", ".venv/x"):
        assert ignored(private, patterns), private


def test_git_keeps_the_openings_and_ignores_secrets():
    """The daily refresh commits web/data/openings.json, so git must see it."""
    def git_ignores(path: str) -> bool:
        return subprocess.run(["git", "check-ignore", "-q", path], cwd=PROJECT_ROOT).returncode == 0

    if not (PROJECT_ROOT / ".git").exists():
        return
    assert [p for p in NEEDED if git_ignores(p)] == []
    for private in (".env", "data/jobs.db", "data/accounts.db", "data/accounts.db-wal", "data/job_texts.json.gz",
                    "logs/app.log", "data/outbox/a.eml"):
        assert git_ignores(private), private


def test_website_packages_have_the_same_versions_in_both_files():
    project = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    everything = (PROJECT_ROOT / "requirements.txt").read_text(encoding="utf-8")
    pinned = dict(re.findall(r"^([\w-]+(?:\[\w+\])?)==([\w.]+)", everything, re.M))
    for package in project["dependencies"]:
        name, version = package.split("==")
        assert pinned[name] == version, name


def test_website_loads_without_the_job_reading_packages():
    """Vercel installs only what pyproject.toml lists."""
    code = ("import sys, web.app; "
            "print([m for m in ('requests', 'firecrawl', 'apscheduler', 'psycopg') if m in sys.modules])")
    done = subprocess.run([sys.executable, "-c", code], cwd=PROJECT_ROOT, capture_output=True, text=True)
    assert done.stdout.strip() == "[]", done.stderr


def test_every_file_the_page_asks_for_exists():
    pages = "".join(p.read_text(encoding="utf-8") for p in (PROJECT_ROOT / "web/templates").glob("*.html"))
    styles = "".join(p.read_text(encoding="utf-8") for p in (PROJECT_ROOT / "web/static").glob("*.css"))
    files = re.findall(r'"/static/([\w./-]+)', pages) + re.findall(r"url\(([\w./-]+)\)", styles)
    assert {"site.css", "portal.css", "site.js", "portal.js", "early.js", "icon.svg", "fonts/archivo.woff2",
            "skyline-morning.svg", "skyline-evening.svg", "clouds.svg", "icon-180.png"} <= set(files)
    assert [f for f in files if not (Path(PROJECT_ROOT) / "web/static" / f).exists()] == []
