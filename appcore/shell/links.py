"""The other apps in the suite: connecting to one, and keeping what it says.

    STOCKTAKE = Sibling(
        key="stocktake", name="Stocktake", noun="portfolio",
        blurb="What your shares are worth, and how they are tracking.",
        fetch=read_portfolio, store=save_portfolio)

    Shell(..., siblings=(STOCKTAKE,))

An app declares the ones it reads from; nothing here names any. Two people are
involved, and neither can do the other's half: whoever runs the install sets the
address (`settings.LinkSettings`), because this server makes a request to it, and
an owner pastes a read key made in the other app, because the figures are theirs.

What comes back is SAVED, dated, by the app. A page never waits on another app
and never goes blank because one is down: it shows the last figures, and when
they were fetched.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from appcore.db import ensure_utc
from appcore.oidc import USER_AGENT

from . import tenancy
from .configfile import Option
from .tables import t

log = logging.getLogger(__name__)

# Another app that has gone away must not hold a worker open.
TIMEOUT_SECONDS = 10
# Far more than any answer here. A cap because the address is typed by hand, and
# whatever is at it could answer with anything.
LIMIT_BYTES = 5 * 1024 * 1024


class LinkError(Exception):
    """A fetch that did not work. The message is for the person reading the page."""


@dataclass(frozen=True)
class Sibling:
    """One app this one reads from."""

    key: str                      # its settings field under `links:`
    name: str                     # "Stocktake"
    noun: str                     # what its keys reach, "portfolio": also its API's word
    blurb: str                    # what connecting it gets you
    # Ask for everything wanted, and return it. No database: a slow answer would
    # otherwise hold a transaction open, and on SQLite that stops every write.
    fetch: Callable[[Client], Any]
    # Save it. The session is bound to the link's tenant.
    store: Callable[[Any, Any, Any], None]        # (db, link, what fetch returned)
    nouns: str = ""
    # Where somebody goes in that app to make a key, in its own words: this app
    # sends them there, and they are not all in the same place.
    keys: str = "the menu under your name → Settings → API keys"

    @property
    def collection(self) -> str:
        return self.nouns or f"{self.noun}s"


# How often, in the settings page's own terms. Shared by every sibling, so it is
# offered once and only by an app that has one.
REFRESH = Option(
    ("links", "refresh_hours"), "Fetch from linked apps (hours)", "int",
    "How often figures from the other apps are fetched. 0 is only when asked.",
    minimum=0, maximum=168)


def option(sibling: Sibling) -> Option:
    return Option(
        ("links", sibling.key), f"{sibling.name} address", "url",
        f"Where {sibling.name} is, as this server reaches it.", optional=True)


class Client:
    """One app's API, reached with one key."""

    def __init__(self, sibling: Sibling, address: str | None, key: str,
                 remote_id: int | None = None, since: dt.datetime | None = None) -> None:
        if not address:
            raise LinkError(f"{sibling.name} has no address yet. It is set in "
                            "Admin → Settings.")
        self.sibling = sibling
        self._address = address.rstrip("/")
        self._key = key
        self._remote_id = remote_id
        # When this was last fetched. None is never, which is when to ask for
        # what came before today as well.
        self.since = since

    def tenants(self) -> list[dict]:
        """What this key reaches there: `[{id, name}]`."""
        listed = self._ask(self.sibling.collection, {}).get(self.sibling.collection)
        try:
            return [{"id": int(one["id"]), "name": str(one["name"])} for one in listed]
        except (TypeError, KeyError, ValueError):
            raise self._unreadable() from None

    def get(self, path: str, **query) -> dict:
        """One endpoint under /api/v1, about the tenant this link chose. Numbers
        arrive as Decimal: a float is not money."""
        return self._ask(path, {**query, self.sibling.noun: self._remote_id})

    def _ask(self, path: str, query: dict) -> dict:
        query = {name: value for name, value in query.items() if value is not None}
        url = f"{self._address}/api/v1/{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        request = urllib.request.Request(url, headers={
            "Accept": "application/json", "User-Agent": USER_AGENT,
            "Authorization": f"Bearer {self._key}"})
        name = self.sibling.name
        try:
            status, body = _send(request)
        except (OSError, ValueError) as exc:
            log.warning("could not reach %s: %s", name, exc)
            raise LinkError(f"Could not reach {name} at {self._address}.") from exc
        if status == 401:
            raise LinkError(f"{name} doesn't accept that key.")
        if 300 <= status < 400:
            raise LinkError(f"{self._address} answered with a redirect. Is it the right "
                            f"address for {name}?")
        if len(body) > LIMIT_BYTES:
            raise LinkError(f"{name} sent more than this app will read.")
        try:
            answer = json.loads(body, parse_float=Decimal)
        except ValueError:
            answer = None
        if status == 404 and not _detail(answer):
            raise LinkError(f"{name} doesn't offer /{path}. It may need updating.")
        if status >= 400:
            raise LinkError(f"{name} refused: {_detail(answer) or f'error {status}'}.")
        if not isinstance(answer, dict):
            raise self._unreadable()
        return answer

    def _unreadable(self) -> LinkError:
        return LinkError(f"{self._address} answered, but not the way {self.sibling.name} does.")


