"""The install: its accounts, its settings, and starting it again.

Site administrators only, every one of them. What belongs to a tenant is in
`members.py`, which its own owner can reach.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging

from fastapi import Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import func, select

from .. import (
    auth,
    configfile,
    database,
    lifecycle,
    logbuffer,
    textfield,
    twofactor,
)
from ..shell import require_admin
from ..tables import RowId, t
from .common import name_or_email

log = logging.getLogger(__name__)

# How many lines the console shows on load. Enough to cover the last restart and
# a failed import; small enough that the panel is a window, not the page.
CONSOLE_LINES = 100


def add(shell) -> None:
    app, settings, words = shell.app, shell.settings, shell.words

    # ----------------------------------------------------------------------- #
    # Accounts
    # ----------------------------------------------------------------------- #

    def sole_memberships(db) -> dict[int, list[str]]:
        """What each person is the ONLY member of.

        Disabling them takes those out of everybody's view: membership is the
        only route in, so one with no member who can sign in is one nobody can
        open — stocktake decisions.md #123. Worth saying before the click.
        """
        alone = (select(t.Member.tenant_id).group_by(t.Member.tenant_id)
                 .having(func.count() == 1))
        out: dict[int, list[str]] = {}
        for user_id, name in db.execute(
                select(t.Member.user_id, t.Tenant.name)
                .join(t.Tenant, t.Tenant.id == t.Member.tenant_id)
                .where(t.Member.tenant_id.in_(alone))):
            out.setdefault(user_id, []).append(name)
        return out

    def accounts_page(request: Request, ctx, db, *, created: str = "", reset: str = "",
                      temp_password: str = "", error: str = "") -> HTMLResponse:
        return shell.render(request, ctx, "users.html", {
            "active_nav": "admin",
            "users": db.scalars(select(t.User).order_by(t.User.id)).all(),
            # Who signs in through a provider, so an administrator deciding who
            # to disable can see which accounts the directory does not control.
            "federated": set(db.scalars(select(t.ExternalIdentity.user_id))),
            "sole_of": sole_memberships(db),
            "created": created, "reset": reset, "temp_password": temp_password,
            "error": error}, status_code=400 if error else 200)

    def somebody(db, user_id: int):
        user = db.get(t.User, user_id)
        if user is None:
            raise HTTPException(404, "no such user")
        return user

    @app.get("/admin/accounts", response_class=HTMLResponse)
    def users_page(request: Request, reset: str = ""):
        with shell.scoped(request) as (ctx, db):
            require_admin(ctx)
            return accounts_page(request, ctx, db, reset="2fa" if reset == "2fa" else "")

    @app.post("/admin/accounts/add")
    async def users_add(request: Request, name: str = Form(...), email: str = Form(...),
                        password: str = Form(...), is_admin: str = Form("")):
        with shell.scoped(request) as (ctx, db):
            require_admin(ctx)
            await auth.verify_csrf(request, db)
            email_l = email.strip().lower()
            error = (auth.email_problem(email_l) or auth.password_problem(password)
                     or textfield.problem(name, t.User.name, "Name"))
            if not error and db.scalar(select(t.User).where(t.User.email == email_l)):
                error = "That email already has an account."
            if error:
                return accounts_page(request, ctx, db, error=error)
            made = t.User(
                email=email_l, name=name_or_email(name, email_l),
                password_hash=await asyncio.to_thread(auth.hash_password, password),
                is_admin=bool(is_admin),
                # They set their own on first login; this one is only a handover.
                must_change_password=True)
            db.add(made)
            db.flush()
            # Everyone starts with one of their own; sharing is opt-in, from the
            # admin page of whichever one wants them.
            own = t.Tenant(name=f"{made.name}'s {words.tenant}"[:80])
            db.add(own)
            db.flush()
            db.add(t.Member(tenant_id=own.id, user_id=made.id, role="owner"))
            # Issued now, but deliberately NOT shown: these are the new user's
            # recovery codes, and an administrator is not who they belong to.
            # `recovery_codes_seen_at` stays NULL, so the banner asks them to
            # generate a set of their own the first time they sign in.
            twofactor.ensure_recovery_codes(db, made)
            db.flush()
            # Rendered, not redirected: a temporary password in a query string
            # would be written to the access log, the browser history and every
            # proxy on the way. Refreshing re-submits and fails harmlessly with
            # "that email already has an account".
            return accounts_page(request, ctx, db, created=email_l, temp_password=password)

    @app.post("/admin/accounts/{user_id}/active")
    async def users_toggle_active(request: Request, user_id: RowId):
        with shell.scoped(request) as (ctx, db):
            require_admin(ctx)
            await auth.verify_csrf(request, db)
            user = somebody(db, user_id)
            if user.id == ctx.user.id:
                raise HTTPException(400, "you can't deactivate yourself")
            user.is_active = not user.is_active
            if not user.is_active:
                auth.destroy_sessions_for(db, user.id)
        return shell.redirect("/admin/accounts")

    @app.post("/admin/accounts/{user_id}/reset")
    async def users_reset(request: Request, user_id: RowId, password: str = Form(...)):
        with shell.scoped(request) as (ctx, db):
            require_admin(ctx)
            await auth.verify_csrf(request, db)
            user = somebody(db, user_id)
            error = auth.password_problem(password)
            if error:
                return accounts_page(request, ctx, db, error=error)
            user.password_hash = await asyncio.to_thread(auth.hash_password, password)
            user.must_change_password = True
            # Their own included, if it is their own: the page below is the last
            # thing this session shows.
            auth.destroy_sessions_for(db, user.id)
            db.flush()
            return accounts_page(request, ctx, db, reset=user.email, temp_password=password)

    @app.post("/admin/accounts/{user_id}/2fa/clear")
    async def users_clear_2fa(request: Request, user_id: RowId):
        """Admin escape hatch for someone who lost their phone AND their codes.

        Sits beside the password reset because it is the same kind of act: an
        administrator vouching for someone out of band. Logged loudly, because
        this removes a security control from another person's account.
        """
        with shell.scoped(request) as (ctx, db):
            require_admin(ctx)
            await auth.verify_csrf(request, db)
            user = somebody(db, user_id)
            twofactor.disable(db, user)
            # Any half-authenticated sessions become unusable; full ones would
            # survive, and shouldn't: the account's security just changed.
            auth.destroy_sessions_for(db, user.id)
            log.warning("admin %s cleared 2FA for user %s", ctx.user.id, user.id)
        return shell.redirect("/admin/accounts?reset=2fa")

    # ----------------------------------------------------------------------- #
    # Settings
    # ----------------------------------------------------------------------- #

    def settings_page(request: Request, ctx, *, saved: str = "", error: str = "",
                      pending: list[str] | None = None) -> HTMLResponse:
        """Values come from the LIVE settings object rather than the file, so the
        page shows what the application is actually using: an environment
        variable beats the file, and a page showing the file would quietly
        disagree with reality."""
        values = {}
        for option in shell.config.options:
            value = configfile.effective(settings, option)
            # Lists reach the template as lists and are joined there; a date has
            # to be a string for `<input type="date">` to select it.
            values[option.name] = value.isoformat() if isinstance(value, dt.date) else value
        return shell.render(request, ctx, "settings.html", {
            "active_nav": "admin",
            "options": shell.config.options,
            "values": values,
            "writable": configfile.writability(),
            "config_path": str(configfile.config_path()),
            "from_environment": {
                option.name: f"APP_{'__'.join(part.upper() for part in option.path)}"
                for option in shell.config.options
                if configfile.overridden_by_environment(option)},
            "fixed": {"app_name": settings.app_name,
                      "database": database.describe(shell.db.current() or settings.database)},
            "saved": saved, "error": error, "pending": pending or [],
            "supervision": lifecycle.supervision(),
            # The console's opening window. Rendered server-side so the panel is
            # useful with scripting off; console.js tails from the last seq.
            "log_lines": logbuffer.recent(CONSOLE_LINES)})

    @app.get("/admin/settings", response_class=HTMLResponse)
    def settings_view(request: Request):
        with shell.scoped(request) as (ctx, _db):
            require_admin(ctx)
            return settings_page(request, ctx)

    def restarting(request: Request, ctx, *, saved: bool) -> HTMLResponse:
        lifecycle.request_stop(f"requested by user {ctx.user.id}")
        return shell.render(request, ctx, "restarting.html", {
            "active_nav": "admin", "saved": saved, "supervision": lifecycle.supervision()})

    @app.post("/admin/settings")
    async def settings_save(request: Request):
        """Write the submitted values back to config.yaml.

        Refused outright when the file is read-only: the page hides the controls
        in that case, so reaching here means the request was made some other way.
        """
        with shell.scoped(request) as (ctx, db):
            require_admin(ctx)
            await auth.verify_csrf(request, db)
            state = configfile.writability()
            if not state.writable:
                raise HTTPException(409, state.reason)

            form = await request.form()
            values, problems = {}, []
            for option in shell.config.options:
                raw = form.get(option.name)
                # An unchecked checkbox submits nothing at all; every other field
                # that is genuinely absent is left alone rather than blanked.
                if raw is None and option.kind != "bool":
                    continue
                try:
                    value = configfile.coerce(option, raw if isinstance(raw, str) else "")
                except ValueError as exc:
                    problems.append(str(exc))
                else:
                    # A browser sends the whole page. In the file a default is a comment
                    # and a line is a decision, so only a change is written down.
                    if value != configfile.effective(settings, option):
                        values[option.name] = value
            if problems:
                return settings_page(request, ctx, error=" ".join(problems))

            shell.config.save(values)
            pending = shell.config.apply_live(settings, values)
            log.info("settings updated by user %d: %s", ctx.user.id, ", ".join(sorted(values)))
            if form.get("restart"):
                return restarting(request, ctx, saved=True)
            return settings_page(request, ctx, saved="1", pending=pending)

    @app.post("/admin/settings/restart")
    async def settings_restart(request: Request):
        """Stop the application, and let whatever started it start it again.

        Offered whether or not the settings are writable: a read-only config file
        is exactly the deployment where changes arrive from elsewhere and need a
        restart to be read.
        """
        with shell.scoped(request) as (ctx, db):
            require_admin(ctx)
            await auth.verify_csrf(request, db)
            return restarting(request, ctx, saved=False)

    @app.get("/admin/logs.json")
    def admin_logs(request: Request, after: int = 0):
        """Log lines newer than `after`, for the Settings page console to tail.

        `after=0` means "the initial window"; the page then sends the highest seq
        it has and gets only what arrived since. That is what lets it keep the
        lines it was first shown instead of replacing them on every poll.
        """
        with shell.scoped(request) as (ctx, _db):
            require_admin(ctx)
            lines = logbuffer.since(after) if after else logbuffer.recent(CONSOLE_LINES)
            return JSONResponse({"lines": [
                {"seq": line.seq, "when": line.when, "level": line.level,
                 "logger": line.logger, "message": line.message}
                for line in lines]})
