"""Accounts without the website: passwords, logging in, limits, what is stored."""

import hashlib
import threading
from datetime import date, timedelta

import pytest

from accounts import lists, security
from accounts.database import CHANGES, Database, DatabaseDown, find_database, moment
from accounts.limits import count_try, forget_old_tries, forget_tries
from accounts.profile import (
    FullProfile,
    Project,
    missing,
    percent_complete,
    read_profile,
    ready_to_paste,
    save_profile,
)
from accounts.security import (
    code_fingerprint,
    fingerprint,
    hash_password,
    new_recovery_code,
    password_matches,
    password_problem,
)
from accounts.users import (
    MAX_SESSIONS,
    check_login,
    create_user,
    delete_user,
    device_name,
    devices,
    end_other_sessions,
    end_session,
    find_session,
    read_email,
    renew_recovery_code,
    reset_password,
    set_email,
    start_session,
)
from tests.conftest import REAL_COST
from tests.test_matching import opening

TODAY = date(2026, 12, 24)
PASSWORD = "mango tree river"


def add(database: Database, email: str = "asha@example.com", name: str = "Asha Rao"):
    with database.open() as db:
        return create_user(db, name, email, hash_password(PASSWORD))


# ---- passwords ------------------------------------------------------------------------

def test_a_password_is_stored_as_a_slow_salted_hash(monkeypatch):
    monkeypatch.setattr(security, "COST", REAL_COST)
    stored = hash_password(PASSWORD)
    assert stored.startswith("scrypt$32768$8$3$") and PASSWORD not in stored
    assert stored != hash_password(PASSWORD)                    # the same password never looks the same
    assert password_matches(PASSWORD, stored) and not password_matches(PASSWORD + "!", stored)


def test_no_account_takes_the_same_work_as_a_wrong_password(monkeypatch):
    password_matches("x", None)
    rounds = []
    real = hashlib.scrypt
    monkeypatch.setattr(security.hashlib, "scrypt", lambda *a, **k: rounds.append(k["n"]) or real(*a, **k))
    assert not password_matches("wrong", hash_password(PASSWORD))
    assert not password_matches("wrong", None)
    assert len(rounds) == 3 and len(set(rounds)) == 1           # hash, check, check


def test_a_password_typed_on_another_keyboard_still_works():
    assert password_matches("cafe\u0301 mango", hash_password("caf\u00e9 mango"))


@pytest.mark.parametrize("password, problem", [
    ("short", "at least 8"), ("x" * 129, "at most"), ("9876543210", "letters"), ("15-08-2003", "letters"),
    ("Password@123", "easy to guess"), ("qwerty12345", "easy to guess"), ("India@2026", "easy to guess"),
    ("aaaaaaaa1", "easy to guess"), ("Asha@12345", "easy to guess"), ("asha.rao99", "easy to guess"),
    ("mango tree river", None), ("Kaveri#Express7", None), ("मेरा पासवर्ड है", None),
])
def test_which_passwords_are_refused(password, problem):
    found = password_problem(password, "Asha Rao", "asha.rao@example.com")
    assert (problem in found) if problem else found is None


def test_recovery_codes():
    codes = {new_recovery_code() for _ in range(200)}
    assert len(codes) == 200 and not any(set("01IO") & set(code) for code in codes)
    assert code_fingerprint("K7QF-2M9T-XH4R-8WPD") == code_fingerprint(" k7qf2m9t xh4r 8wpd ")


# ---- accounts and logging in ------------------------------------------------------------

def test_one_account_per_address_whatever_the_capitals(database):
    user, code = add(database, "Asha@Example.com")
    assert add(database, "asha@example.COM") is None
    assert check_login(database, " ASHA@example.com ", PASSWORD) == user
    assert check_login(database, "asha@example.com", "wrong") is None
    assert check_login(database, "nobody@example.com", PASSWORD) is None
    with database.open() as db:
        row = db.one("SELECT * FROM users")
    assert PASSWORD not in str(row) and code not in str(row)    # neither can be read back


