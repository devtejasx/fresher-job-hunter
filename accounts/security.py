"""Passwords, recovery codes and random keys. Only Python's own library is used.

A password is never stored. ``scrypt`` turns it into a hash that cannot be
turned back, and is slow on purpose: checking one password takes a quarter of a
second, so trying millions of them takes years.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import unicodedata
from functools import lru_cache

COST = (2 ** 15, 8, 3)            # scrypt's n, r and p, as OWASP recommends
MIN_PASSWORD = 8
MAX_PASSWORD = 128
# No 0, O, 1 or I: people copy these codes by hand.
_CODE_LETTERS = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"

# What is left of "Password@123" or "qwerty1234" without digits and signs.
_FIRST_GUESSES = frozenset("""
    password passw pass passwd passcode qwerty qwertyuiop qwertyui asdf asdfgh asdfghjkl zxcvbnm qazwsx
    abc abcd abcde abcdef abcdefgh abcdefghi admin administrator welcome letmein login user guest test testing
    demo root master hello hellothere iloveyou loveyou love lovely sunshine princess monkey dragon football
    cricket india indian bharat mumbai delhi bangalore bengaluru hyderabad chennai pune krishna ganesh ganesha
    sairam jaihind shiva mahadev computer google facebook instagram linkedin naukri fresher student college
    changeme secret superman batman friends family happy smile angel jesus samsung iphone android winter
    summer monsoon january december monday
""".split())


def _key(password: str, salt: bytes, cost: tuple[int, int, int]) -> bytes:
    n, r, p = cost
    # NFKC: the same password typed on a phone and a laptop gives the same bytes.
    text = unicodedata.normalize("NFKC", password).encode()
    return hashlib.scrypt(text, salt=salt, n=n, r=r, p=p, maxmem=256 * r * n, dklen=32)


def hash_password(password: str) -> str:
    """What we store, e.g. ``scrypt$32768$8$3$<salt>$<hash>``."""
    salt = secrets.token_bytes(16)
    parts = [base64.b64encode(raw).decode() for raw in (salt, _key(password, salt, COST))]
    return "$".join(["scrypt", *map(str, COST), *parts])


def password_matches(password: str, stored: str | None) -> bool:
    """Is this the password behind ``stored``?

    With ``None`` (no such account) the same work is done before answering
    False, so nobody can find out by timing which addresses have an account.
    """
    _, n, r, p, salt, wanted = (stored or _nobody()).split("$")
    found = _key(password[:MAX_PASSWORD + 1], base64.b64decode(salt), (int(n), int(r), int(p)))
    return hmac.compare_digest(found, base64.b64decode(wanted)) and stored is not None


@lru_cache(maxsize=1)
def _nobody() -> str:
    return hash_password(secrets.token_urlsafe(16))


def password_problem(password: str, *personal: str) -> str | None:
    """Why this password should not be used, or None if it is fine.

    ``personal`` is the name and email address: the first things anyone tries.
    """
    if len(password) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters."
    if len(password) > MAX_PASSWORD:
        return f"Use at most {MAX_PASSWORD} characters."
    letters = re.sub(r"[^a-z]", "", password.casefold())
    if not letters and password.isascii():
        return "Add some letters. Birthdays and phone numbers are easy to guess."
    own = {re.sub(r"[^a-z]", "", part) for text in personal
           for part in (text.casefold(), text.casefold().split("@")[0], *text.casefold().split())}
    if len(set(password)) < 4 or letters in _FIRST_GUESSES or letters in own - {""}:
        return "This one is easy to guess. Three or four random words work well."
    return None


def new_token() -> str:
    """A random key for a cookie. Nobody can guess 256 random bits."""
    return secrets.token_urlsafe(32)


def new_recovery_code() -> str:
    """Like ``K7QF-2M9T-XH4R-8WPD``: 80 random bits, easy to write down."""
    letters = "".join(secrets.choice(_CODE_LETTERS) for _ in range(16))
    return "-".join(letters[at: at + 4] for at in range(0, 16, 4))


def fingerprint(text: str) -> str:
    """A hash for random keys and codes. They cannot be guessed, so unlike a
    password they do not need a slow one."""
    return hashlib.sha256(text.encode()).hexdigest()


def code_fingerprint(code: str) -> str:
    """The same for "k7qf 2m9t..." as for "K7QF-2M9T-..."."""
    return fingerprint(re.sub(r"[^A-Z0-9]", "", code.upper()))
