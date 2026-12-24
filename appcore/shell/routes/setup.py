"""First run: the setup wizard — the HTTP half of `wizard.py`.

EVERY route here must open with `step(request, ...)`: /setup/ is public, so one
without that call is a route anybody can post to (stocktake decisions.md #92).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
from urllib.parse import quote_plus

from fastapi import Form, HTTPException, Request
from fastapi.responses import HTMLResponse

from .. import (
    auth,
    clock,
    configfile,
    database,
    lifecycle,
    textfield,
    twofactor,
    wizard,
)
from ..tables import t
from .common import confirm_problem, name_or_email
from .profile import enrolment

log = logging.getLogger(__name__)

URLS = {
    "welcome": "/setup", "database": "/setup/database", "account": "/setup/profile",
    "recovery": "/setup/recovery", "2fa": "/setup/2fa", "tenant": "/setup/first",
    "features": "/setup/features", "environment": "/setup/environment",
    "finish": "/setup/finish",
}

# The steps that close the moment an account exists: they run before there is a
# session, and `step` sends anyone arriving later to /login. Offering one as a
# destination is offering a loop.
_CLOSED_ONCE_SIGNED_IN = ("welcome", "database", "account")


class Refused(Exception):
    """A step that no longer applies, carrying where to go instead."""

    def __init__(self, response):
        self.response = response


def previous_url(rail: list[dict], *, closed: tuple[str, ...]) -> str | None:
    """The nearest step before the active one that can still be entered.

    A wizard whose only way back is the browser button is one where noticing a
    mistake on the summary means starting again. `closed` is passed rather than
    read from the constant because those steps are shut ONCE SIGNED IN and not
    before.
    """
    seen: list[str] = []
    for entry in rail:
        if entry["state"] == "active":
            break
        seen.append(entry["key"])
    for key in reversed(seen):
        if key not in closed:
            return URLS[key]
    return None


def add(shell) -> None:
    app, settings, run = shell.app, shell.settings, shell.wizard
    default_path = f"/data/{settings.app_name}.db"

    def step(request: Request, name: str):
        """Gate one wizard step, returning the auth context for the later ones.

        The rule is per-step rather than one blanket check, because the steps are
        open at different times and for different reasons:

        * `welcome` and `database` are open only while there is no account. They
          run without a session, because there is nowhere to keep one.
        * `account` is the same, plus it needs a database to write to.
        * everything after needs a live session AND a wizard in progress. That
          second half is what closes these pages afterwards: `finish` discards
          the draft, and a restart has none.
        """
        if name in _CLOSED_ONCE_SIGNED_IN:
            if shell.accounts_exist():
                raise Refused(shell.redirect("/login"))
            if name == "account" and not shell.db.is_ready():
                raise Refused(shell.redirect("/setup"))
            return None

        if not run.in_progress():
            raise Refused(shell.redirect("/" if shell.accounts_exist() else "/setup"))
        # A step this run does not offer is not enterable by typing its URL
        # either, or the rail describes a flow the router disagrees with.
        if name in run.skipped() or name not in run.keys:
            raise Refused(shell.redirect(shell.wizard_url()))
        db = shell.session()
        try:
            ctx = auth.load_auth(request, db)
        finally:
            db.close()
        if ctx is None:
            raise Refused(shell.redirect("/login"))
        return ctx

    def page(request: Request, name: str, extra: dict, *, ctx=None) -> HTMLResponse:
        """Render a step with the rail, the CSRF token and the chrome it needs."""
        token = ctx.session.csrf_token if ctx else auth.ensure_pre_auth_csrf(request)
        rail = run.progress(name, skip=skipped() | run.skipped())
        resp = shell.templates.TemplateResponse(
            request, f"setup_{name}.html",
            {
                "auth": None,          # the wizard never draws the app's navigation
                "csrf": token,
                "step": name,
                "steps": rail,
                "wizard_back": previous_url(
                    rail, closed=_CLOSED_ONCE_SIGNED_IN if shell.accounts_exist() else ()),
                "error": None,
                **extra,
            })
        if ctx is None:
            shell.set_pre_auth_csrf(resp, token)
        return resp

    def skipped() -> set[str]:
        """Steps this deployment will not be shown."""
        skip = set()
        if database.source(settings).configured:
            skip.add("database")
        if not configfile.creatable().writable:
            # Neither of these can be saved, so neither is offered: a form that
            # discards what you type is worse than one that is not there.
            skip |= {"environment", "features"}
        return skip

    def after(name: str) -> str:
        """The step that follows this one here. Derived, because a hardcoded
        target is how a step gets skipped by the link that led to it."""
        skip = skipped() | run.skipped()
        rest = run.keys[run.keys.index(name) + 1:]
        return URLS[next(key for key in rest if key not in skip)]

    @app.exception_handler(Refused)
    async def refused(request: Request, exc: Refused):
        return exc.response

    # --- welcome ----------------------------------------------------------- #

    @app.get("/setup", response_class=HTMLResponse)
    def setup_welcome(request: Request):
        step(request, "welcome")
        source = database.source(settings)
        # A configured database is TESTED here, not merely reported as present.
        # Finding out on this page beats finding out three steps later with an
        # account half-created.
        return page(request, "welcome", {
            "db_source": source,
            "db_description": database.describe(settings.database) if source.configured else None,
            "db_probe": database.probe(settings.database) if source.configured else None,
            "config_path": str(configfile.config_path()),
            "config_writable": configfile.creatable(),
        })

    @app.post("/setup")
    async def setup_welcome_next(request: Request):
        step(request, "welcome")
        await auth.verify_pre_auth_csrf(request)
        run.draft().completed("welcome")
        # Configured but not connected is a connection that failed at boot.
        # Saying so beats an account form that cannot save anything.
        if not database.source(settings).configured or not shell.db.is_ready():
            return shell.redirect("/setup/database")
        return shell.redirect("/setup/profile")

    # --- the database ------------------------------------------------------- #

    @app.get("/setup/database", response_class=HTMLResponse)
    def setup_database(request: Request):
        step(request, "database")
        source = database.source(settings)
        if source.configured and shell.db.is_ready():
            return shell.redirect("/setup/profile")
        return page(request, "database", {
            "db_source": source,
            "db_description": database.describe(settings.database) if source.configured else None,
            "default_path": settings.database.path or default_path,
            "tested": "", "tested_ok": False, "form": {},
        })

    def database_from_form(form):
        """Build settings from the submitted form, raising ValueError to show."""
        kind = (form.get("kind") or "sqlite").strip()
        if kind == "sqlite":
            return wizard.sqlite_settings(str(form.get("path") or ""), default_path)
        return wizard.postgres_settings(
            host=str(form.get("host") or ""), port=str(form.get("port") or "5432"),
            name=str(form.get("name") or ""), user=str(form.get("user") or ""),
            password=str(form.get("password") or ""))

    def database_page(request: Request, form, message: str, ok: bool) -> HTMLResponse:
        """Redraw the step keeping what was typed: losing a host and port
        someone just worked out, because the password was wrong, is its own small
        cruelty.

        The password is dropped here rather than carried. That is the second of
        two layers: the template's password input has no `value` either.
        """
        return page(request, "database", {
            "db_source": database.source(settings), "db_description": None,
            "default_path": settings.database.path or default_path,
            "tested": message, "tested_ok": ok,
            "form": {k: v for k, v in form.items() if k not in ("_csrf", "password")},
        })

    @app.post("/setup/database/test")
    async def setup_database_test(request: Request):
        """Connect and report, writing nothing. The whole point of the button."""
        step(request, "database")
        await auth.verify_pre_auth_csrf(request)
        form = await request.form()
        try:
            chosen = database_from_form(form)
        except ValueError as exc:
            return database_page(request, form, str(exc), False)
        # Off the event loop: anybody can press this before the first account
        # exists, and a slow server would otherwise stop every other request.
        result = await asyncio.to_thread(database.probe, chosen)
        return database_page(request, form, result.detail, result.ok)

    @app.post("/setup/database")
    async def setup_database_save(request: Request):
        """Connect for real: migrate, build the session factory, and remember the
        choice so the last step can write it to the config file.

        Probed first even though connecting would fail anyway: the probe's
        explanation is the one worth reading.
        """
        step(request, "database")
        await auth.verify_pre_auth_csrf(request)
        form = await request.form()
        try:
            chosen = database_from_form(form)
        except ValueError as exc:
            return database_page(request, form, str(exc), False)
        result = await asyncio.to_thread(database.probe, chosen)
        if not result.ok:
            return database_page(request, form, result.detail, False)
        try:
            await asyncio.to_thread(shell.db.connect, chosen)
        except Exception as exc:
            log.exception("wizard could not connect the chosen database")
            return database_page(
                request, form, f"Connected, but preparing the database failed: {exc}", False)
        current = run.draft()
        current.database = chosen
        current.completed("database")
        return shell.redirect("/setup/profile")

    # --- the account -------------------------------------------------------- #

    @app.get("/setup/profile", response_class=HTMLResponse)
    def setup_account(request: Request):
        step(request, "account")
        return page(request, "account", {
            "db_description": database.describe(shell.db.current() or settings.database),
            "want_2fa": run.draft().want_2fa,
        })

    @app.post("/setup/profile")
    async def setup_account_create(
        request: Request,
        name: str = Form(...),
        email: str = Form(...),
        password: str = Form(...),
        want_2fa: str = Form(""),
    ):
        step(request, "account")
        await auth.verify_pre_auth_csrf(request)
        current = run.draft()
        current.want_2fa = bool(want_2fa)
        problem = (auth.password_problem(password) or await confirm_problem(request, password)
                   or auth.email_problem(email) or textfield.problem(name, t.User.name, "Name"))
        if problem:
            return page(request, "account", {
                "db_description": database.describe(shell.db.current() or settings.database),
                "error": problem, "want_2fa": current.want_2fa,
                "typed": {"name": name, "email": email},
            })
        with shell.anon() as db:
            if shell.users_exist(db):
                raise HTTPException(403, "setup is already completed")
            user = t.User(
                email=email.strip().lower(), name=name_or_email(name, email),
                password_hash=await asyncio.to_thread(auth.hash_password, password),
                is_admin=True)  # the bootstrap account manages the others
            db.add(user)
            db.flush()
            # Named now and renamed on its own step. Created here because a
            # session needs one to be scoped to, and because an abandoned wizard
            # should still leave a working install.
            tenant = t.Tenant(name=f"{user.name}'s {shell.words.tenant}"[:80])
            db.add(tenant)
            db.flush()
            db.add(t.Member(tenant_id=tenant.id, user_id=user.id, role="owner"))
            db.flush()
            twofactor.ensure_recovery_codes(db, user)
            raw = auth.create_session(db, user, settings, active_tenant_id=tenant.id,
                                      ip=auth.client_ip(request),
                                      user_agent=request.headers.get("user-agent"))
        current.completed("account")
        current.tenant_name = tenant.name
        resp = shell.redirect("/setup/recovery")
        shell.set_session_cookie(resp, raw)
        return resp

    # --- recovery codes ----------------------------------------------------- #

    @app.get("/setup/recovery", response_class=HTMLResponse)
    def setup_recovery(request: Request):
        """The codes, shown once, before the second factor is even offered.

        This order is the point. They are what makes skipping 2FA survivable,
        and they are the whole of account recovery for an app with no reset
        email, so they come first.
        """
        ctx = step(request, "recovery")
        current = run.draft()
        with shell.scoped(request) as (inner, db):
            # Issued once for the whole wizard. A reload or a step back
            # re-renders the same list.
            if not current.recovery_codes:
                current.recovery_codes = twofactor.generate_recovery_codes(db, inner.user)
                inner.user.recovery_codes_seen_at = dt.datetime.now(dt.timezone.utc)
                db.flush()
        current.completed("recovery")
        return page(request, "recovery", {
            "codes": current.recovery_codes, "totp_on": False,
            "continue_url": after("recovery"),
        }, ctx=ctx)

    # --- two-factor --------------------------------------------------------- #

    @app.get("/setup/2fa", response_class=HTMLResponse)
    def setup_twofactor(request: Request, error: str = ""):
        """Offered only when the account step asked for it. Same ceremony as
        `/profile/2fa`, including resuming an enrolment already in progress."""
        ctx = step(request, "2fa")
        with shell.scoped(request) as (inner, db):
            enrol = enrolment(shell, db, inner.user)
        return page(request, "2fa", {
            "error": error or None, "secret": enrol["secret"], "qr": enrol["qr"]}, ctx=ctx)

    @app.post("/setup/2fa")
    async def setup_twofactor_enable(request: Request, code: str = Form(...)):
        step(request, "2fa")
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            # The pending secret on the row, never one posted with the form.
            secret = ctx.user.totp_secret
            if not twofactor.accept_code(db, ctx.user, code):
                return shell.redirect("/setup/2fa?error=" + quote_plus(
                    "That code isn't right — check the app and try again."))
            # Does NOT reissue recovery codes: they were handed out on the
            # previous step and belong to the account, not to this factor.
            twofactor.enable(db, ctx.user, secret)
            log.info("2FA enabled for user %s during setup", ctx.user.id)
        run.draft().completed("2fa")
        return shell.redirect(after("2fa"))

    @app.post("/setup/2fa/skip")
    async def setup_twofactor_skip(request: Request):
        """Not a dead end: somebody who cannot reach their phone right now would
        otherwise be stuck on a step they asked for. Clearing the flag also
        takes it out of the rail."""
        step(request, "2fa")
        with shell.scoped(request) as (_ctx, db):
            await auth.verify_csrf(request, db)
        run.draft().want_2fa = False
        return shell.redirect(after("2fa"))

    # --- the first tenant ---------------------------------------------------- #

    def tenant_page(request: Request, ctx, error: str, typed=None) -> HTMLResponse:
        current = run.draft()
        with shell.scoped(request) as (inner, db):
            tenant = db.get(t.Tenant, inner.active_tenant_id)
            extra = shell.tenant_context(db, tenant)
        typed = typed or {}
        return page(request, "tenant", {
            "error": error or None,
            "name": typed.get("name") or current.tenant_name,
            "timezone": typed.get("timezone") or current.timezone or settings.timezone,
            "zones": wizard.timezones(), "typed": typed, **extra,
        }, ctx=ctx)

    @app.get("/setup/first", response_class=HTMLResponse)
    def setup_tenant(request: Request):
        return tenant_page(request, step(request, "tenant"), "")

    @app.post("/setup/first")
    async def setup_tenant_save(request: Request, name: str = Form(""),
                                timezone: str = Form(...)):
        ctx = step(request, "tenant")
        form = await request.form()
        problem = (textfield.problem(name, t.Tenant.name, "Name")
                   or wizard.timezone_problem(timezone))
        if not name.strip():
            problem = f"Give the {shell.words.tenant} a name."
        if not problem:
            with shell.scoped(request) as (inner, db):
                await auth.verify_csrf(request, db)
                tenant = db.get(t.Tenant, inner.active_tenant_id)
                problem = shell.tenant_form(db, tenant, form) if shell.tenant_form else None
                if problem:
                    db.rollback()
                else:
                    tenant.name = name.strip()
        if problem:
            return tenant_page(request, ctx, problem, typed=form)
        current = run.draft()
        current.tenant_name = name.strip()
        current.timezone = timezone.strip()
        current.completed("tenant")
        # The timezone decides what "today" means everywhere, so it applies now
        # rather than at the restart.
        settings.timezone = current.timezone
        clock.configure(current.timezone)
        return shell.redirect(after("tenant"))

    # --- optional features -------------------------------------------------- #

    @app.get("/setup/features", response_class=HTMLResponse)
    def setup_features(request: Request):
        """Everything defaults ON, and the page says these can change later: a
        first-run wizard is the worst moment to ask what somebody will want."""
        ctx = step(request, "features")
        return page(request, "features", {
            "features": shell.features.all, "chosen": run.draft().features}, ctx=ctx)

    @app.post("/setup/features")
    async def setup_features_save(request: Request):
        """A checkbox that is off is simply absent from the submission, so every
        declared feature not named was unticked."""
        step(request, "features")
        with shell.scoped(request) as (_, db):
            await auth.verify_csrf(request, db)
        ticked = set((await request.form()).getlist("feature"))
        current = run.draft()
        current.features = {one.key: (one.key in ticked) for one in shell.features.all}
        current.completed("features")
        return shell.redirect(after("features"))

    # --- environment -------------------------------------------------------- #

    @app.get("/setup/environment", response_class=HTMLResponse)
    def setup_environment(request: Request, error: str = ""):
        ctx = step(request, "environment")
        current = run.draft()
        return page(request, "environment", {
            "error": error or None,
            "proxies": "\n".join(current.trusted_proxies),
            "external_url": current.external_url or "",
            "siblings": tuple(shell.siblings.values()),
            "links": current.links,
        }, ctx=ctx)

    @app.post("/setup/environment")
    async def setup_environment_save(request: Request, trusted_proxies: str = Form(""),
                                     external_url: str = Form("")):
        step(request, "environment")
        with shell.scoped(request) as (_, db):
            await auth.verify_csrf(request, db)
        form = await request.form()
        current = run.draft()
        try:
            current.trusted_proxies = wizard.parse_proxies(trusted_proxies)
            wizard.parse_external_url(external_url)   # validated, kept raw
            for one in shell.siblings.values():
                address = wizard.parse_external_url(str(form.get(f"link-{one.key}") or ""))
                current.links[one.key] = address.url if address else ""
        except ValueError as exc:
            return shell.redirect("/setup/environment?error=" + quote_plus(str(exc)))
        current.external_url = external_url.strip() or None
        current.completed("environment")
        return shell.redirect(after("environment"))

    # --- finish -------------------------------------------------------------- #

    @app.get("/setup/finish", response_class=HTMLResponse)
    def setup_finish(request: Request, error: str = ""):
        ctx = step(request, "finish")
        current = run.draft()
        values = wizard.config_values(current)
        # Only what the file does not already provide, so somebody who wrote
        # their own config.yaml is not told to set values it already has.
        outstanding = configfile.not_yet_provided(values)
        return page(request, "finish", {
            "error": error or None,
            "yaml": configfile.render(wizard.without_secrets(values)),
            "outstanding_yaml": configfile.render(outstanding) if outstanding else "",
            "config_path": str(configfile.config_path()),
            "config_writable": configfile.creatable(),
            "restart_for": wizard.needs_restart(current),
            "supervision": lifecycle.supervision(),
            "external_url": current.external_url,
        }, ctx=ctx)

    @app.post("/setup/finish")
    async def setup_finish_save(request: Request):
        """Write the config, then either land on the front page or on the page
        that carries you across a restart."""
        step(request, "finish")
        with shell.scoped(request) as (_, db):
            await auth.verify_csrf(request, db)
        current = run.draft()
        if configfile.creatable().writable:
            try:
                shell.config.write_tree(wizard.config_values(current))
            except OSError as exc:
                log.exception("wizard could not write the config file")
                return shell.redirect("/setup/finish?error=" + quote_plus(
                    f"Could not write {configfile.config_path()}: {exc}"))
        # What the running app can take without a restart, it takes now.
        for key, on in current.features.items():
            setattr(settings.features, key, on)
        for key, address in current.links.items():
            setattr(settings.links, key, address or None)

        wants_restart = bool(wizard.needs_restart(current))
        # Their own external URL if they gave one: the app may be about to become
        # unreachable at the address they are using.
        url = wizard.parse_external_url(current.external_url)
        target = url.url + "/" if url is not None else "/"
        run.discard()
        if not (wants_restart and lifecycle.supervision().restarts):
            return shell.redirect(target)
        # Rendered, THEN the stop is requested: the other order sends a SIGTERM
        # before the browser has the page telling it what is happening.
        resp = shell.templates.TemplateResponse(
            request, "setup_restarting.html",
            {"auth": None, "target": target, "supervision": lifecycle.supervision()})
        lifecycle.request_stop("setup wizard finished")
        return resp