@pytest.mark.parametrize("text, fine", [
    ("asha@example.com", True), ("  a.b+jobs@mail.example.in ", True), ("asha", False), ("asha@example", False),
    ("a b@example.com", False), ("asha@example.com, b@c.com", False), ("a" * 250 + "@x.com", False), ("", False),
])
def test_email_addresses(text, fine):
    if fine:
        assert read_email(text) == text.strip()
    else:
        with pytest.raises(ValueError, match="full email address"):
            read_email(text)


def test_a_slip_in_the_address_is_caught():
    with pytest.raises(ValueError, match=r"Did you mean asha@gmail\.com\?"):
        read_email("asha@gmial.com")


def test_staying_logged_in(database):
    user, _ = add(database)
    with database.open() as db:
        token = start_session(db, user.id, "Chrome on Windows")
        assert token not in str(db.all("SELECT * FROM sessions"))      # only its hash is stored
        found = find_session(db, token, TODAY)
        assert found.user == user and found.details is None and found.since is None
        assert find_session(db, "made up", TODAY) is None
        end_session(db, token)
        assert find_session(db, token, TODAY) is None


def test_an_old_login_ends_and_a_used_one_goes_on(database):
    user, _ = add(database)
    with database.open() as db:
        token = start_session(db, user.id, "x")
        db.run("UPDATE sessions SET seen_at = ?, expires_at = ?", moment(days=-20), moment(days=10))
        assert find_session(db, token, TODAY)
        assert db.one("SELECT expires_at FROM sessions")["expires_at"] > moment(days=29)
        db.run("UPDATE sessions SET expires_at = ?", moment(minutes=-1))
        assert find_session(db, token, TODAY) is None
        start_session(db, user.id, "y")
        assert len(db.all("SELECT * FROM sessions")) == 1               # the old one is cleaned up


def test_the_visit_before_today_is_remembered(database):
    user, _ = add(database)
    with database.open() as db:
        token = start_session(db, user.id, "x")
        assert find_session(db, token, TODAY).since is None
        assert find_session(db, token, TODAY).since is None             # the same day, again
        assert find_session(db, token, TODAY + timedelta(days=3)).since == TODAY
        assert find_session(db, token, TODAY + timedelta(days=3)).since == TODAY
        assert find_session(db, token, TODAY + timedelta(days=4)).since == TODAY + timedelta(days=3)


def test_devices(database):
    user, _ = add(database)
    with database.open() as db:
        here = start_session(db, user.id, "Firefox on Linux")
        start_session(db, user.id, "Chrome on Android")
        found = devices(db, user.id, fingerprint(here))
        assert [(device.name, device.here) for device in found] == [
            ("Firefox on Linux", True), ("Chrome on Android", False)]
        assert end_other_sessions(db, user.id, fingerprint(here)) == 1
        assert find_session(db, here, TODAY)
        for _ in range(MAX_SESSIONS + 5):
            start_session(db, user.id, "x")
        assert len(devices(db, user.id, "")) == MAX_SESSIONS


def test_a_recovery_code_works_once(database):
    user, code = add(database)
    new = hash_password("another good one")
    with database.open() as db:
        token = start_session(db, user.id, "x")
        assert reset_password(db, "asha@example.com", "AAAA-BBBB-CCCC-DDDD", new) is None
        assert reset_password(db, "other@example.com", code, new) is None
        found, next_code = reset_password(db, "ASHA@example.com", code.lower(), new)
        assert found == user and next_code != code
        assert find_session(db, token, TODAY) is None                   # logged out everywhere
        assert reset_password(db, "asha@example.com", code, new) is None
        assert reset_password(db, "asha@example.com", next_code, new)
        third = renew_recovery_code(db, user.id)
        assert reset_password(db, "asha@example.com", third, new)
    assert check_login(database, "asha@example.com", "another good one")
    assert check_login(database, "asha@example.com", PASSWORD) is None


def test_changing_the_address(database):
    asha, _ = add(database)
    add(database, "ravi@example.com", "Ravi")
    with database.open() as db:
        assert not set_email(db, asha.id, "RAVI@example.com")
        assert set_email(db, asha.id, "Asha@example.com")               # only the capitals changed
        assert set_email(db, asha.id, "asha.rao@example.com")
    assert check_login(database, "asha.rao@example.com", PASSWORD)
    assert check_login(database, "asha@example.com", PASSWORD) is None


