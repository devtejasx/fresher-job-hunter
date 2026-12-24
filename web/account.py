"""Sign up, log in, log out, forgotten passwords, and the settings page."""

from __future__ import annotations

import json
import logging
from urllib.parse import parse_qsl, urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response

from accounts import lists
from accounts.database import Connection, Database, DatabaseDown
from accounts.limits import count_try, forget_old_tries, forget_tries
from accounts.profile import FullProfile, save_profile
from accounts.security import fingerprint, hash_password, password_problem
from accounts.users import (
    MAX_NAME,
    check_login,
    create_user,
    delete_user,
    device_name,
    devices,
    end_other_sessions,
    end_session,
    read_email,
    renew_recovery_code,
    reset_password,
    set_email,
    set_name,
    set_password,
    start_session,
)
from utils.clock import today_in_india
from web import pages
from web.form import FormValues, read_form
from web.pages import Posted, Visitor, current_visitor, go, member, posted, render, safe_path

logger = logging.getLogger(__name__)
router = APIRouter()

# How many tries, in how many minutes. A whole college can share one address,
# so the limits per address are generous.
LOGIN_TRIES = (10, 15)              # one account from one address
ADDRESS_TRIES = (100, 15)           # any accounts from one address
ACCOUNT_TRIES = (100, 60)           # one account from anywhere
SIGNUPS = (60, 60)                  # new accounts from one address

WAIT = "Too many tries. Please wait 15 minutes and try again."
WRONG_LOGIN = "That email and password do not belong together."
WRONG_CODE = "That email and recovery code do not belong together."
WRONG_PASSWORD = "That is not your current password."


def database() -> Database:
    """The accounts database, for pages that cannot work without it."""
    if pages.accounts is None:
        raise DatabaseDown("not set up")
    return pages.accounts


def _too_many(request: Request, email: str) -> bool:
    """Count one try to get into an account. True = no more for now."""
    account = fingerprint(email.strip().casefold())[:32]
    address = fingerprint(pages.client_address(request))[:32]
    counts = ((f"login:{account}:{address}", LOGIN_TRIES), (f"address:{address}", ADDRESS_TRIES),
              (f"account:{account}", ACCOUNT_TRIES))
    with database().open() as db:
        return any([count_try(db, key, minutes) > most for key, (most, minutes) in counts])


def _tries_worked(db: Connection, request: Request, email: str) -> None:
    account = fingerprint(email.strip().casefold())[:32]
    address = fingerprint(pages.client_address(request))[:32]
    forget_tries(db, f"login:{account}:{address}")


def _read_name(text: str) -> str:
    return " ".join(text.split())[:MAX_NAME]


# ------------------------------------------------------------- signing up

def answers_as_text(values: FormValues) -> str:
    """The answers of the quick check, so a new profile starts with them."""
    pairs = [(name, getattr(values, name)) for name in ("grad_year", "cgpa", "years") if getattr(values, name)]
    pairs += [(name, value) for name in ("kinds", "roles", "skills", "cities") for value in getattr(values, name)]
    return urlencode(pairs + ([("remote", "yes")] if values.remote else []))


def profile_from(answers: str) -> FullProfile | None:
    values = read_form(parse_qsl(answers, max_num_fields=400), today_in_india())
    if values.profile is None or not values.answered:
        return None
    return FullProfile(**values.profile.model_dump(include=set(FullProfile.model_fields)))


@router.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request, save: str = "", visitor: Visitor | None = Depends(current_visitor)) -> Response:
    if visitor:
        return go("/")
    database()
    return render(request, "signup.html", errors={}, name="", email="", answers="", save=save)


@router.post("/start", response_class=HTMLResponse)
def signup_with_answers(request: Request, form: Posted = Depends(posted),
                        visitor: Visitor | None = Depends(current_visitor)) -> Response:
    """The button under the quick check: "Create a profile with these answers"."""
    if visitor:
        return go("/")
    database()
    values = read_form(form.pairs, today_in_india())
    return render(request, "signup.html", errors={}, name="", email="", answers=answers_as_text(values), save="")


