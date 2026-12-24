"""The shell's own routes, walked once here so that no app has to.

What differs from an app's is who is asking. The sign-in pages are for nobody in
particular, the wizard's first steps for an install with no account at all, and
the rest of it for somebody half-way through: `Shells.world` arranges each.
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import psycopg
import pytest
from demo.main import shell
from sqlalchemy import delete, select

from appcore import Base, sibling
from appcore.shell import auth, configfile, invites, theming
from appcore.shell.tables import t
from appcore.shell.testing import (
    HTML,
    PASSWORD,
    PASSWORD_HASH,
    add_member,
    do_setup,
    make_key,
    make_user,
    pre_auth_csrf,
    session_csrf,
)
from appcore.shell.testing.fixtures import Browser
from appcore.shell.testing.walk import Field, Walk

SIGNED_OUT = {"/login", "/login/recover", "/login/code", "/login/passkey",
              "/login/passkey/options", "/login/oidc", "/login/oidc/callback",
              "/oidc/backchannel-logout", "/invite/{token}", "/invite/{token}/signup"}
# Steps before there is an account, and steps after.
FIRST_RUN = {"/setup", "/setup/database", "/setup/database/test", "/setup/profile"}
MID_WIZARD = {"/setup/recovery", "/setup/2fa", "/setup/2fa/skip", "/setup/first",
              "/setup/features", "/setup/environment", "/setup/finish"}


def emptied(session_factory) -> None:
    """Every row gone, as if the database had just been made."""
    with session_factory() as db:
        for table in reversed(Base.metadata.sorted_tables):
            db.execute(table.delete())
        db.commit()


def as_it_started(session_factory, user_id: int) -> None:
    """The password it began with and no failed sign-ins: a change of password
    works once, and a lockout would answer everything after the first few."""
    with session_factory() as db:
        db.get(t.User, user_id).password_hash = PASSWORD_HASH
        db.execute(delete(t.LoginAttempt))
        db.commit()


class Shells(Walk):
    def routes(self):
        """A list's are the app's that made it, and walked with that app's."""
        return [one for one in super().routes() if one.endpoint.__module__.startswith("appcore.")
                and not hasattr(one.endpoint, "rows")]

    def world(self, route, shell, people, session_factory, sign_in, role="owner"):
        path = route.path if route else ""
        if path in {"/login", "/profile/password"}:
            as_it_started(session_factory, people.owner)
        if path not in FIRST_RUN | MID_WIZARD | SIGNED_OUT:
            return super().world(route, shell, people, session_factory, sign_in, role)
        browser = Browser(shell.app, headers=HTML, follow_redirects=False)
        tenant = None
        if path in SIGNED_OUT:
            tenant, browser.csrf = people.tenant, pre_auth_csrf(browser)
        else:
            emptied(session_factory)
            shell.wizard.discard()
            if path in MID_WIZARD:
                do_setup(browser)
                shell.wizard.draft().want_2fa = path.startswith("/setup/2fa")
                browser.csrf = session_csrf(session_factory)
            else:
                page = browser.get("/setup").text
                browser.csrf = re.search(r'name="_csrf" value="([^"]+)"', page)[1]
                browser.submit("/setup")
        return SimpleNamespace(browser=browser, key="", program=browser, tenant=tenant)

    def furnished(self, session_factory, tenant_id):
        return {} if tenant_id is None else super().furnished(session_factory, tenant_id)

    def changed(self, one, value):
        """A password is typed twice, and two that differ meet that first. A path is
        only read for the kind of database that has one."""
        return {one.name: value, **{"password": {"confirm": value},
                                    "path": {"kind": "sqlite"}}.get(one.name, {})}


def furnish(db, tenant_id):
    """One of everything the shell keeps, belonging to the owner who asks."""
    owner = db.scalar(select(t.User).where(t.User.email == "owner@example.test"))
    count = db.query(t.User).count()
    outsider = make_user(db, f"outsider{count}@example.test")
    member = add_member(db, db.get(t.Tenant, tenant_id), make_user(db, f"new{count}@example.test"))
    auth.create_session(db, owner, shell.settings)
    make_key(db, owner, db.get(t.Tenant, tenant_id))
    passkey = t.WebauthnCredential(user_id=owner.id, credential_id=f"cred{count}",
                                   public_key="x", sign_count=0, rp_id="testserver")
    identity = t.ExternalIdentity(user_id=owner.id, issuer="https://idp.example.test",
                                  subject=f"subject{count}")
    db.add_all([passkey, identity])
    token = invites.create(db, tenant_id=tenant_id, role="member", created_by=owner.id)
    db.flush()

    def newest(model):
        return db.scalar(select(model.id).order_by(model.id.desc()))

    return {"user_id": outsider.id, "member_id": member.id, "tenant_id": tenant_id,
            "tenants": [tenant_id], "session_id": newest(t.UserSession),
            "key_id": newest(t.ApiKey), "credential_id": passkey.id, "identity_id": identity.id,
            "invite_id": newest(t.Invite), "token": token, "key": "nursery"}


