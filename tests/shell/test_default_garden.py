"""Signing in opens the garden you chose, or else the last one you had open.

Every sign-in landed on the first garden the person owned, so somebody who
works in a shared one switched to it every time. The profile can now name a
default; without one, a cookie holding only the last garden's id decides.
Either is a hint, never a credential: a garden the person is not a member
of is ignored, whatever names it.
"""

from __future__ import annotations

import re

import factories as fac
import pyotp
import pytest
from factories import PASSWORD, make_login, pre_auth_csrf, session_csrf
from sqlalchemy import delete, select

from appcore.shell import passkeys, twofactor
from appcore.shell.routes import common
from appcore.shell.tables import t

HTML = {"accept": "text/html"}
EMAIL = "user@example.test"
COOKIE = "demo_garden"


@pytest.fixture
def three(client, session_factory):
    """Mine (made at sign-up, owned), Shared (a member), and Theirs (not mine)."""
    make_login(client, session_factory)
    with session_factory() as s:
        user = s.scalar(select(t.User))
        mine = s.scalar(select(t.Tenant))
        shared = fac.make_garden(s, "Shared")
        fac.add_member(s, shared, user, role="member")
        stranger = fac.make_user(s, "stranger@example.test")
        theirs = fac.make_garden(s, "Theirs", owner=stranger)
        s.commit()
        return {"mine": mine.id, "shared": shared.id, "theirs": theirs.id, "user": user.id}


def _sign_out(client, session_factory):
    client.post("/logout", data={"_csrf": session_csrf(session_factory)},
                follow_redirects=False)


def _sign_in(client):
    page = client.get("/login", headers=HTML).text
    token = re.search(r'name="_csrf" value="([^"]+)"', page).group(1)
    return client.post("/login", data={"email": EMAIL, "password": PASSWORD,
                                       "_csrf": token}, headers=HTML,
                       follow_redirects=False)


def _landed(session_factory) -> int:
    with session_factory() as s:
        return s.scalars(select(t.UserSession.active_tenant_id)
                         .order_by(t.UserSession.id.desc())).first()


def _set_default(client, session_factory, value: str):
    return client.post("/profile/appearance", data={
        "_csrf": session_csrf(session_factory), "theme": "auto", "nav_style": "both",
        "default_tenant": value}, headers=HTML,
        follow_redirects=False)


def test_the_default_is_where_a_sign_in_lands(client, session_factory, three):
    assert _set_default(client, session_factory, str(three["shared"])).status_code == 303
    _sign_out(client, session_factory)
    resp = _sign_in(client)
    assert _landed(session_factory) == three["shared"]
    assert resp.cookies.get(COOKIE) == str(three["shared"]), "and now it is the last opened"


def test_the_code_step_keeps_the_default(client, session_factory, three):
    secret = twofactor.new_secret()
    with session_factory() as s:
        twofactor.enable(s, s.get(t.User, three["user"]), secret)
        s.commit()
    _set_default(client, session_factory, str(three["shared"]))
    _sign_out(client, session_factory)
    half = _sign_in(client)
    assert half.headers["location"] == "/login/code"
    assert COOKIE not in half.cookies, "a password without its code has opened nothing"
    page = client.get("/login/code", headers=HTML).text
    token = re.search(r'name="_csrf" value="([^"]+)"', page).group(1)
    resp = client.post("/login/code", data={"code": pyotp.TOTP(secret).now(), "_csrf": token},
                       headers=HTML, follow_redirects=False)
    assert _landed(session_factory) == three["shared"]
    assert resp.cookies.get(COOKIE) == str(three["shared"])


def test_a_passkey_sign_in_lands_on_the_default(client, session_factory, three, monkeypatch):
    _set_default(client, session_factory, str(three["shared"]))
    _sign_out(client, session_factory)
    monkeypatch.setattr(passkeys, "verify_authentication",
                        lambda db, *_a, **_k: db.get(t.User, three["user"]))
    resp = client.post("/login/passkey", data={"credential": "{}", "token": "t",
                                                "_csrf": pre_auth_csrf(client)})
    assert resp.status_code == 200, resp.text
    assert _landed(session_factory) == three["shared"]
    assert resp.cookies.get(COOKIE) == str(three["shared"])


def test_a_recovery_code_sign_in_lands_on_the_default(client, session_factory, three):
    with session_factory() as s:
        codes = twofactor.generate_recovery_codes(s, s.get(t.User, three["user"]))
        s.commit()
    _set_default(client, session_factory, str(three["shared"]))
    _sign_out(client, session_factory)
    client.get("/login/recover", headers=HTML)
    resp = client.post("/login/recover", data={"email": EMAIL, "code": codes[0],
                                               "_csrf": pre_auth_csrf(client)},
                       headers=HTML, follow_redirects=False)
    assert resp.status_code == 303, resp.text
    assert _landed(session_factory) == three["shared"]
    assert resp.cookies.get(COOKIE) == str(three["shared"])


def test_without_a_default_the_last_one_opened_is_where_it_lands(
        client, session_factory, three):
    resp = client.post("/switch", data={
        "tenant_id": str(three["shared"]), "_csrf": session_csrf(session_factory)},
        headers=HTML, follow_redirects=False)
    assert resp.cookies.get(COOKIE) == str(three["shared"]), "the id, and nothing else"
    _sign_out(client, session_factory)
    _sign_in(client)
    assert _landed(session_factory) == three["shared"]


def test_a_cookie_naming_someone_elses_garden_opens_nothing_of_theirs(
        client, session_factory, three):
    _sign_out(client, session_factory)
    client.cookies.set(COOKIE, str(three["theirs"]))
    _sign_in(client)
    assert _landed(session_factory) == three["mine"]


