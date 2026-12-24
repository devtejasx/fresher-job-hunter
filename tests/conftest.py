"""Rules for every test."""

import os
import tempfile
from pathlib import Path

# No test may ever touch real accounts: not the file on this computer, and not
# an online database whose address happens to be in .env. This runs before any
# test imports the website.
for name in ("DATABASE_URL", "POSTGRES_URL", "VERCEL"):
    os.environ.pop(name, None)

import accounts.database  # noqa: E402
import accounts.security  # noqa: E402

accounts.database.LOCAL_FILE = Path(tempfile.mkdtemp(prefix="fjh-tests-")) / "accounts.db"
# Hashing is slow on purpose. Tests make hundreds of hashes, so they use a quick one.
REAL_COST = accounts.security.COST
accounts.security.COST = (2 ** 4, 8, 1)

import secrets  # noqa: E402

import pytest  # noqa: E402

from accounts.database import Database  # noqa: E402

# The accounts tests always run on SQLite. Give them an empty Postgres as well,
# and they run a second time on that (GitHub does, see .github/workflows/tests.yml):
#     $env:TEST_DATABASE_URL = "postgresql://user@localhost:5432/name"
POSTGRES = os.getenv("TEST_DATABASE_URL", "")


@pytest.fixture(params=["sqlite", *(["postgres"] if POSTGRES else [])])
def database(request, tmp_path):
    """An empty accounts database, once per kind."""
    if request.param == "sqlite":
        yield Database(tmp_path / "accounts.db")
        return
    import psycopg

    corner = f"test_{secrets.token_hex(6)}"        # every test gets its own corner
    with psycopg.connect(POSTGRES, autocommit=True) as db:
        db.execute(f"CREATE SCHEMA {corner}")
        try:
            yield Database(f"{POSTGRES}{'&' if '?' in POSTGRES else '?'}options=-csearch_path%3D{corner}")
        finally:
            db.execute(f"DROP SCHEMA {corner} CASCADE")
