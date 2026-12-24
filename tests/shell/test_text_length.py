"""Typed text is held to the column it is going into — issue #60.

The inputs carry `maxlength`, but a direct POST ignores it. SQLite stores any
length in a `String(n)` column, so on SQLite these tests cannot see the failure
that Postgres gives (`value too long for type character varying`). What they
assert instead is that the request is REFUSED and that NOTHING was saved, which
is the same fact from the other side and holds on both backends.

One test per entry point, each with an over-long case, and a control at the
limit so the check cannot pass by refusing everything.
"""

from __future__ import annotations

import re

import pytest
from factories import (
    PASSWORD,
    make_login,
    pre_auth_csrf,
    session_csrf,
)
from sqlalchemy import select

from appcore.shell import textfield
from appcore.shell.tables import t

HTML = {"accept": "text/html"}


# --------------------------------------------------------------------------- #
# The helper
# --------------------------------------------------------------------------- #

def test_text_is_stripped_and_empty_text_is_none():
    assert textfield.fit("  a note  ", t.Tenant.name) == "a note"
    assert textfield.fit("   ", t.Tenant.name) is None
    assert textfield.fit(None, t.Tenant.name) is None


def test_the_limit_is_the_columns_and_is_inclusive():
    limit = t.Tenant.name.type.length

    assert textfield.fit("n" * limit, t.Tenant.name) == "n" * limit
    with pytest.raises(textfield.TextError):
        textfield.fit("n" * (limit + 1), t.Tenant.name)
    # Read from the column, so each one gets its own.
    assert t.User.email.type.length != t.Tenant.name.type.length


def test_the_message_says_how_long_and_does_not_repeat_the_text():
    with pytest.raises(textfield.TextError) as caught:
        textfield.fit("secret " * 100, t.Tenant.name, "Note")

    message = str(caught.value)
    assert message == "Note: that is 699 characters, and the most it can hold is 80"
    assert "secret" not in message
    assert isinstance(caught.value, ValueError)


def test_problem_is_the_message_or_none():
    assert textfield.problem("fine", t.Tenant.name, "Note") is None
    assert "Note:" in textfield.problem("n" * 81, t.Tenant.name, "Note")


# --------------------------------------------------------------------------- #
# People: names and emails
# --------------------------------------------------------------------------- #

LONG_EMAIL = "a" * 310 + "@example.test"          # 323 characters, over the 320 limit
AT_LIMIT_EMAIL = "a" * 307 + "@example.test"      # exactly 320


def _users(session_factory):
    with session_factory() as s:
        return s.scalars(select(t.User).order_by(t.User.id)).all()


PEOPLE = [
    pytest.param("name", "n" * 121, "Name: that is 121 characters", id="name"),
    pytest.param("email", LONG_EMAIL, "That email address is too long.", id="email"),
    # 313 characters before `.lower()`, 613 after: "İ".lower() is two characters.
    pytest.param("email", "İ" * 300 + "@example.test", "That email address is too long.",
                 id="email-that-grows-when-lowercased"),
]


@pytest.mark.parametrize("field, value, message", PEOPLE)
def test_an_admin_cannot_create_an_account_with_text_too_long(
        client, session_factory, field, value, message):
    make_login(client, session_factory, admin=True)
    before = len(_users(session_factory))
    data = {"name": "Someone", "email": "someone@example.test",
            "password": "a-long-enough-one", "_csrf": session_csrf(session_factory)}
    data[field] = value

    resp = client.post("/admin/accounts/add", data=data, headers=HTML)

    assert message in resp.text
    assert len(_users(session_factory)) == before


@pytest.mark.parametrize("field, value, message", PEOPLE)
def test_an_invitation_cannot_create_an_account_with_text_too_long(
        client, session_factory, field, value, message):
    make_login(client, session_factory)
    resp = client.post("/admin/invite", follow_redirects=False,
                       data={"_csrf": session_csrf(session_factory), "role": "member"})
    token = re.search(r"/invite/([A-Za-z0-9_-]+)", resp.text).group(1)
    client.post("/logout", data={"_csrf": session_csrf(session_factory)},
                follow_redirects=False)
    before = len(_users(session_factory))
    data = {"_csrf": pre_auth_csrf(client), "name": "Joiner",
            "email": "joiner@example.test", "password": PASSWORD}
    data[field] = value

    page = client.post(f"/invite/{token}/signup", headers=HTML, follow_redirects=False,
                       data=data)

    assert message in page.text
    assert len(_users(session_factory)) == before
    with session_factory() as s:
        assert s.scalars(select(t.Invite)).one().used_at is None   # not burned


