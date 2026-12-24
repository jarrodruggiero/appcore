"""Linked apps: connecting one, choosing what to read, and fetching now.

What is shared is the tenant's, so this sits beside its settings on /admin. The
address is the install's, and is set on the Settings tab.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import contextmanager
from typing import Annotated
from urllib.parse import quote_plus

from fastapi import Form, HTTPException, Request
from fastapi.responses import HTMLResponse

from .. import auth, clock, links
from ..shell import require_owner
from ..tables import RowId, t

log = logging.getLogger(__name__)


def add(shell) -> None:
    if not shell.siblings:
        return
    app = shell.app

    def sibling(key: str) -> links.Sibling:
        if key not in shell.siblings:
            raise HTTPException(404, "no such app")
        return shell.siblings[key]

    def connected(db, one: links.Sibling):
        link = links.find(db, one.key)
        if link is None:
            raise HTTPException(404, f"{one.name} isn't connected")
        return link

    def page(request: Request, ctx, db, *, error: str = "", saved: str = "",
             choose: tuple[str, list[dict]] | None = None,
             status_code: int = 200) -> HTMLResponse:
        """`choose` is an app and what its key reaches, when that is more than
        one thing and somebody has to say which."""
        rows = []
        for one in shell.siblings.values():
            link = links.find(db, one.key)
            rows.append({
                "app": one,
                "address": getattr(shell.settings.links, one.key),
                "link": link,
                "synced": clock.local(link.synced_at) if link and link.synced_at else None,
                "choices": choose[1] if choose and choose[0] == one.key else [],
            })
        return shell.render(request, ctx, "linked.html", {
            "active_nav": "admin", "rows": rows, "error": error, "saved": saved,
            "refresh_hours": shell.settings.links.refresh_hours}, status_code=status_code)

    @contextmanager
    def back(request: Request, tenant_id: int):
        """The session again, once the other app has answered: still an owner, and
        still in the same tenant. Another tab can have switched it meanwhile, to one
        this person may only look at."""
        with shell.scoped(request) as (ctx, db):
            if ctx.active_tenant_id != tenant_id:
                raise HTTPException(409, f"You switched {shell.words.tenant} before that was "
                                         "done, so nothing was changed. Try again.")
            require_owner(ctx)
            yield ctx, db

    @app.get("/admin/apps", response_class=HTMLResponse)
    def linked_apps(request: Request, error: str = "", saved: str = ""):
        with shell.scoped(request) as (ctx, db):
            return page(request, ctx, db, error=error, saved=saved)

    async def fetched(tenant_id: int, one: links.Sibling):
        """Fetch now, then back to the page saying how it went."""
        problem = await asyncio.to_thread(links.sync, shell, tenant_id, one.key)
        if problem:
            return shell.redirect("/admin/apps?error=" + quote_plus(problem))
        return shell.redirect(f"/admin/apps?saved={one.key}")

    @app.post("/admin/apps/{key}/connect")
    async def link_connect(request: Request, key: str, api_key: str = Form(...)):
        """Try the key, and keep it only if the other app takes it.

        Saved before a choice is made, when there is one to make, so that the key
        never has to be put back on a page to be posted again.
        """
        one = sibling(key)
        api_key = api_key.strip()
        with shell.scoped(request) as (ctx, db):
            require_owner(ctx)
            await auth.verify_csrf(request, db)
            if not api_key or len(api_key) > t.Link.key.type.length:
                return page(request, ctx, db, error="That doesn't look like an API key.",
                            status_code=400)
            tenant_id, user_id = ctx.active_tenant_id, ctx.user.id
        try:
            reaches = await asyncio.to_thread(links.client(shell, one, api_key).tenants)
            if not reaches:
                raise links.LinkError(f"That key doesn't reach any {one.noun}.")
        except links.LinkError as exc:
            return shell.redirect("/admin/apps?error=" + quote_plus(str(exc)))
        with back(request, tenant_id) as (ctx, db):
            old = links.find(db, one.key)
            if old is not None:
                db.delete(old)
                db.flush()
            chosen = reaches[0] if len(reaches) == 1 else None
            db.add(t.Link(
                tenant_id=tenant_id, app=one.key, key=api_key, created_by=user_id,
                remote_id=chosen["id"] if chosen else None,
                remote_name=chosen["name"][:80] if chosen else None))
            db.flush()
            log.info("%s connected by user %s", one.name, user_id)
            if chosen is None:
                return page(request, ctx, db, choose=(one.key, reaches))
        return await fetched(tenant_id, one)

    @app.post("/admin/apps/{key}/choose")
    async def link_choose(request: Request, key: str,
                          remote_id: Annotated[RowId | None, Form()] = None):
        """Which of the things the key reaches to read. Asked with no answer, it
        shows what there is to choose from."""
        one = sibling(key)
        with shell.scoped(request) as (ctx, db):
            require_owner(ctx)
            await auth.verify_csrf(request, db)
            link = connected(db, one)
            tenant_id = ctx.active_tenant_id
            try:
                asking = links.client(shell, one, link.key)
            except links.LinkError as exc:
                return shell.redirect("/admin/apps?error=" + quote_plus(str(exc)))
        try:
            reaches = await asyncio.to_thread(asking.tenants)
        except links.LinkError as exc:
            return shell.redirect("/admin/apps?error=" + quote_plus(str(exc)))
        with back(request, tenant_id) as (ctx, db):
            # Named from what the other app just said, never from the form.
            chosen = next((r for r in reaches if r["id"] == remote_id), None)
            if chosen is None:
                return page(request, ctx, db, choose=(one.key, reaches))
            link = connected(db, one)
            if link.remote_id != chosen["id"]:
                link.synced_at = None          # nothing of this one's has been
            link.remote_id, link.remote_name = chosen["id"], chosen["name"][:80]
        return await fetched(tenant_id, one)

    @app.post("/admin/apps/{key}/sync")
    async def link_sync(request: Request, key: str):
        one = sibling(key)
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            if not ctx.can_write:
                raise HTTPException(403, "you have read-only access here")
            tenant_id = ctx.active_tenant_id
        return await fetched(tenant_id, one)

    @app.post("/admin/apps/{key}/disconnect")
    async def link_disconnect(request: Request, key: str):
        """Forget the key. What was fetched with it stays, as it was."""
        one = sibling(key)
        with shell.scoped(request) as (ctx, db):
            require_owner(ctx)
            await auth.verify_csrf(request, db)
            link = links.find(db, one.key)
            if link is not None:
                db.delete(link)
                log.info("%s disconnected by user %s", one.name, ctx.user.id)
        return shell.redirect("/admin/apps")