COLOURS = [f"{mode}-{one.token}" for mode in theming.MODES for one in theming.SWATCHES]
SETTINGS = [option.name for option in shell.config.options]
OWN = "their own account, which a role in some garden does not touch"
SIGNING_IN = "signing in, before there is a role"
WIZARD = "first run, before there is a role"

WALK = Shells(
    shell, furnish=furnish, shells_own=True,
    values={
        # Valid, and longer than a name may be: a name that falls back to it is cut.
        "email": lambda n: f"{n}{'a' * 290}@example.test",
        "password": "a-new-long-password", "confirm": "a-new-long-password",
        "current_password": PASSWORD, "code": "123456",
        "name": lambda n: f"Careful name {n}", "role": "member", "scopes": "read",
        "theme": "auto", "nav_style": "both", "nav_show": "home", "default_tenant": "",
        "timezone": "Australia/Sydney", "trusted_proxies": "", "external_url": "",
        "want_2fa": None, "is_admin": None, "delete_tenant": None, "error": None,
        "after": "0", "next": "", "api_key": "nur_key", "remote_id": "7", "feature": "compost",
        "climate": "temperate", "link-nursery": "http://nursery.example.test:8000",
        "kind": "postgres", "host": "db.example.test", "port": "5432", "user": "garden",
        "/login email": "owner@example.test", "/login password": PASSWORD,
        "/login/recover email": "owner@example.test",
        "/profile/2fa/disable password": PASSWORD, "/profile/recovery password": PASSWORD,
        **{name: "#336699" for name in COLOURS},
        # One at a time: a settings form holding only one is still a form.
        **{f"/admin/settings {name}": None for name in SETTINGS},
    },
    by_hand={
        "/profile/passkeys": [Field(name, "form") for name in ("name", "credential", "token")],
        "/profile/appearance": [Field("nav_show", "form"), Field("default_tenant", "form")],
        "/profile/colors": [Field(name, "form") for name in COLOURS],
        "/admin/settings": [Field(name, "form") for name in SETTINGS],
        "/setup/features": [Field("feature", "form")],
        "/setup/environment": [Field("link-nursery", "form")],
        **{path: [Field(name, "form") for name in (
            "kind", "path", "host", "port", "name", "user", "password")]
           for path in ("/setup/database", "/setup/database/test")},
        "/login/passkey": [Field("credential", "form"), Field("token", "form")],
    },
    viewer_may={
        **{path: SIGNING_IN for path in SIGNED_OUT if path != "/invite/{token}"
           and not path.startswith("/login/oidc")},
        **{path: WIZARD for path in FIRST_RUN | MID_WIZARD if path != "/setup/recovery"},
        "/logout": "signing out", "/session/keepalive": "their own session",
        "/invite/{token}/accept": "the token is the authorisation",
        "/switch": "among their own memberships", "/admin/new": "a garden of their own",
        # A key does no more than its creator can (auth.key_reach).
        "/keys/new": "for a viewer it reads", "/keys/{key_id}/revoke": "their own key",
        **{path: OWN for path in (
            "/profile/password", "/profile/sessions/{session_id}/revoke",
            "/profile/sessions/revoke-others", "/profile/2fa/enable", "/profile/2fa/disable",
            "/profile/recovery", "/profile/recovery/later", "/profile/passkeys/options",
            "/profile/passkeys", "/profile/passkeys/{credential_id}/remove",
            "/profile/oidc/link", "/profile/oidc/{identity_id}/unlink", "/profile/appearance",
            "/profile/colors", "/profile/colors/reset")},
    },
    tokenless={
        "/oidc/backchannel-logout": "the provider's signature is the authorisation "
                                    "(stocktake decisions.md #127)",
        "/login": "a stale form gets the page again, not a refusal (stocktake decisions.md #43)",
    },
    refuses={
        "/metrics": "off unless turned on",
        "/login/code": "needs a sign-in waiting for a code",
        "/login/recover": "a code works once; every email still reaches the sign-in record",
        "/login/passkey/options": "passkeys are off without auth.webauthn",
        "/login/passkey": "needs an authenticator's signature",
        "/login/oidc": "single sign-on is off; test_provider_claims.py sends what a provider says",
        "/login/oidc/callback": "the same",
        "/oidc/backchannel-logout": "needs a provider's signed token",
        "/setup/database": "test_setup_wizard.py drives it, with the database stubbed",
        "/setup/database/test": "connects to the database it is given",
        "/setup/2fa": "needs a code from the authenticator being enrolled",
        "/profile/2fa/enable": "the same",
        "/profile/2fa/disable": "the same",
        "/profile/passkeys/options": "passkeys are off without auth.webauthn",
        "/profile/passkeys": "needs an authenticator's signature",
        "/profile/oidc/link": "single sign-on is off",
        "/admin/apps/{key}/choose": "nothing is connected",
        "/admin/apps/{key}/sync": "nothing is connected",
    },
    lands={"/logout": "/login"},
    renew=frozenset(FIRST_RUN | MID_WIZARD | {
        "/login", "/logout", "/profile/password", "/invite/{token}/signup"}),
)


