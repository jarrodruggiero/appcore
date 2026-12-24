"""Output encoding, input validation and response headers.

That nothing from a page ends up inside a script is one of the guards, which
read the templates themselves; that markup comes back escaped, one of the walks.
"""

from __future__ import annotations

import re

import factories as fac
import pytest
from factories import make_login, session_csrf
from sqlalchemy import select

from appcore.shell.tables import t

# --------------------------------------------------------------------------- #
# Response headers
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("header,expected", [
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "same-origin"),
])
def test_every_response_carries_the_hardening_headers(client, session_factory,
                                                      header, expected):
    make_login(client, session_factory)

    assert client.get("/", headers={"accept": "text/html"}).headers[header] == expected


def _cookie(response, name: str) -> dict:
    """One Set-Cookie header, as {attribute (lower case): value}."""
    for header in response.headers.get_list("set-cookie"):
        first, *attrs = [part.strip() for part in header.split(";")]
        if first.startswith(name + "="):
            return {a.split("=", 1)[0].lower(): (a.split("=", 1)[1] if "=" in a else True)
                    for a in attrs}
    raise AssertionError(f"no {name} cookie set")


@pytest.mark.parametrize("secure", [False, True])
def test_the_session_cookie_cannot_be_read_by_a_script(client, session_factory, main_module,
                                                       monkeypatch, secure):
    """HttpOnly is what keeps a script that slips past the escaping from
    reading the session; nothing checked it. Secure follows the setting."""
    from factories import PASSWORD, pre_auth_csrf
    from fastapi.testclient import TestClient

    from appcore.shell.auth import hash_password

    monkeypatch.setattr(main_module.settings.auth, "cookie_secure", secure)
    with session_factory() as s:
        fac.make_user(s, "user@example.test", password_hash=hash_password(PASSWORD))
        s.commit()
    # A secure cookie is set only over HTTPS (stocktake decisions.md #55); `client` has
    # already pointed the app at this test's database.
    browser = TestClient(main_module.app, base_url="https://testserver") if secure else client
    resp = browser.post("/login", follow_redirects=False, headers={"accept": "text/html"},
                        data={"email": "user@example.test", "password": PASSWORD,
                              "_csrf": pre_auth_csrf(browser)})

    cookie = _cookie(resp, main_module.settings.auth.cookie_name)
    assert cookie.get("httponly") is True
    assert cookie.get("samesite", "").lower() == "lax"
    assert cookie.get("path") == "/"
    assert int(cookie["max-age"]) == main_module.settings.auth.session_ttl_days * 86400
    assert (cookie.get("secure") is True) is secure


def test_the_headers_are_on_unauthenticated_responses_too(client):
    """The login page is the one an attacker reaches first."""
    assert client.get("/login", headers={"accept": "text/html"}
                      ).headers["X-Frame-Options"] == "DENY"


def test_the_content_security_policy_locks_down_the_dangerous_directives(client,
                                                                        session_factory):
    make_login(client, session_factory)

    policy = client.get("/", headers={"accept": "text/html"}).headers[
        "Content-Security-Policy"]

    # Nothing may frame this app, no injected form may post elsewhere, and no
    # injected <base> may re-point every relative URL.
    assert "frame-ancestors 'none'" in policy
    assert "form-action 'self'" in policy
    assert "base-uri 'self'" in policy
    assert "default-src 'self'" in policy


def test_the_policy_is_honest_about_inline_scripts(client, session_factory):
    """Recorded, not hidden: the templates still carry inline handlers, so the
    policy cannot be the XSS backstop it superficially resembles. If someone
    extracts those fragments, this test is the reminder to tighten it."""
    make_login(client, session_factory)

    policy = client.get("/", headers={"accept": "text/html"}).headers[
        "Content-Security-Policy"]

    assert "script-src 'self' 'unsafe-inline'" in policy


# --------------------------------------------------------------------------- #
# Secrets out of URLs
# --------------------------------------------------------------------------- #