def test_deleting_an_account_removes_everything_of_it_and_nothing_else(database):
    (asha, _), (ravi, _) = add(database), add(database, "ravi@example.com", "Ravi")
    with database.open() as db:
        for user in (asha, ravi):
            start_session(db, user.id, "x")
            save_profile(db, user.id, FullProfile(college="Test College"))
            lists.track(db, user.id, opening("a"))
            lists.follow(db, user.id, "Stripe")
        delete_user(db, asha.id)
        for table in ("users", "sessions", "profiles", "tracked_jobs", "followed_companies"):
            column = "id" if table == "users" else "user_id"
            assert [row[column] for row in db.all(f"SELECT {column} FROM {table}")] == [ravi.id], table


@pytest.mark.parametrize("agent, name", [
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0 Safari/537.36",
     "Chrome on Windows"),
    ("Mozilla/5.0 (Windows NT 10.0) Chrome/143.0 Safari/537.36 Edg/143.0", "Edge on Windows"),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) Version/19.0 Mobile/15E148 Safari/604.1", "Safari on iPhone"),
    ("Mozilla/5.0 (Linux; Android 16) Chrome/143.0 Mobile Safari/537.36", "Chrome on Android"),
    ("", "A browser"),
])
def test_device_names(agent, name):
    assert device_name(agent) == name


# ---- limits ------------------------------------------------------------------------------

def test_tries_are_counted_per_key_and_time(database):
    with database.open() as db:
        assert [count_try(db, "a", 15) for _ in range(3)] == [1, 2, 3]
        assert count_try(db, "b", 15) == 1
        db.run("UPDATE attempts SET since = ? WHERE key = 'a'", moment(minutes=-16))
        assert count_try(db, "a", 15) == 1                              # the time is over: starts again
        forget_tries(db, "a")
        assert count_try(db, "a", 15) == 1
        db.run("UPDATE attempts SET since = ? WHERE key = 'b'", moment(days=-2))
        forget_old_tries(db)
        assert [row["key"] for row in db.all("SELECT key FROM attempts")] == ["a"]


