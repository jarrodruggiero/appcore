"""Signing in and out, and how long that lasts.

Three ways in — a password, a passkey, an identity provider — and one way back
when the password is gone. They share `landing_tenant`, so where a sign-in lands
does not depend on which one was used.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
from urllib.parse import quote_plus

from fastapi import Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from sqlalchemy import select

from appcore import oidc
from appcore.db import ensure_utc

from .. import auth, federation, invites, metrics, navigation, passkeys, twofactor
from ..tables import t
from .common import (
    landing_tenant,
    oidc_context,
    passkeys_usable,
    remember_tenant,
)

log = logging.getLogger(__name__)

# How long a trip to the identity provider may take. The row it names expires on
# the same clock; this is only the cookie half.
OIDC_STATE_SECONDS = int(federation.STATE_TTL.total_seconds())


def add(shell) -> None:
    app, settings = shell.app, shell.settings
    state_cookie = shell.cookie("oidc")

    def signed_out(request: Request, name: str, extra: dict) -> HTMLResponse:
        """A page for somebody with no session, carrying a CSRF token that has
        to live in a cookie because there is nowhere else to keep one."""
        token = auth.ensure_pre_auth_csrf(request)
        resp = shell.templates.TemplateResponse(
            request, name, {"auth": None, "csrf": token, "error": None, **extra})
        shell.set_pre_auth_csrf(resp, token)
        return resp

    # ----------------------------------------------------------------------- #
    # With a password
    # ----------------------------------------------------------------------- #

    def login_page(request: Request, extra: dict) -> HTMLResponse:
        return signed_out(request, "login.html", {
            "passkeys_usable": passkeys_usable(shell, request), **oidc_context(shell), **extra})

    @app.get("/login", response_class=HTMLResponse)
    def login_form(request: Request, timeout: str = "", error: str = ""):
        with shell.anon() as db:
            if auth.load_auth(request, db) is not None:
                return shell.redirect("/")
            if not shell.users_exist(db):
                return shell.redirect("/setup")
        return login_page(request, {
            # A provider sign-in that failed comes back here, and the reason has
            # nowhere else to go: the whole attempt happened off-site.
            "error": error or None,
            # Said BEFORE they try, because the failure it describes looks like
            # a wrong password and would otherwise be retried forever.
            "insecure": auth.insecure_login_problem(request, settings),
            # Sent here by the idle overlay. Saying why beats a login page that
            # appears for no reason someone can see.
            "timed_out": timeout == "1",
        })

    @app.post("/login")
    async def login_submit(request: Request, email: str = Form(...),
                           password: str = Form(...)):
        ip = auth.client_ip(request)
        email_l = email.strip().lower()
        with shell.anon() as db:
            # A stale token hands back a fresh login form, not a 403:
            # presentation only, not a weaker check — stocktake decisions.md #43.
            try:
                await auth.verify_csrf(request, db)
            except HTTPException as exc:
                if exc.status_code != 403:
                    raise
                log.info("stale login CSRF from %s — re-issuing the form", ip)
                return login_page(request, {"error": "This page had been open a while. Try again."})

            if not auth.email_fits(email_l):
                return login_page(request, {"error": "Invalid email or password."})
            if auth.is_locked(db, email_l, settings):
                return login_page(request, {"error": "Too many attempts. Try again shortly."})
            user = db.scalar(select(t.User).where(t.User.email == email_l))
            stored = user.password_hash if user else None
            # Same message either way — no account enumeration. Argon2 in a
            # thread, here and wherever a handler checks or makes a hash: tens of
            # milliseconds by design, unknown addresses included, and on the
            # event loop every other request waited for them.
            ok = (await asyncio.to_thread(auth.verify_password, stored, password)
                  and user is not None and user.is_active)
            auth.record_attempt(db, email_l, ip, success=ok)
            if not ok:
                return login_page(request, {"error": "Invalid email or password."})
            if auth.needs_rehash(user.password_hash):
                user.password_hash = await asyncio.to_thread(auth.hash_password, password)
            landing = landing_tenant(shell, db, user, request)
            # With a second factor on, the password only buys a
            # half-authenticated session: `auth.load_session` refuses it
            # everywhere, so the cookie is useless until the code step.
            pending = twofactor.is_enabled(user)
            raw = auth.create_session(
                db, user, settings, active_tenant_id=landing, awaiting_totp=pending,
                ip=ip, user_agent=request.headers.get("user-agent"))
            target = "/login/code" if pending else (
                "/profile" if user.must_change_password else "/")
        resp = shell.redirect(target)
        shell.set_session_cookie(resp, raw)
        if not pending:
            remember_tenant(shell, resp, landing)
        return resp

    # ----------------------------------------------------------------------- #
    # Forgotten password: a recovery code stands in for it — but never for the
    # second factor, which is what stops a stolen code list being the whole
    # account. stocktake decisions.md #36.
    # ----------------------------------------------------------------------- #

    def recover_page(request: Request, error: str | None = None) -> HTMLResponse:
        return signed_out(request, "recover.html", {"error": error})

    @app.get("/login/recover", response_class=HTMLResponse)
    def recover_form(request: Request):
        return recover_page(request)

    @app.post("/login/recover")
    async def recover_submit(request: Request, email: str = Form(""), code: str = Form("")):
        """Spend a recovery code to get past a forgotten password.

        Every failure returns the SAME page with the SAME message. An
        unauthenticated endpoint that takes an email address is an enumeration
        oracle the moment "no such account" and "wrong code" look different.
        """
        ip = auth.client_ip(request)
        email_l = email.strip().lower()
        wrong = "That email and recovery code do not match."
        with shell.anon() as db:
            await auth.verify_pre_auth_csrf(request)

            # Throttled. NIST stops requiring this once a look-up secret clears
            # 64 bits — ours do — but it is the difference between one wrong
            # guess and an unbounded stream of them, and it already exists.
            if not auth.email_fits(email_l):
                return recover_page(request, wrong)
            if auth.is_locked(db, email_l, settings):
                return recover_page(request, "Too many attempts. Try again shortly.")

            user = db.scalar(select(t.User).where(t.User.email == email_l))
            ok = (user is not None and user.is_active
                  and twofactor.consume_recovery_code(db, user, code))
            auth.record_attempt(db, email_l, ip, success=ok)
            if not ok:
                return recover_page(request, wrong)

            # The code proved possession of the list; it did NOT prove the second
            # factor. If one is enrolled, this session stays half-authenticated
            # exactly as a password login would.
            landing = landing_tenant(shell, db, user, request)
            pending = twofactor.is_enabled(user)
            # Whatever password they could not remember is now unusable to anyone
            # who might have learned it, and they are made to choose a new one
            # before the app is reachable.
            user.must_change_password = True
            raw = auth.create_session(
                db, user, settings, active_tenant_id=landing, awaiting_totp=pending,
                ip=ip, user_agent=request.headers.get("user-agent"), recovery_spent=True)
            left = twofactor.remaining_recovery_codes(db, user)
            # The code itself is never logged: it would be a live credential in a
            # log file until it was spent.
            log.warning("user %d signed in with a recovery code (%d left)", user.id, left)
        resp = shell.redirect("/login/code" if pending else "/profile")
        shell.set_session_cookie(resp, raw)
        if not pending:
            remember_tenant(shell, resp, landing)
        return resp

    # ----------------------------------------------------------------------- #
    # The second factor
    # ----------------------------------------------------------------------- #

    def code_page(request: Request, error: str | None = None) -> HTMLResponse:
        return signed_out(request, "login_code.html", {"error": error})

    @app.get("/login/code", response_class=HTMLResponse)
    def login_code_form(request: Request):
        with shell.anon() as db:
            pending = auth.load_pending_session(
                db, request.cookies.get(settings.auth.cookie_name), settings)
        if pending is None:
            # No half-authenticated session: either they never gave a password,
            # or they already finished. Either way this page is not for them.
            return shell.redirect("/login")
        return code_page(request)

    @app.post("/login/code")
    async def login_code_submit(request: Request, code: str = Form(...)):
        ip = auth.client_ip(request)
        cookie = request.cookies.get(settings.auth.cookie_name)
        with shell.anon() as db:
            await auth.verify_csrf(request, db)
            pending = auth.load_pending_session(db, cookie, settings)
            if pending is None:
                return shell.redirect("/login")
            user = db.get(t.User, pending.user_id)
            # Lockout covers this stage too. Without it the code is a six-digit
            # secret that can be brute-forced at will by anyone holding a
            # password, which is precisely the situation the second factor
            # exists for.
            if auth.is_locked(db, user.email, settings):
                return code_page(request, "Too many attempts. Try again shortly.")

            used_recovery = False
            if twofactor.accept_code(db, user, code):
                ok = True
            elif pending.recovery_spent:
                # ONE recovery code per sign-in, refused indistinguishably from a
                # wrong code — stocktake decisions.md #45, #51.
                ok = False
            else:
                ok = used_recovery = twofactor.consume_recovery_code(db, user, code)
            auth.record_attempt(db, user.email, ip, success=ok)
            if not ok:
                return code_page(request, "That code isn't right.")

            pending.awaiting_totp = False
            db.flush()
            if used_recovery:
                left = twofactor.remaining_recovery_codes(db, user)
                log.info("user %s signed in with a recovery code (%d left)", user.id, left)
            target = "/profile" if user.must_change_password else "/"
            landing = pending.active_tenant_id
        resp = shell.redirect(target)
        remember_tenant(shell, resp, landing)
        return resp

    # ----------------------------------------------------------------------- #
    # With a passkey
    # ----------------------------------------------------------------------- #

    @app.post("/login/passkey/options")
    async def login_passkey_options(request: Request):
        """Sign-in options. No email is asked for and none is confirmed: the
        ceremony is discoverable, so the authenticator names the account."""
        await auth.verify_pre_auth_csrf(request)
        if not passkeys_usable(shell, request):
            raise HTTPException(400, "Passkeys are not available here")
        with shell.anon() as db:
            options, token = passkeys.authentication_options(db, settings)
        return JSONResponse({"options": json.loads(options), "token": token})

    @app.post("/login/passkey")
    async def login_passkey(request: Request):
        """A passkey signs in on its own — no password, and no code step.

        That is the point of one rather than a shortcut around the second factor:
        the ceremony requires user verification, so it already proves possession
        of the authenticator AND a biometric or PIN. stocktake decisions.md #113.
        """
        await auth.verify_pre_auth_csrf(request)
        form = await request.form()
        ip = auth.client_ip(request)
        with shell.anon() as db:
            try:
                user = passkeys.verify_authentication(
                    db, str(form.get("credential") or ""),
                    str(form.get("token") or ""), settings)
            except passkeys.PasskeyError as exc:
                auth.record_attempt(db, "", ip, success=False)
                return JSONResponse({"error": exc.message}, status_code=400)
            landing = landing_tenant(shell, db, user, request)
            raw = auth.create_session(
                db, user, settings, active_tenant_id=landing, ip=ip,
                user_agent=request.headers.get("user-agent"))
            log.info("passkey sign-in for user %s", user.id)
            target = "/profile" if user.must_change_password else "/"
        resp = JSONResponse({"next": target})
        shell.set_session_cookie(resp, raw)
        remember_tenant(shell, resp, landing)
        return resp

    # ----------------------------------------------------------------------- #
    # Through an identity provider. Two requests: out to the provider, and back
    # with a code. `federation` decides whose account it is.
    # ----------------------------------------------------------------------- #

    @app.get("/login/oidc")
    def login_oidc(request: Request, invite: str = ""):
        """Start a sign-in. `invite` carries an invitation across the round trip."""
        with shell.anon() as db:
            try:
                held = invites.lookup(db, invite) if invite else None
                url, token = federation.begin(db, settings, held)
            except (invites.InviteError, federation.FederationError, oidc.OidcError) as exc:
                return shell.redirect("/login?error=" + quote_plus(str(exc)))
        resp = shell.redirect(url)
        shell.set_cookie(resp, state_cookie, token, OIDC_STATE_SECONDS)
        return resp

    @app.get("/login/oidc/callback")
    def login_oidc_callback(request: Request, code: str = "", state: str = "",
                            error: str = ""):
        """Where the provider sends the browser back.

        A GET with no CSRF token of its own: `state` is the defence, and it is
        checked against the row this attempt created before anything else happens.
        """
        if error:
            return shell.redirect("/login?error=" + quote_plus(
                f"Your identity provider refused the sign-in: {error}"))
        ip = auth.client_ip(request)
        with shell.anon() as db:
            try:
                attempt = federation.take_state(
                    db, request.cookies.get(state_cookie), state)
                pending = {"state": attempt.state, "nonce": attempt.nonce,
                           "verifier": attempt.verifier}
                held = db.get(t.Invite, attempt.invite_id) if attempt.invite_id else None
                # Checked when the sign-in started, and again now: withdrawn,
                # used or expired while the browser was at the provider, it is no
                # invite at all — stocktake decisions.md #116.
                if held is not None and invites.spent(held):
                    held = None
                identity = oidc.complete(federation.provider(settings), code=code,
                                         pending=pending)
                if attempt.link_user_id is not None:
                    # Started from the profile page: attach, do not sign in.
                    user = db.get(t.User, attempt.link_user_id)
                    if user is None:
                        raise federation.FederationError("That account is gone.")
                    federation.link(db, user, identity)
                else:
                    user = federation.resolve(db, settings, identity, held)
                if held is not None:
                    invites.accept_row(db, held, user)
                # Spent only once everything above succeeded: a provider error
                # must not burn the attempt and force a second trip.
                db.delete(attempt)
                db.flush()
            except (federation.FederationError, oidc.OidcError) as exc:
                # Nothing a refused sign-in started is kept: an account made for
                # an identity that then could not be linked would have no way in.
                db.rollback()
                auth.record_attempt(db, "", ip, success=False)
                return shell.redirect("/login?error=" + quote_plus(str(exc)))
            target = "/profile" if user.must_change_password else "/"
            landing = landing_tenant(shell, db, user, request)
            raw = auth.create_session(
                db, user, settings, active_tenant_id=landing, ip=ip,
                user_agent=request.headers.get("user-agent"))
            # So signing out can end the provider's session too, and only for the
            # sessions that started there. `oidc_sid` is what a back-channel
            # logout matches on; None when the provider issues no `sid`, which
            # leaves only the blunter subject-keyed path.
            row = auth.load_session(db, raw, settings)
            row.via_oidc = True
            row.oidc_sid = federation.session_id(identity)
            db.flush()
            log.info("oidc sign-in for user %s", user.id)
        resp = shell.redirect(target)
        shell.set_session_cookie(resp, raw)
        remember_tenant(shell, resp, landing)
        resp.delete_cookie(state_cookie, path="/")
        return resp

    @app.post("/oidc/backchannel-logout")
    async def oidc_backchannel_logout(request: Request, logout_token: str = Form("")):
        """The provider telling us one of its sessions has ended.

        **Unauthenticated on purpose.** No cookie, no CSRF token, no API key: a
        provider has none of those, and the spec is explicit that the signature
        on the token is what proves the request came from a legitimate party.
        That is also what lets a PUBLIC client use this. `appcore.oidc` is the
        whole gate, and it refuses an ID token dressed as a logout among others.

        **Session propagation, not revocation.** This ends sessions and never
        touches `is_active`: letting a provider disable an account is a far
        larger authority to hand over, and it would break the promise that local
        accounts keep working when the provider is down — stocktake
        decisions.md #127.

        Always 200 once the token verifies, whether or not it matched a session.
        A provider retrying because we said 404 about a session that had already
        expired would be noise about nothing.
        """
        if not federation.configured(settings):
            # Not "bad request": there is no such endpoint on an installation
            # with no provider, and saying otherwise invites probing.
            raise HTTPException(404, "not found")
        if not logout_token.strip():
            raise HTTPException(400, "logout_token is required")
        with shell.anon() as db:
            try:
                # In a thread: verifying it can fetch the provider's
                # configuration and keys, ten seconds' timeout each.
                notice = await asyncio.to_thread(
                    oidc.verify_logout_token, federation.provider(settings), logout_token)
            except oidc.OidcError as exc:
                log.warning("back-channel logout refused: %s", exc)
                raise HTTPException(400, "that logout could not be verified") from exc
            ended = federation.end_sessions_for(db, notice)
            log.info("back-channel logout from %s ended %s session(s)", notice.issuer, ended)
        return PlainTextResponse("", status_code=200)

    # ----------------------------------------------------------------------- #
    # Session lifetime: the countdown, and the one endpoint that resets it
    # ----------------------------------------------------------------------- #

    def seconds_left(row) -> int:
        deadline = min(*auth.session_deadlines(row, settings), ensure_utc(row.expires_at))
        return max(0, int((deadline - dt.datetime.now(dt.timezone.utc)).total_seconds()))

    @app.get("/session/status")
    def session_status(request: Request):
        """Seconds left before this session dies, for the idle overlay.

        In `auth.SLIDING_EXEMPT`, so asking must NOT extend the thing being asked
        about, or the overlay's own polling would keep the session alive and the
        timeout would never fire.

        The server is the authority here. The browser runs its own timer for a
        smooth countdown, but re-syncs from this so a clock skew, a sleeping
        laptop or a second tab can't make it disagree with reality.
        """
        with shell.anon() as db:
            row = auth.load_session(
                db, request.cookies.get(settings.auth.cookie_name), settings)
            if row is None:
                return {"authenticated": False, "seconds_left": 0}
            return {"authenticated": True, "seconds_left": seconds_left(row),
                    "warn_at": settings.auth.idle_warning_seconds}

    @app.post("/session/keepalive")
    async def session_keepalive(request: Request):
        """"Stay signed in" — the ONE endpoint that deliberately slides the window.

        A button press is a person, which is exactly what the status poll is not.
        It still can't push past the absolute cap; `load_auth` clamps to it.
        """
        with shell.anon() as db:
            await auth.verify_csrf(request, db)
            ctx = auth.load_auth(request, db)  # this path slides, by design
            if ctx is None:
                raise HTTPException(401, "session expired")
            return {"authenticated": True, "seconds_left": seconds_left(ctx.session)}

    @app.post("/logout")
    async def logout(request: Request, next: str = ""):
        provider_logout = None
        with shell.anon() as db:
            await auth.verify_csrf(request, db)
            token = request.cookies.get(settings.auth.cookie_name)
            row = auth.load_session(db, token, settings)
            # Read BEFORE the session is destroyed, and only for a session that
            # began at the provider. Failing to reach the provider must not stop
            # the local sign-out, so this is worked out first and used after.
            if row is not None and row.via_oidc and federation.configured(settings):
                try:
                    provider_logout = await asyncio.to_thread(
                        oidc.end_session_url, federation.provider(settings))
                except oidc.OidcError:
                    provider_logout = None
            auth.destroy_session(db, token)
        # `next` exists for one caller: the idle overlay, which sends people to
        # /login?timeout=1 so the page explains itself. Only same-site paths are
        # honoured.
        resp = shell.redirect(provider_logout or navigation.safe_path(next, "/login"))
        resp.delete_cookie(settings.auth.cookie_name, path="/")
        return resp

    # ----------------------------------------------------------------------- #
    # Metrics
    # ----------------------------------------------------------------------- #

    @app.get("/metrics", include_in_schema=False)
    def prometheus_metrics():
        """Health for a scraper. See `metrics.py` for what may go in here.

        **404 when disabled, not 403.** A 403 would confirm the endpoint exists
        and is merely shut, which is a small piece of free reconnaissance for no
        benefit: a caller who is allowed to know already reads the config.

        This is in `PUBLIC_PATHS`, so the check below is the *only* thing standing
        between an unconfigured install and an anonymous database read. It stays
        the first statement in the function.
        """
        if not settings.metrics.enabled:
            raise HTTPException(status_code=404)
        series = [metrics.Series(
            "database_ready", "Whether a database is configured and connected.",
            "gauge", 1 if shell.db.is_ready() else 0)]
        if shell.siblings:
            series += shell.link_runs.series()
        # No database yet (the wizard has not been finished) is still a valid
        # scrape: `database_ready 0` is the useful answer, and a 500 here would
        # show up as a scrape failure rather than as the state it actually is.
        if shell.series is not None:
            if shell.db.is_ready():
                with shell.anon() as db:
                    series += shell.series(db)
            else:
                series += shell.series(None)
        return PlainTextResponse(metrics.render(shell.key, series),
                                 media_type=metrics.CONTENT_TYPE)