def test_a_new_accounts_password_never_appears_in_a_url(client, session_factory):
    """A query string is written to the access log, the browser history and
    every proxy in between, so a temporary password must not travel in one."""
    make_login(client, session_factory, admin=True)

    resp = client.post("/admin/accounts/add",
                       data={"name": "New Person", "email": "new@example.test",
                             "password": "temporary-secret-1", "is_admin": "",
                             "_csrf": session_csrf(session_factory)},
                       headers={"accept": "text/html"}, follow_redirects=False)

    assert resp.status_code == 200          # rendered, not redirected
    assert "temporary-secret-1" in resp.text  # …and shown exactly once, in the body
    assert "password=" not in str(resp.url)
    assert "location" not in resp.headers


def test_a_reset_password_never_appears_in_a_url(client, session_factory):

    make_login(client, session_factory, admin=True)
    with session_factory() as s:
        other = fac.make_user(s, "other@example.test")
        s.commit()
        other_id = other.id

    resp = client.post(f"/admin/accounts/{other_id}/reset",
                       data={"password": "temporary-secret-2",
                             "_csrf": session_csrf(session_factory)},
                       headers={"accept": "text/html"}, follow_redirects=False)

    assert resp.status_code == 200
    assert "temporary-secret-2" in resp.text
    assert "location" not in resp.headers
    with session_factory() as s:
        assert s.scalar(select(t.User).where(t.User.id == other_id)).must_change_password


# --------------------------------------------------------------------------- #
# Chart ownership and robustness
# --------------------------------------------------------------------------- #

# --------------------------------------------------------------------------- #
# Signing in with a password: what a mutation run found unchecked
# --------------------------------------------------------------------------- #

def _seed_failures(session_factory, email: str, count: int = 8) -> None:
    """The configured allowance of failures, from a different address each."""
    import datetime as dt


    with session_factory() as s:
        for n in range(count):
            s.add(t.LoginAttempt(email=email, ip=f"192.0.2.{n + 1}", success=False,
                               created_at=dt.datetime.now(dt.timezone.utc)))
        s.commit()


def test_a_locked_account_refuses_even_the_right_password(client, session_factory, main_module):
    """`auth.is_locked` has its own tests; nothing signed in while locked, so
    the check in the route could go and passwords be guessed without limit."""
    from factories import PASSWORD, make_login, pre_auth_csrf

    email = make_login(client, session_factory)
    client.cookies.clear()
    _seed_failures(session_factory, email)

    resp = client.post("/login", follow_redirects=False, headers={"accept": "text/html"},
                       data={"email": email, "password": PASSWORD,
                             "_csrf": pre_auth_csrf(client)})

    assert resp.status_code == 200 and "Too many attempts" in resp.text
    assert main_module.settings.auth.cookie_name not in resp.cookies


def test_an_email_is_matched_however_it_is_typed(client, session_factory, main_module):
    from factories import PASSWORD, make_login, pre_auth_csrf

    make_login(client, session_factory, email="user@example.test")
    client.cookies.clear()

    resp = client.post("/login", follow_redirects=False, headers={"accept": "text/html"},
                       data={"email": "  User@Example.TEST ", "password": PASSWORD,
                             "_csrf": pre_auth_csrf(client)})

    assert resp.status_code == 303
    assert main_module.settings.auth.cookie_name in resp.cookies


def test_a_password_hashed_to_an_older_standard_is_rehashed_at_sign_in(client, session_factory):
    from argon2 import PasswordHasher
    from factories import PASSWORD, pre_auth_csrf

    from appcore.shell import auth

    old = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash(PASSWORD)
    with session_factory() as s:
        fac.make_user(s, "user@example.test", password_hash=old)
        s.commit()
    assert auth.needs_rehash(old)

    client.post("/login", follow_redirects=False, headers={"accept": "text/html"},
                data={"email": "user@example.test", "password": PASSWORD,
                      "_csrf": pre_auth_csrf(client)})

    with session_factory() as s:
        stored = s.query(t.User).one().password_hash
    assert stored != old and not auth.needs_rehash(stored)
    assert auth.verify_password(stored, PASSWORD)


