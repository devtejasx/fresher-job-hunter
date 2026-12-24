"""Accounts: create one, log in, stay logged in, log out, delete it."""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import date
from typing import Any

from accounts.database import Connection, Database, moment
from accounts.security import (
    code_fingerprint,
    fingerprint,
    new_recovery_code,
    new_token,
    password_matches,
)

SESSION_DAYS = 30             # logged out after this long without a visit
MAX_SESSIONS = 20             # per person; the oldest ones end
MAX_NAME = 80
MAX_EMAIL = 254

_EMAIL = re.compile(r"[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[a-z]{2,}", re.I)
# We cannot send a test email, so catch the usual slips before they lock someone out.
_SLIPS = {
    "gmial.com": "gmail.com", "gmal.com": "gmail.com", "gmai.com": "gmail.com", "gamil.com": "gmail.com",
    "gnail.com": "gmail.com", "gmail.co": "gmail.com", "gmail.con": "gmail.com", "gmail.cm": "gmail.com",
    "gmail.om": "gmail.com", "gmaill.com": "gmail.com", "gmail.in": "gmail.com",
    "yaho.com": "yahoo.com", "yahoo.con": "yahoo.com", "hotmial.com": "hotmail.com",
    "hotmail.con": "hotmail.com", "outlok.com": "outlook.com", "outlook.con": "outlook.com",
}


@dataclass(frozen=True)
class User:
    id: str
    email: str
    name: str
    created_at: str

    @property
    def first_name(self) -> str:
        return self.name.split()[0]

    @property
    def initials(self) -> str:
        words = self.name.split()
        return (words[0][0] + (words[-1][0] if len(words) > 1 else "")).upper()


@dataclass(frozen=True)
class Session:
    """Who is visiting, from one database read."""

    user: User
    details: str | None               # the saved profile, still as JSON
    token: str                        # the hash, to recognise this browser
    since: date | None                # the visit before today, to mark new openings


@dataclass(frozen=True)
class Device:
    token: str
    name: str
    seen_at: str
    here: bool                        # is it the browser asking?


# ----------------------------------------------------------- the account

def read_email(text: str) -> str:
    """The address without spaces around it.

    Raises:
        ValueError: with a message for the visitor.
    """
    email = text.strip()
    if len(email) > MAX_EMAIL or not _EMAIL.fullmatch(email):
        raise ValueError("Write your full email address, like name@example.com.")
    name, _, domain = email.rpartition("@")
    if domain.casefold() in _SLIPS:
        raise ValueError(f"Did you mean {name}@{_SLIPS[domain.casefold()]}?")
    return email


def _user(row: dict[str, Any]) -> User:
    return User(row["id"], row["email"], row["name"], row["created_at"])


def create_user(db: Connection, name: str, email: str, password_hash: str) -> tuple[User, str] | None:
    """The new account and its recovery code, or None if the address is taken."""
    code = new_recovery_code()
    user = User(secrets.token_hex(8), email, name, moment())
    added = db.run(
        """INSERT INTO users (id, email, email_key, name, password, recovery, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (email_key) DO NOTHING""",
        user.id, email, email.casefold(), name, password_hash, code_fingerprint(code), user.created_at)
    return (user, code) if added else None


def check_login(database: Database, email: str, password: str) -> User | None:
    """The account, if the password is right. Takes just as long if there is none."""
    with database.open() as db:
        row = db.one("SELECT * FROM users WHERE email_key = ?", email.strip().casefold())
    if not password_matches(password, row["password"] if row else None):
        return None
    return _user(row) if row else None


def set_name(db: Connection, user_id: str, name: str) -> None:
    db.run("UPDATE users SET name = ? WHERE id = ?", name, user_id)


def set_email(db: Connection, user_id: str, email: str) -> bool:
    """False if another account uses this address."""
    taken = db.one("SELECT id FROM users WHERE email_key = ? AND id <> ?", email.casefold(), user_id)
    if taken:
        return False
    db.run("UPDATE users SET email = ?, email_key = ? WHERE id = ?", email, email.casefold(), user_id)
    return True


def set_password(db: Connection, user_id: str, password_hash: str) -> None:
    db.run("UPDATE users SET password = ? WHERE id = ?", password_hash, user_id)


def renew_recovery_code(db: Connection, user_id: str) -> str:
    code = new_recovery_code()
    db.run("UPDATE users SET recovery = ? WHERE id = ?", code_fingerprint(code), user_id)
    return code


