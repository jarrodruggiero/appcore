"""What is shared: its settings, the people in it, and inviting more of them."""

from __future__ import annotations

import asyncio
import logging
from typing import Annotated
from urllib.parse import quote_plus

from fastapi import Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from appcore.db import ensure_utc

from .. import auth, invites, textfield, twofactor
from ..shell import require_owner
from ..tables import MEMBER_ROLES, RowId, t
from .common import (
    back_to_referer,
    confirm_problem,
    name_or_email,
    oidc_context,
    remember_tenant,
)

log = logging.getLogger(__name__)


def add(shell) -> None:
    app, settings, words = shell.app, shell.settings, shell.words

    def tenant_page(request: Request, ctx, db: DbSession, *, error: str = "",
                    typed=None, status_code: int = 200, new_invite: str = "") -> HTMLResponse:
        """The admin page of whatever is open. `typed` is a refused settings
        form's own values, shown in place of the stored ones; `new_invite` the
        token just issued, the one time it can be shown."""
        rows = db.execute(
            select(t.Member, t.User)
            .join(t.User, t.User.id == t.Member.user_id)
            .where(t.Member.tenant_id == ctx.active_tenant_id)
            .order_by(t.Member.role, t.User.name)
        ).all()
        # Only people with an account can be added; accounts are created by an
        # app admin, or by an invitation.
        already = {user.id for (_, user) in rows}
        tenant = db.get(t.Tenant, ctx.active_tenant_id)
        # The full link to send. Built from the request, because the external URL
        # is not stored anywhere. Behind a proxy that means it is right only when
        # `trusted_proxies` is set, as every other absolute URL here is.
        link = f"{str(request.base_url).rstrip('/')}/invite/{new_invite}" if new_invite else ""
        return shell.render(request, ctx, "members.html", {
            "tenant": tenant,
            "active_nav": "admin",
            "rows": rows,
            "candidates": [
                user for user in db.scalars(
                    select(t.User).where(t.User.is_active.is_(True)).order_by(t.User.name))
                if user.id not in already],
            "roles": MEMBER_ROLES,
            "role_blurbs": words.role_blurbs,
            "invitations": [
                {"id": row.id, "role": row.role, "state": invites.state(row),
                 "created": ensure_utc(row.created_at)}
                for row in invites.outstanding(db, ctx.active_tenant_id)],
            # Shown once, straight after issuing: it is a credential, and the
            # database keeps only its hash.
            "new_invite": link,
            "error": error,
            "typed": typed or {},
            **shell.tenant_context(db, tenant),
        }, status_code=status_code)

    @app.get("/admin", response_class=HTMLResponse)
    def members_page(request: Request, error: str = ""):
        with shell.scoped(request) as (ctx, db):
            return tenant_page(request, ctx, db, error=error)

    # ----------------------------------------------------------------------- #
    # The one that is open: which, its settings, and starting another
    # ----------------------------------------------------------------------- #

    @app.post("/switch")
    async def tenant_switch(request: Request, tenant_id: Annotated[RowId, Form()]):
        """Change which one this session acts in.

        The id is validated against the user's own memberships: a forged form
        value can't move the session into someone else's.
        """
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            if tenant_id not in {m.tenant_id for m in ctx.memberships}:
                raise HTTPException(403, f"you're not a member of that {words.tenant}")
            ctx.session.active_tenant_id = tenant_id
        resp = shell.redirect(back_to_referer(request))
        remember_tenant(shell, resp, tenant_id)
        return resp

    @app.post("/admin")
    async def tenant_settings(request: Request, name: str = Form(...)):
        """Rename it, and save whatever settings of its own the app keeps on it
        (`Shell(tenant_form=...)`)."""
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            require_owner(ctx)
            form = await request.form()
            tenant = db.get(t.Tenant, ctx.active_tenant_id)
            problem = (f"A {words.tenant} needs a name." if not name.strip()
                       else textfield.problem(name, t.Tenant.name, "Name"))
            if not problem and shell.tenant_form:
                problem = shell.tenant_form(db, tenant, form)
            if problem:
                # The page again, holding what was typed, with the reason on it.
                db.rollback()
                return tenant_page(request, ctx, db, error=problem, typed=form,
                                   status_code=400)
            tenant.name = name.strip()
        return shell.redirect("/admin")

    @app.post("/admin/new")
    async def tenant_new(request: Request, name: str = Form(...)):
        # Not `scoped`: this is the way out for somebody who belongs to nothing.
        with shell.anon() as db:
            ctx = auth.load_auth(request, db)
            await auth.verify_csrf(request, db)
            label = name.strip()
            if problem := ("Give it a name." if not label
                           else textfield.problem(label, t.Tenant.name, "Name")):
                raise HTTPException(400, problem)
            tenant = t.Tenant(name=label)
            db.add(tenant)
            db.flush()
            db.add(t.Member(tenant_id=tenant.id, user_id=ctx.user.id, role="owner"))
            ctx.session.active_tenant_id = opened = tenant.id
        resp = shell.redirect("/admin")
        remember_tenant(shell, resp, opened)
        return resp

    # ----------------------------------------------------------------------- #
    # Who is in it
    # ----------------------------------------------------------------------- #

    def member_of_this(db: DbSession, ctx, member_id: int):
        member = db.get(t.Member, member_id)
        if member is None or member.tenant_id != ctx.active_tenant_id:
            raise HTTPException(404, "no such member")
        return member

    @app.post("/admin/members/add")
    async def members_add(request: Request, user_id: Annotated[RowId, Form()],
                          role: str = Form("member")):
        with shell.scoped(request) as (ctx, db):
            require_owner(ctx)
            await auth.verify_csrf(request, db)
            if role not in MEMBER_ROLES:
                raise HTTPException(400, "unknown role")
            if db.get(t.User, user_id) is None:
                raise HTTPException(404, "no such account")
            existing = db.scalar(select(t.Member).where(
                t.Member.tenant_id == ctx.active_tenant_id, t.Member.user_id == user_id))
            if existing is not None:
                return shell.redirect("/admin?error=Already+a+member")
            db.add(t.Member(tenant_id=ctx.active_tenant_id, user_id=user_id, role=role))
        return shell.redirect("/admin")

    @app.post("/admin/members/{member_id}/role")
    async def members_role(request: Request, member_id: RowId, role: str = Form(...)):
        with shell.scoped(request) as (ctx, db):
            require_owner(ctx)
            await auth.verify_csrf(request, db)
            if role not in MEMBER_ROLES:
                raise HTTPException(400, "unknown role")
            member = member_of_this(db, ctx, member_id)
            if member.user_id == ctx.user.id and role != "owner":
                # Losing your own ownership could leave nobody with it.
                return shell.redirect("/admin?error=Hand+ownership+over+first")
            member.role = role
        return shell.redirect("/admin")

    @app.post("/admin/members/{member_id}/remove")
    async def members_remove(request: Request, member_id: RowId,
                             delete_tenant: str = Form("")):
        """Remove somebody, or — when they are the last one — delete the whole
        thing.

        The two are one action because they are one decision. Removing the only
        member would leave something nobody can reach: membership is the only
        route in, so it would still hold every record and be invisible to
        everybody, admins included. Offering the deletion here is what stops that
        state being reachable by accident — stocktake decisions.md #123.
        """
        with shell.scoped(request) as (ctx, db):
            require_owner(ctx)
            await auth.verify_csrf(request, db)
            member = member_of_this(db, ctx, member_id)
            members, owners = db.execute(
                select(func.count(), func.count().filter(t.Member.role == "owner"))
                .select_from(t.Member)
                .where(t.Member.tenant_id == ctx.active_tenant_id)
            ).one()
            needs_owner = "/admin?error=" + quote_plus(f"A {words.tenant} needs an owner")

            if members <= 1:
                if delete_tenant.lower() not in ("1", "true", "on", "yes"):
                    return shell.redirect(needs_owner)
                log.info("%s %s deleted by user %s", words.tenant,
                         ctx.active_tenant_id, ctx.user.id)
                # Everything it holds goes with it. The session is left alone:
                # `load_auth` already falls back when its active one is not among
                # your memberships, on every request rather than only this one.
                db.delete(db.get(t.Tenant, ctx.active_tenant_id))
                db.flush()
                return shell.redirect("/")

            if member.role == "owner" and owners <= 1:
                return shell.redirect(needs_owner)
            db.delete(member)
        return shell.redirect("/admin")

    # ----------------------------------------------------------------------- #
    # Invitations
    # ----------------------------------------------------------------------- #

    @app.post("/admin/invite")
    async def members_invite(request: Request, role: str = Form("member")):
        """Issue a link. Shown once, in the response, because it is a credential."""
        with shell.scoped(request) as (ctx, db):
            require_owner(ctx)
            await auth.verify_csrf(request, db)
            try:
                token = invites.create(db, tenant_id=ctx.active_tenant_id, role=role,
                                       created_by=ctx.user.id)
            except invites.InviteError as exc:
                return shell.redirect("/admin?error=" + quote_plus(str(exc)))
            log.info("invite issued for %s %s by user %s", words.tenant,
                     ctx.active_tenant_id, ctx.user.id)
            # In THIS response, never an address: in a redirect's query string
            # the link would go into browser history and the proxy's access log.
            return tenant_page(request, ctx, db, new_invite=token)

    @app.post("/admin/invite/{invite_id}/revoke")
    async def members_invite_revoke(request: Request, invite_id: RowId):
        with shell.scoped(request) as (ctx, db):
            require_owner(ctx)
            await auth.verify_csrf(request, db)
            invites.revoke(db, invite_id=invite_id, tenant_id=ctx.active_tenant_id)
        return shell.redirect("/admin")

    # ----------------------------------------------------------------------- #
    # Accepting one. Public, because the whole point is somebody who has no
    # account yet: the token in the URL is the only authorisation, and it is
    # checked on every one of these.
    # ----------------------------------------------------------------------- #

    def invitation(request: Request, token: str, *, error: str = "", ctx=None,
                   typed: dict | None = None) -> HTMLResponse:
        csrf = ctx.session.csrf_token if ctx else auth.ensure_pre_auth_csrf(request)
        with shell.anon() as db:
            try:
                invite = invites.lookup(db, token)
            except invites.InviteError as exc:
                return shell.templates.TemplateResponse(
                    request, "invite.html",
                    {"auth": None, "csrf": csrf, "refused": str(exc), "invite": None,
                     "token": token},
                    status_code=410)
            detail = {"tenant": db.get(t.Tenant, invite.tenant_id).name, "role": invite.role}
        resp = shell.templates.TemplateResponse(
            request, "invite.html",
            {"auth": ctx, "csrf": csrf, "refused": None, "invite": detail, "token": token,
             "error": error or None, "typed": typed, **oidc_context(shell)})
        if ctx is None:
            shell.set_pre_auth_csrf(resp, csrf)
        return resp

    @app.get("/invite/{token}", response_class=HTMLResponse)
    def invite_page(request: Request, token: str):
        with shell.anon() as db:
            ctx = auth.load_auth(request, db)
        return invitation(request, token, ctx=ctx)

    @app.post("/invite/{token}/accept")
    async def invite_accept(request: Request, token: str):
        """Join with the account already signed in."""
        with shell.anon() as db:
            await auth.verify_csrf(request, db)
            ctx = auth.load_auth(request, db)
            if ctx is None:
                raise HTTPException(401, "session expired — reload and log in")
            try:
                invite = invites.accept(db, token, ctx.user)
            except invites.InviteError as exc:
                return invitation(request, token, error=str(exc), ctx=ctx)
            ctx.session.active_tenant_id = joined = invite.tenant_id
            log.info("invite accepted by existing user %s", ctx.user.id)
        resp = shell.redirect("/")
        remember_tenant(shell, resp, joined)
        return resp

    @app.post("/invite/{token}/signup")
    async def invite_signup(request: Request, token: str, name: str = Form(...),
                            email: str = Form(...), password: str = Form(...)):
        """Create an account and join, in one step.

        The invite is the whole of the authorisation: nobody may sign up here
        without one, which is what stops a public instance growing accounts.
        """
        await auth.verify_pre_auth_csrf(request)
        typed = {"name": name, "email": email}
        problem = (auth.password_problem(password) or await confirm_problem(request, password)
                   or auth.email_problem(email) or textfield.problem(name, t.User.name, "Name"))
        if problem:
            return invitation(request, token, error=problem, typed=typed)
        email_l = email.strip().lower()
        with shell.anon() as db:
            try:
                invites.lookup(db, token)
            except invites.InviteError as exc:
                return invitation(request, token, error=str(exc))
            if db.scalar(select(t.User).where(t.User.email == email_l)) is not None:
                return invitation(request, token, typed=typed, error=(
                    "That email already has an account. Sign in, then open this link "
                    "again."))
            user = t.User(email=email_l, name=name_or_email(name, email_l),
                          password_hash=await asyncio.to_thread(auth.hash_password, password))
            db.add(user)
            db.flush()
            # Issued but NOT shown: the banner asks them to save a set of their
            # own on first sign-in, exactly as for an admin-created account.
            twofactor.ensure_recovery_codes(db, user)
            invite = invites.accept(db, token, user)
            joined = invite.tenant_id
            raw = auth.create_session(db, user, settings, active_tenant_id=joined,
                                      ip=auth.client_ip(request),
                                      user_agent=request.headers.get("user-agent"))
            log.info("invite accepted by new user %s", user.id)
        resp = shell.redirect("/")
        shell.set_session_cookie(resp, raw)
        remember_tenant(shell, resp, joined)
        return resp