@router.post("/signup", response_class=HTMLResponse)
def signup(request: Request, form: Posted = Depends(posted),
           visitor: Visitor | None = Depends(current_visitor)) -> Response:
    if visitor:                                      # they pressed "reload" on the next page
        return go("/profile")
    name, email, password = _read_name(form.get("name")), form.get("email"), form.raw("password")
    errors = {}
    if not name:
        errors["name"] = "Write your name."
    try:
        email = read_email(email)
    except ValueError as exc:
        errors["email"] = str(exc)
    if problem := password_problem(password, name, email):
        errors["password"] = problem
    if not errors:
        with database().open() as db:
            most, minutes = SIGNUPS
            if count_try(db, f"signup:{fingerprint(pages.client_address(request))[:32]}", minutes) > most:
                errors["form"] = "Too many new accounts from your network. Please try again in an hour."
    if not errors:
        hashed = hash_password(password)             # slow, so not while the database waits
        with database().open() as db:
            created = create_user(db, name, email, hashed)
            if created is None:
                errors["email"] = "This address already has an account. Log in instead."
            else:
                user, code = created
                if profile := profile_from(form.raw("answers")):
                    save_profile(db, user.id, profile)
                saved = _save_waiting_job(db, user.id, form.get("save"))
                token = start_session(db, user.id, device_name(request.headers.get("user-agent", "")))
    if errors:
        return render(request, "signup.html", status=422, errors=errors, name=name, email=email,
                      answers=form.raw("answers"), save=form.get("save"))
    response = render(request, "recovery.html", Visitor(user, FullProfile(), ""), code=code, email=user.email,
                      first=True, saved=saved)
    pages.remember_login(response, token)
    return response


def _save_waiting_job(db: Connection, user_id: str, job_id: str) -> str | None:
    """They pressed "Save" before they had an account. Returns the title."""
    job = pages.store.current().by_id.get(job_id)
    return job.title if job and lists.track(db, user_id, job) else None


# ------------------------------------------------------- logging in and out

@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "", save: str = "",
               visitor: Visitor | None = Depends(current_visitor)) -> Response:
    if visitor:
        return go(safe_path(next))
    database()
    return render(request, "login.html", error=None, email="", next=safe_path(next), save=save)


@router.post("/login", response_class=HTMLResponse)
def login(request: Request, form: Posted = Depends(posted)) -> Response:
    email, target, save = form.get("email"), safe_path(form.get("next")), form.get("save")
    error, user = None, None
    if _too_many(request, email):
        error = WAIT
    else:
        user = check_login(database(), email, form.raw("password"))
    if user is None:
        return render(request, "login.html", status=429 if error else 422, error=error or WRONG_LOGIN,
                      email=email, next=target, save=save)
    with database().open() as db:
        _tries_worked(db, request, email)
        forget_old_tries(db)
        saved = _save_waiting_job(db, user.id, save)
        # The browser may still be logged in with another account.
        if old := request.cookies.get(pages.SESSION_COOKIE):
            end_session(db, old)
        token = start_session(db, user.id, device_name(request.headers.get("user-agent", "")))
    response = go(f"/jobs/{save}", "job-saved") if saved else go(target, "welcome-back")
    pages.remember_login(response, token)
    return response


@router.post("/logout")
def logout(request: Request) -> Response:
    token = request.cookies.get(pages.SESSION_COOKIE)
    if token and pages.accounts is not None:
        with pages.accounts.open() as db:
            end_session(db, token)
    response = go("/", "bye")
    pages.forget_login(response)
    return response


# ------------------------------------------------------ forgotten password

@router.get("/forgot", response_class=HTMLResponse)
def forgot_page(request: Request, visitor: Visitor | None = Depends(current_visitor)) -> Response:
    if visitor:
        return go("/settings")
    database()
    return render(request, "forgot.html", errors={}, email="", code="")


@router.post("/forgot", response_class=HTMLResponse)
def forgot(request: Request, form: Posted = Depends(posted)) -> Response:
    email, code, password = form.get("email"), form.get("code"), form.raw("password")
    errors, done = {}, None
    if problem := password_problem(password, email):
        errors["password"] = problem
    elif _too_many(request, email):
        errors["form"] = WAIT
    else:
        hashed = hash_password(password)
        with database().open() as db:
            done = reset_password(db, email, code, hashed)
            if done is None:
                errors["form"] = WRONG_CODE
            else:
                user, new_code = done
                _tries_worked(db, request, email)
                token = start_session(db, user.id, device_name(request.headers.get("user-agent", "")))
    if done is None:
        return render(request, "forgot.html", status=422, errors=errors, email=email, code=code)
    response = render(request, "recovery.html", Visitor(user, FullProfile(), ""), code=new_code, email=user.email,
                      first=False, saved=None)
    pages.remember_login(response, token)
    return response