def reset_password(db: Connection, email: str, code: str, password_hash: str) -> tuple[User, str] | None:
    """Set a new password with the recovery code.

    The code works once: the answer holds the next one. Every browser that was
    logged in is logged out. None means the address or the code is wrong.
    """
    row = db.one("SELECT * FROM users WHERE email_key = ? AND recovery = ?",
                 email.strip().casefold(), code_fingerprint(code))
    if row is None:
        return None
    set_password(db, row["id"], password_hash)
    db.run("DELETE FROM sessions WHERE user_id = ?", row["id"])
    return _user(row), renew_recovery_code(db, row["id"])


def delete_user(db: Connection, user_id: str) -> None:
    """The account and everything that belongs to it (ON DELETE CASCADE)."""
    db.run("DELETE FROM users WHERE id = ?", user_id)


# ------------------------------------------------------- staying logged in

def start_session(db: Connection, user_id: str, device: str) -> str:
    """Log in one browser. Returns the key for its cookie."""
    token = new_token()
    db.run("DELETE FROM sessions WHERE expires_at < ?", moment())
    db.run("INSERT INTO sessions (token, user_id, device, created_at, seen_at, expires_at) VALUES (?, ?, ?, ?, ?, ?)",
           fingerprint(token), user_id, device, moment(), moment(), moment(days=SESSION_DAYS))
    db.run("""DELETE FROM sessions WHERE user_id = ? AND token NOT IN
                (SELECT token FROM sessions WHERE user_id = ? ORDER BY seen_at DESC, created_at DESC LIMIT ?)""",
           user_id, user_id, MAX_SESSIONS)
    return token


def find_session(db: Connection, token: str, today: date) -> Session | None:
    """Who this cookie belongs to, or None if it is unknown or too old."""
    row = db.one(
        """SELECT u.id, u.email, u.name, u.created_at, u.visited_on, u.visited_before,
                  s.token, s.seen_at, p.details
           FROM sessions s JOIN users u ON u.id = s.user_id LEFT JOIN profiles p ON p.user_id = u.id
           WHERE s.token = ? AND s.expires_at > ?""", fingerprint(token), moment())
    if row is None:
        return None
    if row["seen_at"] < moment(minutes=-60):      # not on every click
        db.run("UPDATE sessions SET seen_at = ?, expires_at = ? WHERE token = ?",
               moment(), moment(days=SESSION_DAYS), row["token"])
    before = row["visited_before"]
    if row["visited_on"] != today.isoformat():
        before = row["visited_on"]
        db.run("UPDATE users SET visited_before = visited_on, visited_on = ? WHERE id = ?",
               today.isoformat(), row["id"])
    return Session(_user(row), row["details"], row["token"], date.fromisoformat(before) if before else None)


def end_session(db: Connection, token: str) -> None:
    db.run("DELETE FROM sessions WHERE token = ?", fingerprint(token))


def end_other_sessions(db: Connection, user_id: str, keep: str) -> int:
    """Log out everywhere except in the browser with this session."""
    return db.run("DELETE FROM sessions WHERE user_id = ? AND token <> ?", user_id, keep)


def devices(db: Connection, user_id: str, here: str) -> list[Device]:
    rows = db.all("SELECT * FROM sessions WHERE user_id = ? AND expires_at > ? ORDER BY seen_at DESC, created_at DESC",
                  user_id, moment())
    found = [Device(row["token"], row["device"], row["seen_at"], row["token"] == here) for row in rows]
    return sorted(found, key=lambda device: not device.here)


_BROWSERS = (("Edg", "Edge"), ("OPR", "Opera"), ("SamsungBrowser", "Samsung Internet"), ("Firefox", "Firefox"),
             ("FxiOS", "Firefox"), ("CriOS", "Chrome"), ("Chrome", "Chrome"), ("Safari", "Safari"))
_SYSTEMS = (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"),
            ("Mac OS X", "Mac"), ("CrOS", "Chromebook"), ("Linux", "Linux"))


def device_name(user_agent: str) -> str:
    """"Chrome on Windows", so people recognise their own devices."""
    browser = next((name for word, name in _BROWSERS if word in user_agent), "A browser")
    system = next((name for word, name in _SYSTEMS if word in user_agent), "")
    return f"{browser} on {system}" if system else browser
