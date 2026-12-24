"""The fixtures every app's tests start from. Imported into `conftest.py`, which
adds `app_shell`: a session fixture returning the app's own `Shell`."""

from __future__ import annotations

import json
import shutil
import urllib.parse
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from hypothesis import HealthCheck
from hypothesis import settings as generated
from sqlalchemy import select, text

from appcore import make_session_factory, oidc, upgrade_to_head
from appcore.config import DatabaseSettings
from appcore.db import make_engine

from .. import auth, configfile, federation, lifecycle, links, tenancy
from ..tables import t
from . import (
    HTML,
    PASSWORD_HASH,
    add_member,
    as_it_was,
    backend,
    make_key,
    make_tenant,
    make_user,
    reading,
    scratch,
)

__all__ = [
    "_app_as_it_was", "_no_network", "bound", "client", "db", "others", "owner",
    "people", "rows", "session_factory", "shell", "sign_in", "signed_in", "template_db",
    "visitor", "with_key",
]

CONFIG_FILE = configfile.CONFIG_FILE
# What a browser calls itself: "Firefox on Windows" is as wide as a device gets.
FIREFOX = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0"

# Generated tests: the same examples every run, so a red one is red for a reason.
# Their fixtures are files a test overwrites, which is what the health check they
# switch off is about.
generated.register_profile("suite", derandomize=True, database=None, deadline=None,
                           max_examples=40,
                           suppress_health_check=[HealthCheck.function_scoped_fixture])
generated.load_profile("suite")


# --------------------------------------------------------------------------- #
# The database
# --------------------------------------------------------------------------- #

def _database(shell, path=None) -> DatabaseSettings:
    if path is not None:
        return DatabaseSettings(type="sqlite", path=str(path))
    return shell.settings.database


@pytest.fixture(scope="session")
def template_db(app_shell):
    """The migrated schema, once: a file to copy, or Postgres's one database.
    Never `create_all`, which builds a schema no install has."""
    path = scratch() / "template.db" if backend() == "sqlite" else None
    if path is None:
        # Dropped and rebuilt, so the schema is a function of the code and not of
        # what an earlier run left.
        engine = make_engine(_database(app_shell))
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
        engine.dispose()
    upgrade_to_head(_database(app_shell, path), app_shell.db.migrations)
    return path


@pytest.fixture
def session_factory(app_shell, template_db, tmp_path):
    """A clean database of its own for one test."""
    path = None
    if template_db is None:
        engine = make_engine(_database(app_shell))
        with engine.begin() as conn:
            names = [row[0] for row in conn.execute(text(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                "AND tablename <> 'alembic_version'"))]
            conn.execute(text("TRUNCATE " + ", ".join(f'"{name}"' for name in names)
                              + " RESTART IDENTITY CASCADE"))
        engine.dispose()
    else:
        path = tmp_path / "app.db"
        shutil.copy(template_db, path)
    factory = make_session_factory(_database(app_shell, path))
    tenancy.install(factory)
    yield factory
    # An engine keeps its connections until it is collected, and Postgres has a
    # hundred.
    factory.kw["bind"].dispose()


@pytest.fixture
def db(session_factory):
    """A session with no tenant on it: personal data refuses to be read."""
    with session_factory() as session:
        yield session
        session.commit()


# --------------------------------------------------------------------------- #
# What every test gets, asked for or not
# --------------------------------------------------------------------------- #

@pytest.fixture(autouse=True)
def _app_as_it_was(app_shell, monkeypatch):
    """One test's settings, wizard and identity provider are not the next one's,
    and none of them writes to the repository."""
    app_shell.wizard.discard()
    monkeypatch.setattr(federation, "_provider", None)
    # The real one sends SIGTERM to this very process.
    monkeypatch.setattr(lifecycle, "request_stop", lambda reason: None)
    # Settings and the wizard save to the config file: a copy, not the suite's own.
    mine = scratch() / "config.yaml"
    shutil.copy(CONFIG_FILE, mine)
    monkeypatch.setattr(configfile, "CONFIG_FILE", str(mine))
    with as_it_was(app_shell):
        yield


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Nothing here may leave the machine. The calls are failed rather than
    raised at, because the callers catch; and what a worker thread tried is
    looked at afterwards, because its failure never reaches the test."""
    tried: list[str] = []

    def blocked(what, *_args, **_kwargs):
        tried.append(str(getattr(what, "full_url", what)))
        pytest.fail(f"a test tried to reach the network: {tried[-1]}", pytrace=False)

    monkeypatch.setattr(oidc, "_fetch", blocked)
    monkeypatch.setattr(links, "_send", blocked)
    yield tried
    if tried:
        pytest.fail(f"a test tried to reach the network: {tried}", pytrace=False)


# --------------------------------------------------------------------------- #
# People
# --------------------------------------------------------------------------- #

@pytest.fixture
def shell(app_shell, session_factory):
    """The app, on this test's database."""
    was = app_shell.db.factory() if app_shell.db.is_ready() else None
    app_shell.db.use(session_factory)
    yield app_shell
    app_shell.db.use(was)


@pytest.fixture
def visitor(shell):
    """A browser with nobody signed in."""
    return TestClient(shell.app, headers=HTML, follow_redirects=False)


@pytest.fixture
def client(shell):
    """A browser that takes whatever it is given: no redirects refused, no
    `accept` header of its own."""
    return TestClient(shell.app)