# --------------------------------------------------------------- settings

def _settings(request: Request, me: Visitor, status: int = 200, **context: object) -> Response:
    with database().open() as db:
        found = devices(db, me.user.id, me.session)
    return render(request, "settings.html", me, status=status,
                  **{"errors": {}, "email": me.user.email, "devices": found, "day_of": lists.day_of, **context})


def _is_me(request: Request, me: Visitor, password: str) -> str | None:
    """Ask for the password again before anything important. Returns what is wrong."""
    if _too_many(request, me.user.email):
        return WAIT
    if check_login(database(), me.user.email, password) is None:
        return WRONG_PASSWORD
    with database().open() as db:
        _tries_worked(db, request, me.user.email)
    return None


@router.get("/settings", response_class=HTMLResponse)
def settings(request: Request, me: Visitor = Depends(member)) -> Response:
    return _settings(request, me)


@router.post("/settings/name", response_class=HTMLResponse)
def change_name(request: Request, form: Posted = Depends(posted), me: Visitor = Depends(member)) -> Response:
    name = _read_name(form.get("name"))
    if not name:
        return _settings(request, me, 422, errors={"name": "Write your name."})
    with database().open() as db:
        set_name(db, me.user.id, name)
    return go("/settings", "saved")


@router.post("/settings/email", response_class=HTMLResponse)
def change_email(request: Request, form: Posted = Depends(posted), me: Visitor = Depends(member)) -> Response:
    typed = form.get("email")
    try:
        email = read_email(typed)
    except ValueError as exc:
        return _settings(request, me, 422, errors={"email": str(exc)}, email=typed)
    if problem := _is_me(request, me, form.raw("password")):
        return _settings(request, me, 422, errors={"email-password": problem}, email=typed)
    with database().open() as db:
        changed = set_email(db, me.user.id, email)
    if not changed:
        return _settings(request, me, 422, errors={"email": "Another account uses this address."}, email=typed)
    return go("/settings", "email")


@router.post("/settings/password", response_class=HTMLResponse)
def change_password(request: Request, form: Posted = Depends(posted), me: Visitor = Depends(member)) -> Response:
    new = form.raw("new_password")
    if problem := password_problem(new, me.user.name, me.user.email):
        return _settings(request, me, 422, errors={"new-password": problem})
    if problem := _is_me(request, me, form.raw("password")):
        return _settings(request, me, 422, errors={"password": problem})
    hashed = hash_password(new)
    with database().open() as db:
        set_password(db, me.user.id, hashed)
        end_other_sessions(db, me.user.id, me.session)
    return go("/settings", "password")


@router.post("/settings/recovery", response_class=HTMLResponse)
def new_code(request: Request, form: Posted = Depends(posted), me: Visitor = Depends(member)) -> Response:
    if problem := _is_me(request, me, form.raw("password")):
        return _settings(request, me, 422, errors={"recovery": problem})
    with database().open() as db:
        code = renew_recovery_code(db, me.user.id)
    return render(request, "recovery.html", me, code=code, email=me.user.email, first=False, saved=None,
                  onward="/settings")


@router.post("/settings/devices")
def logout_elsewhere(me: Visitor = Depends(member)) -> Response:
    with database().open() as db:
        end_other_sessions(db, me.user.id, me.session)
    return go("/settings", "devices")


@router.get("/settings/data")
def my_data(me: Visitor = Depends(member)) -> Response:
    """Everything we keep about this person, as a file."""
    with database().open() as db:
        data = lists.everything_about(db, me.user.id)
    return Response(json.dumps(data, indent=2, ensure_ascii=False), media_type="application/json", headers={
        "Content-Disposition": 'attachment; filename="my-fresher-job-hunter-data.json"',
        "Cache-Control": "no-store"})


@router.post("/settings/delete", response_class=HTMLResponse)
def delete_account(request: Request, form: Posted = Depends(posted), me: Visitor = Depends(member)) -> Response:
    if problem := _is_me(request, me, form.raw("password")):
        return _settings(request, me, 422, errors={"delete": problem})
    with database().open() as db:
        delete_user(db, me.user.id)
    response = go("/", "deleted")
    pages.forget_login(response)
    return response