def _detail(answer) -> str:
    """FastAPI's own reason, when there is one worth repeating."""
    said = answer.get("detail") if isinstance(answer, dict) else None
    return said[:200].rstrip(".") if isinstance(said, str) and said != "Not Found" else ""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the key to an address nobody configured."""

    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirects)


def _send(request: urllib.request.Request) -> tuple[int, bytes]:
    """One request, and whatever came back. Separate so that tests can stand in
    for the other app at exactly this point."""
    try:
        with _opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status, response.read(LIMIT_BYTES + 1)
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, exc.read(LIMIT_BYTES + 1)


# --------------------------------------------------------------------------- #
# Fetching
# --------------------------------------------------------------------------- #

def find(db, key: str):
    """This tenant's link to one app, or None. The session is a bound one."""
    return db.scalar(select(t.Link).where(t.Link.app == key))


def client(shell, sibling: Sibling, link) -> Client:
    return Client(sibling, getattr(shell.settings.links, sibling.key), link.key,
                  link.remote_id, ensure_utc(link.synced_at) if link.synced_at else None)


def _bound(shell, tenant_id: int):
    return tenancy.bind_unchecked(shell.session(), tenant_id)


def offer(shell, ctx) -> str:
    """What a button to connect another app says: only the ones that aren't yet, and
    nothing for somebody who would be refused."""
    if not ctx.is_owner:
        return ""
    with _bound(shell, ctx.active_tenant_id) as db:
        done = set(db.scalars(select(t.Link.app).where(t.Link.remote_id.is_not(None))))
    left = [one.name for key, one in shell.siblings.items() if key not in done]
    return f"Connect {' or '.join(left)}" if left else ""


def sync(shell, tenant_id: int, key: str) -> str | None:
    """Fetch from one app for one tenant. The problem, or None when it worked.

    Three short pieces rather than one transaction, because the middle one waits
    on somebody else's server.
    """
    sibling = shell.siblings[key]
    with _bound(shell, tenant_id) as db:
        link = find(db, key)
        if link is None or link.remote_id is None:
            return f"{sibling.name} isn't connected."
        link.tried_at = dt.datetime.now(dt.timezone.utc)
        made = link.id
        try:
            asking = client(shell, sibling, link)
            problem = None
        except LinkError as exc:
            problem = str(exc)
        db.commit()

    if problem is None:
        try:
            answer = sibling.fetch(asking)
            with _bound(shell, tenant_id) as db:
                link = find(db, key)
                # Disconnected, or connected to something else, while we waited.
                if link is None or link.id != made:
                    return f"{sibling.name} isn't connected."
                sibling.store(db, link, answer)
                link.synced_at = dt.datetime.now(dt.timezone.utc)
                link.problem = None
                db.commit()
        except LinkError as exc:
            problem = str(exc)
        except Exception:
            # A field that is missing, or not what it was: the other app is a
            # different version, or this one is wrong. Either way the page says
            # so, and the log has the traceback.
            log.exception("could not read what %s sent", sibling.name)
            problem = f"{sibling.name} sent something this app couldn't read."

    if problem is not None:
        log.warning("fetching from %s failed: %s", sibling.name, problem)
        with _bound(shell, tenant_id) as db:
            link = find(db, key)
            if link is not None and link.id == made:
                link.problem = problem[:t.Link.problem.type.length]
                db.commit()
    shell.link_runs.record(ok=problem is None)
    return problem


def sync_all(shell) -> dict[str, int]:
    """Every link there is, one after another: they are few, and each may be
    asking the same small server."""
    with tenancy.unscoped_session(shell.session) as db:
        wanted = [(link.tenant_id, link.app) for link in db.scalars(
            select(t.Link).where(t.Link.remote_id.is_not(None)).order_by(t.Link.id))
            if link.app in shell.siblings]
    done = {"worked": 0, "failed": 0}
    for tenant_id, key in wanted:
        done["failed" if sync(shell, tenant_id, key) else "worked"] += 1
    return done