@pytest.fixture
def owner(db, app_shell):
    """Somebody and the tenant they own, as (user, tenant)."""
    user = make_user(db, "owner@example.test", name="Test Owner", is_admin=True)
    return user, make_tenant(db, f"Test {app_shell.words.tenant}", owner=user)


@pytest.fixture
def bound(db, owner):
    """A session bound to that tenant: what a signed-in request gets."""
    return tenancy.bind_unchecked(db, owner[1].id)


@pytest.fixture
def people(session_factory):
    """An owner who also runs the install, a member, a viewer, and somebody with
    a tenant of their own. `people.tenant` is the shared one."""
    with session_factory() as session:
        owner = make_user(session, "owner@example.test", is_admin=True,
                          password_hash=PASSWORD_HASH)
        shared = make_tenant(session, "Shared", owner=owner)
        out = {"owner": owner.id, "tenant": shared.id}
        for role in ("member", "viewer"):
            user = make_user(session, f"{role}@example.test", name=role.capitalize(),
                             password_hash=PASSWORD_HASH)
            add_member(session, shared, user, role)
            out[role] = user.id
        stranger = make_user(session, "stranger@example.test", password_hash=PASSWORD_HASH)
        out["stranger"] = stranger.id
        out["elsewhere"] = make_tenant(session, "Somewhere else", owner=stranger).id
        session.commit()
    return SimpleNamespace(**out)


class Browser(TestClient):
    """Somebody signed in. `csrf` is their session's token, and `submit` posts a
    form with it."""

    csrf = ""

    def submit(self, url, **fields):
        return self.post(url, data={"_csrf": self.csrf, **fields})


@pytest.fixture
def sign_in(shell, session_factory):
    """`sign_in(user_id)` gives that person's browser."""

    def into(user_id: int, *, pending: bool = False, tenant: int | None = None) -> Browser:
        with session_factory() as session:
            user = session.get(t.User, user_id)
            tenant = tenant or session.scalar(
                select(t.Member.tenant_id).where(t.Member.user_id == user_id)
                .order_by(t.Member.tenant_id))
            raw = auth.create_session(session, user, shell.settings,
                                      active_tenant_id=tenant, awaiting_totp=pending,
                                      ip="203.0.113.207", user_agent=FIREFOX)
            session.flush()
            token = session.scalar(
                select(t.UserSession.csrf_token).where(t.UserSession.user_id == user_id)
                .order_by(t.UserSession.id.desc()))
            session.commit()
        browser = Browser(shell.app, headers=HTML, follow_redirects=False,
                          cookies={shell.settings.auth.cookie_name: raw})
        browser.csrf = token
        return browser

    return into


@pytest.fixture
def signed_in(people, sign_in):
    """The owner's browser."""
    return sign_in(people.owner)


@pytest.fixture
def rows(session_factory, people):
    """`rows(Bed)`: every one of those the shared tenant has now, the first added
    first."""
    def now(model) -> list:
        with reading(session_factory, people.tenant) as db:
            return list(db.scalars(select(model).order_by(model.id)))
    return now


@pytest.fixture
def with_key(shell, people, session_factory):
    """`with_key(user_id, scopes="read")` gives a program holding that person's
    key to the shared tenant."""

    def holding(user_id: int, *, scopes: str = "read,write") -> TestClient:
        with session_factory() as session:
            raw = make_key(session, session.get(t.User, user_id),
                           session.get(t.Tenant, people.tenant), scopes=scopes,
                           prefix=shell.key_prefix)
            session.commit()
        return TestClient(shell.app, headers={"authorization": f"Bearer {raw}"})

    return holding


# --------------------------------------------------------------------------- #
# The other apps
# --------------------------------------------------------------------------- #

class Others:
    """The other apps, as far as this one can tell: what each answers, and what it
    was asked.

        others.answers["stocktake/portfolio"] = {"value": 1200, …}
        others.connect("stocktake", people.tenant)
        assert others.sync("stocktake", people.tenant) is None
        assert others.asked == ["stocktake/portfolio?portfolio=1"]

    A path nobody gave an answer to is one that app doesn't have.
    """

    def __init__(self, shell, session_factory):
        self._shell, self._session = shell, session_factory
        self.answers: dict[str, dict] = {}
        self.asked: list[str] = []

    def __call__(self, request) -> tuple[int, bytes]:
        address = urllib.parse.urlsplit(request.full_url)
        path = f"{address.hostname.split('.')[0]}/{address.path.removeprefix('/api/v1/')}"
        self.asked.append(path + ("?" + address.query if address.query else ""))
        if path not in self.answers:
            return 404, b'{"detail": "Not Found"}'
        return 200, json.dumps(self.answers[path], default=str).encode()

    def connect(self, key: str, tenant_id: int, *, to: int = 1, name: str = "Theirs") -> None:
        """As an owner would have, by pasting a key and choosing."""
        with self._session() as session:
            tenancy.bind_unchecked(session, tenant_id).add(
                t.Link(app=key, key="a key", remote_id=to, remote_name=name))
            session.commit()

    def sync(self, key: str, tenant_id: int) -> str | None:
        """Fetch, and what went wrong if anything did."""
        return links.sync(self._shell, tenant_id, key)


@pytest.fixture
def others(shell, session_factory, monkeypatch):
    for key in shell.siblings:
        monkeypatch.setattr(shell.settings.links, key, f"http://{key}.example.test")
    found = Others(shell, session_factory)
    monkeypatch.setattr(links, "_send", found)
    return found
