"""What an app built on the shell needs to test itself.

Shipped rather than copied, as `appcore.testing` is: five apps with five copies
of a fixture drift, and a guard added to one is a guard the other four lack. An
app's `tests/conftest.py` is this, and nothing about it is optional:

    os.environ["APP_CONFIG_FILE"] = str(HERE / "config.test.yaml")

    from appcore.shell.testing import prepare
    prepare("INNINGS_TEST_DB")                     # before the app is imported

    from appcore.shell.testing.fixtures import *  # noqa: E402, F403

    @pytest.fixture(scope="session")
    def app_shell():
        from app.main import shell
        return shell

`fixtures.py` is what those bring, `guards.py` the checks every repository in
the suite runs on itself, and `walk.py` the ones that visit every route.
"""

from __future__ import annotations

import atexit
import copy
import os
import re
import shutil
import tempfile
from contextlib import contextmanager
from html.parser import HTMLParser
from pathlib import Path

import pytest
from markupsafe import Markup
from sqlalchemy import select

from .. import auth, tenancy
from ..tables import t

# So that a failed `assert` in these says what the two sides were, as one in a
# test file does.
pytest.register_assert_rewrite(*(
    f"{__name__}.{one}" for one in ("browser", "guards", "repository", "walk")))

HTML = {"accept": "text/html"}
PASSWORD = "correct-horse-battery"
# Made once: a password hash is slow on purpose, and nearly every test needs one.
PASSWORD_HASH = auth.hash_password(PASSWORD)

_backend = "sqlite"
_scratch: Path | None = None


def prepare(variable: str) -> None:
    """Choose the database these tests run on, before the app is imported.

    SQLite unless `variable` says postgres, which is then found as `psql` would
    find it: PGHOST, PGPORT, PGDATABASE, PGUSER and PGPASSWORD.
    """
    global _backend, _scratch
    _backend = os.environ.get(variable, "sqlite").lower()
    if _backend not in ("sqlite", "postgres"):
        raise RuntimeError(f"{variable} must be sqlite or postgres, got {_backend!r}")
    _scratch = Path(tempfile.mkdtemp(prefix="suite-tests-"))
    atexit.register(shutil.rmtree, _scratch, ignore_errors=True)
    for name in [key for key in os.environ if key.startswith("APP_DATABASE__")]:
        del os.environ[name]
    if _backend == "sqlite":
        os.environ["APP_DATABASE__PATH"] = str(_scratch / "app.db")
        return
    found = os.environ.get
    os.environ.update({
        "APP_DATABASE__TYPE": "postgres",
        "APP_DATABASE__HOST": found("PGHOST", "localhost"),
        "APP_DATABASE__PORT": found("PGPORT", "5432"),
        "APP_DATABASE__NAME": found("PGDATABASE", "suite_test"),
        "APP_DATABASE__USER": found("PGUSER", "postgres"),
        "APP_DATABASE__PASSWORD": found("PGPASSWORD", "postgres"),
    })


def backend() -> str:
    return _backend


@contextmanager
def as_it_was(shell):
    """The app is one object for the whole run. Whatever happens in here, its
    settings and its half-finished wizard are put back."""
    settings = shell.settings.model_copy(deep=True)
    draft = copy.deepcopy(shell.wizard._draft)
    try:
        yield
    finally:
        for name in type(settings).model_fields:
            setattr(shell.settings, name, getattr(settings, name))
        shell.wizard._draft = draft


def scratch() -> Path:
    """A folder for this run alone, gone when it ends."""
    assert _scratch is not None, "call prepare() at the top of conftest.py"
    return _scratch


# --------------------------------------------------------------------------- #
# People, and what they belong to
# --------------------------------------------------------------------------- #

def make_user(db, email: str, *, name: str | None = None, password_hash: str | None = "x",
              is_admin: bool = False, is_active: bool = True, **kwargs):
    user = t.User(email=email.lower(), name=name or email.split("@")[0],
                  password_hash=password_hash, is_admin=is_admin, is_active=is_active, **kwargs)
    db.add(user)
    db.flush()
    return user


def make_tenant(db, name: str, *, owner=None, role: str = "owner", **kwargs):
    tenant = t.Tenant(name=name, **kwargs)
    db.add(tenant)
    db.flush()
    if owner is not None:
        add_member(db, tenant, owner, role)
    return tenant


def add_member(db, tenant, user, role: str = "member"):
    member = t.Member(tenant_id=tenant.id, user_id=user.id, role=role)
    db.add(member)
    db.flush()
    return member


def make_key(db, user, *tenants, scopes: str = "read,write", prefix: str = "tst") -> str:
    """An API key of that person's for those tenants, as the raw value."""
    raw, key_hash, public = auth.new_api_key(prefix)
    db.add(t.ApiKey(name="a key", key_hash=key_hash, prefix=public, scopes=scopes,
                    created_by=user.id, tenants=list(tenants)))
    db.flush()
    return raw


# --------------------------------------------------------------------------- #
# Doing what a person does
# --------------------------------------------------------------------------- #

def pre_auth_csrf(client) -> str:
    """The token the login page put in its form."""
    page = client.get("/login", headers=HTML)
    return re.search(r'name="_csrf" value="([^"]+)"', page.text).group(1)


