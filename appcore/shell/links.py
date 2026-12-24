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
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select

from appcore.db import ensure_utc
from appcore.sibling import App, Client, LinkError, explain

from . import tenancy
from .configfile import Option
from .tables import t

log = logging.getLogger(__name__)

# One answer is kept at a time. Two at once, from a double press or a press while the
# hourly fetch runs, each add what they were sent: an app that replaces its rows would
# hold them twice. A lock here is enough, because an application is one process.
_keeping = threading.Lock()


@dataclass(frozen=True, kw_only=True)
class Sibling(App):
    """One app this one reads from."""

    key: str                      # its settings field under `links:`
    blurb: str                    # what connecting it gets you
    # Where somebody goes in that app to make a key, in its own words: they are
    # sent there, and it is not the same place in all of them.
    keys: str = "the menu under your name → Settings → API keys"
    # Ask for everything wanted, and return it. No database: a slow answer would
    # otherwise hold a transaction open, and on SQLite that stops every write.
    fetch: Callable[[Client], Any]
    # Save it. The session is bound to the link's tenant, and no other answer is
    # being saved meanwhile.
    store: Callable[[Any, Any, Any], None]        # (db, link, what fetch returned)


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


# --------------------------------------------------------------------------- #
# Fetching
# --------------------------------------------------------------------------- #

def find(db, key: str):
    """This tenant's link to one app, or None. The session is a bound one."""
    return db.scalar(select(t.Link).where(t.Link.app == key))


def client(shell, sibling: Sibling, key: str, remote_id: int | None = None,
           since: dt.datetime | None = None) -> Client:
    address = getattr(shell.settings.links, sibling.key)
    if not address:
        raise LinkError(f"{sibling.name} has no address yet. It is set in Admin → Settings.")
    return Client(sibling, address, key, remote_id, since)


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
        asked = link.key, link.remote_id
        try:
            asking = client(shell, sibling, link.key, link.remote_id,
                            ensure_utc(link.synced_at) if link.synced_at else None)
            problem = None
        except LinkError as exc:
            problem = str(exc)
        db.commit()

    if problem is None:
        try:
            answer = sibling.fetch(asking)
            with _keeping, _bound(shell, tenant_id) as db:
                link = find(db, key)
                if not _still(link, asked):
                    return f"{sibling.name} isn't connected."
                sibling.store(db, link, answer)
                link.synced_at = dt.datetime.now(dt.timezone.utc)
                link.problem = None
                db.commit()
        except Exception as exc:
            problem = explain(sibling, exc)

    if problem is not None:
        log.warning("fetching from %s failed: %s", sibling.name, problem)
        with _bound(shell, tenant_id) as db:
            link = find(db, key)
            if _still(link, asked):
                link.problem = problem[:t.Link.problem.type.length]
                db.commit()
    shell.link_runs.record(ok=problem is None)
    return problem


def _still(link, asked: tuple) -> bool:
    """Whether what was asked is what this link reads now. It can have been cut, or
    pointed at something else, while the other app was answering."""
    return link is not None and (link.key, link.remote_id) == asked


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