@pytest.fixture(autouse=True)
def nursery(monkeypatch):
    """The app next door, answering."""
    monkeypatch.setattr(shell.settings.links, "nursery", "http://nursery.example.test:8000")
    shops = {"shops": [{"id": 7, "name": "Greenhouse", "access": "read"}], "seedlings": []}
    monkeypatch.setattr(sibling, "_send", lambda request: (200, json.dumps(shops).encode()))


@pytest.fixture(autouse=True)
def databases(monkeypatch, tmp_path):
    """The wizard tries the database it is given. A file it makes is in this test's
    own folder, and only the suite's own server is really asked: libpq looks a name
    up in C, where no stub of Python's reaches."""
    real, own = psycopg.connect, shell.settings.database.host

    def connect(*args, **kwargs):
        if kwargs.get("host") == own:
            return real(*args, **kwargs)
        raise psycopg.OperationalError("failed to resolve host")

    monkeypatch.setattr(psycopg, "connect", connect)
    monkeypatch.setattr(shell.db, "connect", lambda chosen: None)
    monkeypatch.chdir(tmp_path)


test_every_page_opens = WALK.pages()
test_a_viewer_changes_nothing = WALK.viewers()
test_a_viewer_is_offered_nothing_they_would_be_refused = WALK.offers()
test_nothing_is_written_without_the_token = WALK.tokens()
test_each_right_is_refused_to_the_role_just_below_it = WALK.rights(
    owner={"POST /admin", "POST /admin/members/add", "POST /admin/members/{member_id}/role",
           "POST /admin/members/{member_id}/remove", "POST /admin/invite",
           "POST /admin/invite/{invite_id}/revoke", "POST /admin/apps/{key}/connect",
           "POST /admin/apps/{key}/choose",
           "POST /admin/apps/{key}/disconnect"},
    admin={"GET /admin/accounts", "POST /admin/accounts/add",
           "POST /admin/accounts/{user_id}/active", "POST /admin/accounts/{user_id}/reset",
           "POST /admin/accounts/{user_id}/2fa/clear", "GET /admin/settings",
           "POST /admin/settings", "POST /admin/settings/restart", "GET /admin/logs.json"})
test_hostile_input_breaks_nothing = WALK.hostile()
test_no_page_has_a_layout_fault = WALK.layout()


def test_a_static_file_comes_from_the_app_or_from_the_shell(visitor):
    assert visitor.get("/static/style.css").status_code == 200
    assert visitor.get("/static/icon.svg").status_code == 200, "the app's own"
    assert visitor.get("/static/vendor/chart.umd.js").status_code == 200
    assert visitor.get("/static/nothing.css").status_code == 404


def test_the_walk_writes_to_its_own_config_file(signed_in):
    """The settings page once wrote into the suite's own file."""
    assert configfile.CONFIG_FILE.endswith("config.yaml")
    assert "config.test" not in configfile.CONFIG_FILE