def test_tries_at_the_same_moment_are_all_counted(database):
    found = []

    def one_try():
        with database.open() as db:
            found.append(count_try(db, "same", 15))

    threads = [threading.Thread(target=one_try) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(found) == list(range(1, 13))


# ---- the database --------------------------------------------------------------------------

def test_half_a_change_is_never_saved(database):
    user, _ = add(database)
    with pytest.raises(RuntimeError):
        with database.open() as db:
            lists.follow(db, user.id, "Stripe")
            raise RuntimeError("something broke")
    with database.open() as db:
        assert lists.followed(db, user.id) == set()


def test_several_servers_can_start_at_once(database):
    """They all create the tables. One does it, the others see that it is done."""
    problems = []

    def start():
        try:
            with Database(database._place).open() as db:
                assert db.one("SELECT version FROM schema_version")["version"] == len(CHANGES)
        except Exception as exc:                                        # noqa: BLE001 - shown below
            problems.append(exc)

    threads = [threading.Thread(target=start) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert problems == []
    with database.open() as db:
        assert len(db.all("SELECT version FROM schema_version")) == 1


def test_a_newer_version_adds_its_tables_and_keeps_the_people(database, monkeypatch):
    add(database)
    monkeypatch.setattr("accounts.database.CHANGES", [*CHANGES, ["ALTER TABLE users ADD COLUMN nickname TEXT"]])
    with Database(database._place).open() as db:
        row = db.one("SELECT name, nickname FROM users")
        assert row == {"name": "Asha Rao", "nickname": None}
        assert db.one("SELECT version FROM schema_version")["version"] == len(CHANGES) + 1


def test_a_database_that_does_not_answer(tmp_path):
    for place in ("postgresql://nobody:secret@127.0.0.1:1/none?connect_timeout=2", tmp_path):   # no server; a folder
        with pytest.raises(DatabaseDown) as problem:
            with Database(place).open():
                pass
        assert "secret" not in str(problem.value) and "secret" not in repr(Database(place))


def test_where_the_accounts_are(monkeypatch):
    assert find_database().is_postgres is False
    monkeypatch.setenv("VERCEL", "1")
    assert find_database() is None                                       # online without a database: no accounts
    monkeypatch.setenv("DATABASE_URL", "postgres://user:pw@host/db")
    assert find_database().is_postgres


# ---- profiles and lists -----------------------------------------------------------------------

def test_a_profile_comes_back_as_it_was_saved(database):
    user, _ = add(database)
    profile = FullProfile(grad_year=2027, cgpa=7.8, skills=("Python",), other_skills=("Tally",), remote=True,
                          projects=(Project(name="Chat", details="Sockets\nand threads"),), about="नमस्ते")
    with database.open() as db:
        save_profile(db, user.id, FullProfile(college="First version"))
        save_profile(db, user.id, profile)
        token = start_session(db, user.id, "x")
        assert read_profile(find_session(db, token, TODAY).details) == profile


def test_a_damaged_profile_keeps_what_can_be_read():
    assert read_profile('{"college": "Test College", "grad_year": "soon", "invented": 1}') == FullProfile(college="Test College")
    for broken in (None, "", "{", "[]", "3", '{"work": "x", "cgpa": []}'):
        assert read_profile(broken) == FullProfile()


def test_how_complete_a_profile_is():
    assert percent_complete(FullProfile()) == 0 and not FullProfile().can_match
    half = FullProfile(grad_year=2027, skills=("Python",))
    assert percent_complete(half) == 35 and half.can_match
    assert missing(half)[0].text == "your CGPA"
    full = FullProfile(grad_year=2027, skills=("Python",), cgpa=0, degree="BCA", college="X", roles=("backend",),
                       projects=(Project(name="Chat"),), phone="1", github="g", class10=80, class12=0)
    assert percent_complete(full) == 100 and missing(full) == []        # 0 is an answer too


def test_details_ready_to_paste():
    lines = ready_to_paste(FullProfile(cgpa=8, class12=91.4, skills=("Python", "SQL")), "Asha", "asha@example.com")
    assert lines == [("Name", "Asha"), ("Email", "asha@example.com"), ("CGPA", "8"), ("Class 12", "91.4%"),
                     ("Skills", "Python, SQL")]


def test_saved_jobs(database, monkeypatch):
    user, _ = add(database)
    one, two = opening("one", title="Backend Developer"), opening("two", company="Beta")
    with database.open() as db:
        assert lists.track(db, user.id, one) and lists.track(db, user.id, one, "applied")
        assert lists.stages(db, user.id) == {one.id: "applied"}
        assert lists.move(db, user.id, one.id, "interview", "Referred by Ravi " * 100)
        found, = lists.tracked(db, user.id)
        assert (found.title, found.stage, len(found.note)) == ("Backend Developer", "interview", lists.MAX_NOTE)
        assert not lists.move(db, user.id, "unknown", "offer", "")
        assert not lists.move(db, "somebody else", one.id, "offer", "")

        monkeypatch.setattr(lists, "MAX_TRACKED", 1)
        assert not lists.track(db, user.id, two)                         # full
        assert lists.track(db, user.id, one, "offer")                    # but what is there can still move
        lists.untrack(db, user.id, one.id)
        assert lists.tracked(db, user.id) == []


def test_everything_we_know_can_be_downloaded(database):
    user, code = add(database)
    with database.open() as db:
        start_session(db, user.id, "Chrome on Windows")
        save_profile(db, user.id, FullProfile(college="Test College"))
        lists.track(db, user.id, opening("a", title="Backend Developer"))
        lists.follow(db, user.id, "Stripe")
        lists.follow(db, user.id, "Stripe")
        data = lists.everything_about(db, user.id)
    assert data["account"]["email"] == "asha@example.com" and data["profile"]["college"] == "Test College"
    assert data["saved_and_applied"][0]["title"] == "Backend Developer"
    assert data["followed_companies"] == ["Stripe"] and data["logged_in_on"][0]["device"] == "Chrome on Windows"
    assert "scrypt" not in str(data) and code_fingerprint(code) not in str(data)