@pytest.mark.parametrize("value", ["abc", "-1", "0", "99999999999999999999", "1e9", "",
                                   "1; 2"])
def test_a_cookie_that_is_not_an_id_is_ignored(client, session_factory, three, value):
    _sign_out(client, session_factory)
    client.cookies.set(COOKIE, value)
    assert _sign_in(client).status_code == 303
    assert _landed(session_factory) == three["mine"]


def test_a_cookie_of_superscript_digits_is_ignored(session_factory, three, main_module):
    """A Cookie header is read as latin-1, where "²" is one byte and a digit to
    isdigit(), but nothing int() can parse. The test client re-encodes headers
    as UTF-8, so the byte goes to the reader directly."""
    from starlette.requests import Request

    raw = [(b"cookie", f"{COOKIE}=".encode() + b"\xb2")]
    with session_factory() as s:
        landed = common.landing_tenant(main_module.shell, s, s.get(t.User, three["user"]),
                                       Request({"type": "http", "headers": raw}))
    assert landed == three["mine"]


def test_a_default_since_left_falls_back(client, session_factory, three):
    _set_default(client, session_factory, str(three["shared"]))
    with session_factory() as s:
        s.execute(delete(t.Member).where(
            t.Member.tenant_id == three["shared"]))
        s.commit()
    _sign_out(client, session_factory)
    _sign_in(client)
    assert _landed(session_factory) == three["mine"]


def test_a_default_that_was_deleted_is_cleared(client, session_factory, three):
    _set_default(client, session_factory, str(three["shared"]))
    with session_factory() as s:
        s.execute(delete(t.Member).where(
            t.Member.tenant_id == three["shared"]))
        s.delete(s.get(t.Tenant, three["shared"]))
        s.commit()
    with session_factory() as s:
        assert s.get(t.User, three["user"]).default_tenant_id is None


def test_the_profile_refuses_a_garden_that_is_not_yours(client, session_factory, three):
    assert _set_default(client, session_factory, str(three["theirs"])).status_code == 400
    with session_factory() as s:
        assert s.get(t.User, three["user"]).default_tenant_id is None


@pytest.mark.parametrize("value", ["\u00b2", "\u0661", "9" * 5000, " 1", "1.0"])
def test_the_profile_refuses_what_is_not_an_id(client, session_factory, three, value):
    assert _set_default(client, session_factory, value).status_code == 400


def test_last_opened_is_the_empty_choice(client, session_factory, three):
    _set_default(client, session_factory, str(three["shared"]))
    _set_default(client, session_factory, "")
    with session_factory() as s:
        assert s.get(t.User, three["user"]).default_tenant_id is None
    page = client.get("/profile", headers=HTML).text
    picker = re.search(r'<select name="default_tenant">.*?</select>', page, re.S).group(0)
    assert re.findall(r"<option[^>]*>([^<]+)", picker) == ["Last opened", "Shared",
                                                           "Test garden"]


def test_one_garden_offers_no_choice(client, session_factory):
    make_login(client, session_factory)
    assert 'name="default_tenant"' not in client.get("/profile", headers=HTML).text


def test_a_provider_sign_in_lands_on_the_default(client, session_factory, three,
                                                  main_module, monkeypatch):
    import urllib.parse

    from appcore import oidc
    from appcore.shell import federation
    from appcore.shell.tables import t
    from appcore.testing import FakeIdp

    issuer = "https://idp.example.test"
    idp = FakeIdp(issuer=issuer, client_id="demo").install(monkeypatch)
    conf = main_module.settings.auth.oidc
    for name, value in (("enabled", True), ("issuer", issuer), ("client_id", "demo"),
                        ("client_secret", "s"), ("provisioning", "off"),
                        ("redirect_uri", "https://demo.example.test/login/oidc/callback")):
        monkeypatch.setattr(conf, name, value)
    with session_factory() as s:
        federation.link(s, s.get(t.User, three["user"]), oidc.Identity(
            subject="idp-subject-1", issuer=issuer, email=EMAIL, email_verified=True, name="U"))
        s.commit()
    _set_default(client, session_factory, str(three["shared"]))
    _sign_out(client, session_factory)

    out = client.get("/login/oidc", follow_redirects=False)
    state = urllib.parse.parse_qs(urllib.parse.urlparse(out.headers["location"]).query)["state"][0]
    with session_factory() as s:
        idp.claims = {"nonce": s.scalars(select(t.OidcState.nonce)
                                         .order_by(t.OidcState.id.desc())).first()}
    back = client.get(f"/login/oidc/callback?code=abc&state={state}", follow_redirects=False)
    assert back.headers["location"] == "/", back.text
    assert _landed(session_factory) == three["shared"]
    assert back.cookies.get(COOKIE) == str(three["shared"])


def test_with_nothing_chosen_a_sign_in_lands_on_a_garden_they_own(client, session_factory):
    """No default and nothing remembered. Every fixture above made the
    person's own garden first, so it had the lowest id and the first
    membership: landing on the lowest id overall, or on the first membership,
    passed. Here a stranger's garden is oldest and a shared one comes
    before their own."""
    from appcore.shell import auth

    with session_factory() as s:
        stranger = fac.make_user(s, "stranger@example.test")
        theirs = fac.make_garden(s, "Theirs", owner=stranger)
        user = fac.make_user(s, EMAIL, password_hash=auth.hash_password(PASSWORD))
        shared = fac.make_garden(s, "Shared", owner=stranger)
        fac.add_member(s, shared, user, role="member")
        mine = fac.make_garden(s, "Mine", owner=user)
        s.commit()
        ids = {"theirs": theirs.id, "shared": shared.id, "mine": mine.id}
    assert ids["theirs"] < ids["shared"] < ids["mine"]

    _sign_in(client)

    assert _landed(session_factory) == ids["mine"]