@pytest.mark.parametrize("field, value, message", PEOPLE)
def test_the_setup_wizard_cannot_create_the_first_account_with_text_too_long(
        client, session_factory, field, value, message):
    client.get("/setup", headers=HTML)
    token = client.cookies.get("demo_csrf")
    client.post("/setup", data={"_csrf": token}, headers=HTML, follow_redirects=False)
    data = {"name": "First Owner", "email": "first@example.test", "password": PASSWORD,
            "_csrf": token}
    data[field] = value

    resp = client.post("/setup/profile", data=data, headers=HTML, follow_redirects=False)

    assert message in resp.text
    assert _users(session_factory) == []


def _attempts(session_factory):
    with session_factory() as s:
        return s.scalars(select(t.LoginAttempt)).all()


def test_a_sign_in_with_an_email_too_long_to_record_is_refused_like_any_wrong_one(
        client, session_factory):
    """Anyone can post this, signed in or not. It used to reach `record_attempt`
    and fail on Postgres, so a stranger could cause a 500. The answer is the one
    the form gives for a wrong email, so it tells them nothing."""
    resp = client.post("/login", headers=HTML, follow_redirects=False,
                       data={"email": LONG_EMAIL, "password": "whatever-it-is",
                             "_csrf": pre_auth_csrf(client)})

    assert resp.status_code == 200
    assert "Invalid email or password." in resp.text
    assert _attempts(session_factory) == []


def test_an_email_at_the_limit_is_still_recorded_as_an_attempt(client, session_factory):
    """The control: only what cannot be stored is refused early."""
    client.post("/login", headers=HTML, follow_redirects=False,
                data={"email": AT_LIMIT_EMAIL, "password": "whatever-it-is",
                      "_csrf": pre_auth_csrf(client)})

    assert [a.email for a in _attempts(session_factory)] == [AT_LIMIT_EMAIL]


def test_recovery_with_an_email_too_long_to_record_is_refused_like_any_wrong_one(
        client, session_factory):
    client.get("/login/recover", headers=HTML)

    resp = client.post("/login/recover", headers=HTML, follow_redirects=False,
                       data={"email": LONG_EMAIL, "code": "ABCDE-FGHJK-MNPQR",
                             "_csrf": pre_auth_csrf(client)})

    assert resp.status_code == 200
    assert "That email and recovery code do not match." in resp.text
    assert _attempts(session_factory) == []


# --------------------------------------------------------------------------- #
# A blank name falls back to the email, which can be longer than the name column
# --------------------------------------------------------------------------- #

LONG_BUT_VALID_EMAIL = "a" * 190 + "@example.test"        # 203 characters, under 320


def _only_new_user(session_factory, email):
    with session_factory() as s:
        return s.scalars(select(t.User).where(t.User.email == email)).one()


def test_a_blank_name_with_a_long_email_is_cut_to_fit_for_an_admin_created_account(
        client, session_factory):
    """The fallback is a value the app picks, so it is cut rather than refused:
    the name column holds 120 and an email 320."""
    make_login(client, session_factory, admin=True)

    client.post("/admin/accounts/add", headers=HTML,
                data={"name": "   ", "email": LONG_BUT_VALID_EMAIL,
                      "password": "a-long-enough-one", "_csrf": session_csrf(session_factory)})

    assert _only_new_user(session_factory, LONG_BUT_VALID_EMAIL).name == (
        LONG_BUT_VALID_EMAIL[:120])


def test_a_blank_name_with_a_long_email_is_cut_to_fit_on_an_invitation(
        client, session_factory):
    make_login(client, session_factory)
    resp = client.post("/admin/invite", follow_redirects=False,
                       data={"_csrf": session_csrf(session_factory), "role": "member"})
    token = re.search(r"/invite/([A-Za-z0-9_-]+)", resp.text).group(1)
    client.post("/logout", data={"_csrf": session_csrf(session_factory)},
                follow_redirects=False)

    client.post(f"/invite/{token}/signup", headers=HTML, follow_redirects=False,
                data={"_csrf": pre_auth_csrf(client), "name": "   ",
                      "email": LONG_BUT_VALID_EMAIL, "password": PASSWORD})

    assert _only_new_user(session_factory, LONG_BUT_VALID_EMAIL).name == (
        LONG_BUT_VALID_EMAIL[:120])


def test_a_blank_name_with_a_long_email_is_cut_to_fit_in_the_setup_wizard(
        client, session_factory):
    client.get("/setup", headers=HTML)
    token = client.cookies.get("demo_csrf")
    client.post("/setup", data={"_csrf": token}, headers=HTML, follow_redirects=False)

    client.post("/setup/profile", headers=HTML, follow_redirects=False,
                data={"name": "   ", "email": LONG_BUT_VALID_EMAIL, "password": PASSWORD,
                      "_csrf": token})

    assert _only_new_user(session_factory, LONG_BUT_VALID_EMAIL).name == (
        LONG_BUT_VALID_EMAIL[:120])
