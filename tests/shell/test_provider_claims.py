"""What an identity provider says reaches the database as a form's fields do: a
name and an email for a new account, a subject for the link, and a fresh email
every time somebody comes back. Nobody typed them, so they are the app's to fit
and not to refuse (stocktake decisions.md #131)."""

from __future__ import annotations

import re

import pytest
from sqlalchemy import select

from appcore.shell.tables import t
from appcore.shell.testing.walk import HOSTILE, misfits
from appcore.testing import FakeIdp

ISSUER, CLIENT_ID = "https://idp.example.test", "demo"


@pytest.mark.hostile
@pytest.mark.parametrize("returning", [False, True], ids=["a new account", "a returning one"])
@pytest.mark.parametrize("claim", ["name", "email", "sub", "sid"])
def test_what_a_provider_says_fits(claim, returning, shell, people, session_factory, visitor,
                                   monkeypatch):
    idp = FakeIdp(issuer=ISSUER, client_id=CLIENT_ID).install(monkeypatch)
    conf = shell.settings.auth.oidc                  # put back by the fixtures
    conf.enabled, conf.issuer, conf.client_id = True, ISSUER, CLIENT_ID
    conf.client_secret, conf.provisioning = "a-secret", "open"
    conf.redirect_uri = "https://demo.example.test/login/oidc/callback"

    def sign_in(**claims):
        start = visitor.get("/login/oidc")
        state = re.search(r"[?&]state=([^&]+)", start.headers["location"])[1]
        with session_factory() as db:
            nonce = db.scalar(select(t.OidcState.nonce).order_by(t.OidcState.id.desc()))
        idp.claims = {"nonce": nonce, **claims}
        answer = visitor.get(f"/login/oidc/callback?code=abc&state={state}")
        visitor.cookies.clear()
        return answer

    if returning:
        assert sign_in(sub="returning", email="back@example.test").status_code == 303
    problems = []
    # Strings only: a claim of the wrong type is a provider that does not follow
    # the spec, which `appcore.oidc` checks.
    for n, (label, value) in enumerate(HOSTILE.items()):
        claims = {"sub": "returning" if returning else f"subject-{n}",
                  "email": f"member{n}@example.test", claim: value}
        try:
            answer = sign_in(**claims)
        except Exception as exc:             # noqa: BLE001 - whatever the app let out
            problems.append(f"{label}: {type(exc).__name__}: {str(exc)[:160]}")
            continue
        if answer.status_code >= 500:
            problems.append(f"{label}: {answer.status_code}")
        problems += [f"{label}: {one}" for one in misfits(session_factory)]
    assert problems == []