def test_a_password_hash_that_is_current_is_left_alone_at_sign_in(client, session_factory):
    """Rehashing is for an older standard; doing it every time would rewrite
    the stored hash on every sign-in for nothing."""
    from factories import PASSWORD, pre_auth_csrf

    from appcore.shell import auth

    current = auth.hash_password(PASSWORD)
    with session_factory() as s:
        fac.make_user(s, "user@example.test", password_hash=current)
        s.commit()

    resp = client.post("/login", follow_redirects=False, headers={"accept": "text/html"},
                       data={"email": "user@example.test", "password": PASSWORD,
                             "_csrf": pre_auth_csrf(client)})

    assert resp.status_code == 303, "the premise: the sign-in went through"
    with session_factory() as s:
        assert s.query(t.User).one().password_hash == current


@pytest.mark.parametrize("secure", [False, True])
def test_the_remembered_garden_cookie_is_httponly_and_kept_a_year(client, session_factory,
                                                                     main_module, monkeypatch,
                                                                     secure):
    from factories import PASSWORD, pre_auth_csrf
    from fastapi.testclient import TestClient

    from appcore.shell.auth import hash_password

    monkeypatch.setattr(main_module.settings.auth, "cookie_secure", secure)
    with session_factory() as s:
        user = fac.make_user(s, "user@example.test", password_hash=hash_password(PASSWORD))
        fac.make_garden(s, "Mine", owner=user)
        s.commit()
    browser = TestClient(main_module.app, base_url="https://testserver") if secure else client
    resp = browser.post("/login", follow_redirects=False, headers={"accept": "text/html"},
                        data={"email": "user@example.test", "password": PASSWORD,
                              "_csrf": pre_auth_csrf(browser)})

    cookie = _cookie(resp, main_module.shell.cookie("garden"))
    assert cookie.get("httponly") is True
    assert cookie.get("samesite", "").lower() == "lax"
    assert cookie.get("path") == "/"
    assert int(cookie["max-age"]) == 365 * 86400
    assert (cookie.get("secure") is True) is secure


def test_the_sign_in_forms_csrf_cookie_is_httponly(client, session_factory):
    """A double-submit token: the page carries the same value in a hidden
    field, which is what every script reads, so none needs the cookie."""

    with session_factory() as s:
        fac.make_user(s, "user@example.test")            # past the first-run wizard
        s.commit()

    cookie = _cookie(client.get("/login", headers={"accept": "text/html"}),
                     "demo_csrf")

    assert cookie.get("httponly") is True


def test_a_sign_in_with_no_garden_to_open_remembers_none(client, session_factory,
                                                            main_module):
    """Nothing to remember is no cookie, not one holding the word "None"."""
    from factories import PASSWORD, pre_auth_csrf

    from appcore.shell.auth import hash_password

    with session_factory() as s:
        fac.make_user(s, "user@example.test", password_hash=hash_password(PASSWORD))
        s.commit()
    resp = client.post("/login", follow_redirects=False, headers={"accept": "text/html"},
                       data={"email": "user@example.test", "password": PASSWORD,
                             "_csrf": pre_auth_csrf(client)})

    assert resp.status_code == 303, "the premise: the sign-in went through"
    remembered = main_module.shell.cookie("garden") + "="
    assert not [c for c in resp.headers.get_list("set-cookie") if c.startswith(remembered)]


def test_a_reason_sent_back_to_the_sign_in_page_is_shown(client, session_factory):
    """A provider sign-in happens off-site; when it fails, the sign-in page
    is the only place the reason can be said."""

    with session_factory() as s:
        fac.make_user(s, "user@example.test")            # past the first-run wizard
        s.commit()

    page = client.get("/login", params={"error": "The provider refused the sign-in."},
                      headers={"accept": "text/html"}).text

    assert re.search(r'class="panel error">\s*The provider refused the sign-in\.', page)