def session_csrf(session_factory) -> str:
    """The newest session's token, as the templates render it into a form."""
    with session_factory() as db:
        return db.scalars(select(t.UserSession).order_by(t.UserSession.id.desc())
                          ).first().csrf_token


def do_setup(client, email: str = "first@example.test") -> None:
    """The account step of the wizard, which is where the first person appears."""
    page = client.get("/setup", headers=HTML)
    token = re.search(r'name="_csrf" value="([^"]+)"', page.text).group(1)
    client.post("/setup", data={"_csrf": token}, headers=HTML, follow_redirects=False)
    client.post("/setup/profile", data={
        "email": email, "name": "First Person", "password": PASSWORD, "confirm": PASSWORD,
        "_csrf": token}, headers=HTML, follow_redirects=False)


def make_login(client, session_factory, *, email="user@example.test", admin=True,
               must_change=False) -> str:
    """Create an account with a tenant, then sign in through the real form."""
    noun = client.app.state.shell.words.tenant
    with session_factory() as db:
        user = make_user(db, email, password_hash=PASSWORD_HASH, is_admin=admin,
                         must_change_password=must_change)
        make_tenant(db, f"Test {noun}", owner=user)
        db.commit()
    client.post("/login", data={"email": email, "password": PASSWORD,
                                "_csrf": pre_auth_csrf(client)},
                headers=HTML, follow_redirects=False)
    return email


@contextmanager
def reading(session_factory, tenant_id: int | None = None):
    """A session bound to a tenant (the only one, unless told), for looking at
    what a route wrote."""
    with session_factory() as db:
        if tenant_id is None:
            tenant_id = db.scalars(select(t.Tenant.id).order_by(t.Tenant.id)).first()
        yield tenancy.bind_unchecked(db, tenant_id)


# --------------------------------------------------------------------------- #
# Reading an app, and a page
# --------------------------------------------------------------------------- #

def all_routes(app):
    """Every route, however it was mounted: an included router is a wrapper with
    no `path` of its own, and a guard that skips one says nothing about it."""
    def walk(routes):
        for route in routes:
            inner = getattr(route, "original_router", None) or (
                route if not hasattr(route, "endpoint") and hasattr(route, "routes") else None)
            if inner is not None and getattr(inner, "routes", None):
                yield from walk(inner.routes)
            elif hasattr(route, "endpoint"):
                yield route
    yield from walk(app.routes)


#: The tags that sit inside a sentence. Any other ends one thing and starts the next,
#: whatever white space the markup has: two cells of a table are two words.
_INSIDE = re.compile(r"<(?!/?(?:a|abbr|b|code|em|i|kbd|small|span|strong|time)\b)[^>]*>")


def said(page) -> str:
    """The words in the body of a page, as somebody reads them: no markup, and one
    space between them."""
    body = re.sub(r"<(script|style)\b.*?</\1>", " ", page.text[page.text.index("<main"):],
                  flags=re.S)
    return " ".join(_words(_INSIDE.sub(" ", body)).split())


def alert(page) -> str:
    """What a page says is wrong, or nothing."""
    found = re.search(r'<p role="alert"[^>]*>(.*?)</p>', page.text, re.S)
    return _words(found[1]) if found else ""


def _words(markup: str) -> str:
    return str(Markup(markup).striptags())


def as_sent(page: str, action: str) -> dict[str, str | list[str]]:
    """Every field of the form posting to `action`, as a browser submits it: a
    checkbox only when ticked, a select as its chosen option, a textarea as its
    text, nothing disabled. A name used more than once is a list."""
    form = _Form(action)
    form.feed(page)
    return {name: values[0] if len(values) == 1 else values
            for name, values in form.fields.items()}


class _Form(HTMLParser):
    def __init__(self, action: str):
        super().__init__()
        self.action = action
        self.fields: dict[str, list[str]] = {}
        self.inside = False
        self.text_of: str | None = None
        self.select: str | None = None
        self.options: list[tuple[str, bool]] = []

    def _add(self, name: str, value: str) -> None:
        self.fields.setdefault(name, []).append(value)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.inside = a.get("action") == self.action
        if not self.inside or "disabled" in a:
            return
        if tag == "input" and a.get("name"):
            if a.get("type") not in ("checkbox", "radio") or "checked" in a:
                self._add(a["name"], a.get("value") or "")
        elif tag == "textarea" and a.get("name"):
            self.text_of = a["name"]
            self._add(a["name"], "")
        elif tag == "select":
            self.select, self.options = a.get("name"), []
        elif tag == "option" and self.select:
            self.options.append((a.get("value") or "", "selected" in a))

    def handle_endtag(self, tag):
        if tag == "form":
            self.inside = False
        elif tag == "textarea":
            self.text_of = None
        elif tag == "select" and self.select:
            # With nothing chosen a browser sends the first.
            chosen = [value for value, picked in self.options if picked]
            if chosen or self.options:
                self._add(self.select, chosen[-1] if chosen else self.options[0][0])
            self.select = None

    def handle_data(self, data):
        if self.text_of:
            self.fields[self.text_of][-1] += data
