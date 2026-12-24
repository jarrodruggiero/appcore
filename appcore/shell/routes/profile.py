"""The person: how they sign in, what the app looks like to them, and the keys
they have given to other programs.

Nothing here belongs to a tenant. What does is in `members.py`, on /admin —
one page for the person and one for what they share.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
from typing import Annotated
from urllib.parse import quote_plus

from fastapi import Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from appcore import oidc
from appcore.db import ensure_utc

from .. import auth, federation, passkeys, theming, twofactor
from ..tables import NAV_STYLES, THEMES, WRITE_ROLES, RowId, row_id, t
from .common import back_to_referer, oidc_context
from .session import OIDC_STATE_SECONDS

log = logging.getLogger(__name__)

# What `?saved=` may say was saved. Anything else in the address is ignored.
_SAVED = ("password", "appearance", "2fa-off", "oidc", "session-revoked",
          "sessions-revoked", "key-revoked")


def enrolment(shell, db: DbSession, user) -> dict:
    """The pending secret and its QR, for the enrolment form.

    The secret is held on the user row until a code confirms it, so returning
    here shows the SAME QR. Generated per render, a refresh would silently
    invalidate the code somebody had just scanned.
    """
    secret = twofactor.begin_enrolment(user)
    db.flush()
    return {"secret": secret,
            "qr": twofactor.qr_svg(twofactor.provisioning_uri(secret, user.email, shell.name))}


def asks_for_password(user) -> bool:
    """Whether new recovery codes need the password. Not the first list, which
    the banner offers, nor for somebody who has no password to give."""
    return bool(user.recovery_codes_seen_at and user.password_hash)


def twofactor_context(shell, db: DbSession, user) -> dict:
    on = twofactor.is_enabled(user)
    return {
        "totp_enabled": on,
        "recovery_left": twofactor.remaining_recovery_codes(db, user),
        "codes_ask_password": asks_for_password(user),
        # The dialog on the profile page needs it up front; None once it is on,
        # which is what hides the "Set up" dialog entirely.
        "enrol": None if on else enrolment(shell, db, user),
        "new_codes": None,  # shown exactly once, right after enabling
    }


def passkey_context(shell, request: Request, db: DbSession, user) -> dict:
    secure = auth.is_secure_request(request, shell.settings)
    return {
        # Dates normalised here rather than in the template: SQLite hands back
        # naive datetimes, and a template cannot tell that from UTC.
        "passkeys": [
            {"id": row.id, "name": row.name or "Passkey",
             "created": ensure_utc(row.created_at),
             "last_used": ensure_utc(row.last_used_at) if row.last_used_at else None}
            for row in passkeys.for_user(db, user)
        ],
        "passkeys_usable": passkeys.configured(shell.settings) and secure,
        # The reason is shown rather than the control hidden: every one of them
        # is something the reader can act on.
        "passkeys_reason": passkeys.unavailable_reason(shell.settings, secure=secure),
    }


def describe_agent(ua: str | None) -> str:
    """A user agent as something a person recognises.

    Deliberately crude. The goal is "is this the laptop or the phone?", and a
    real UA-parsing library would be a dependency, a data file to keep current,
    and a much longer answer than the question deserves.
    """
    if not ua:
        return "Unknown device"
    browser = next(
        (name for token, name in (
            ("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"),
            ("Chrome/", "Chrome"), ("Safari/", "Safari"),
        ) if token in ua),
        "Browser",
    )
    platform = next(
        (name for token, name in (
            ("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
            ("Macintosh", "macOS"), ("Windows", "Windows"), ("Linux", "Linux"),
        ) if token in ua),
        None,
    )
    return f"{browser} on {platform}" if platform else browser


def sessions_context(db: DbSession, ctx) -> dict:
    rows = db.scalars(
        select(t.UserSession)
        .where(t.UserSession.user_id == ctx.user.id)
        .order_by(t.UserSession.last_seen_at.desc())
    ).all()
    return {
        "sessions": [
            {
                "id": row.id,
                "device": describe_agent(row.user_agent),
                "ip": row.ip or "—",
                "last_seen": ensure_utc(row.last_seen_at),
                "started": ensure_utc(row.created_at),
                # Compared on the hash, never on anything from the request: the
                # cookie itself never needs to be looked at here.
                "current": row.token_hash == ctx.session.token_hash,
            }
            for row in rows
        ]
    }


def keys_context(db: DbSession, ctx) -> dict:
    """This person's API keys, each with what it can do in every tenant it was
    given (auth.key_reach). Without the second half, a key that stopped reaching
    one when they left it would look fine here while every request it made there
    failed."""
    keys = db.scalars(select(t.ApiKey).where(t.ApiKey.created_by == ctx.user.id)
                      .order_by(t.ApiKey.id.desc())).all()
    return {"api_keys": [{"key": k, "reach": auth.key_reach(db, k)} for k in keys],
            "write_roles": WRITE_ROLES, "new_key": None}


def add(shell) -> None:
    app, settings = shell.app, shell.settings
    word = shell.words.tenant

    def profile_page(request: Request, ctx, db: DbSession, *, saved: str = "",
                     error: str = "", status_code: int = 200, **extra) -> HTMLResponse:
        return shell.render(request, ctx, "account.html", {
            "saved": saved if saved in _SAVED else "",
            "error": error,
            # Names the profile control as the active one, the same way a page
            # names its nav entry.
            "active_nav": "account",
            "hideable_nav": shell.nav_for_hiding(),
            # Passkeys need a secure context, so the page says whether this
            # connection is one rather than claiming they are unavailable.
            "secure": auth.is_secure_request(request, settings),
            # The theme designer: what may be set, what this person has set,
            # what the built-in value is (shown as the placeholder, so an empty
            # box still tells you what you would get), and any choice that will
            # be hard to see.
            "swatches": theming.SWATCHES,
            "modes": theming.MODES,
            "colors": ctx.user.theme_colors or {},
            "defaults": theming.DEFAULTS,
            "color_warnings": theming.warnings(ctx.user.theme_colors),
            "idle_minutes": settings.auth.session_idle_minutes,
            "absolute_days": settings.auth.session_absolute_days,
            **twofactor_context(shell, db, ctx.user),
            **passkey_context(shell, request, db, ctx.user),
            "identities": [
                {"id": row.id, "issuer": row.issuer, "created": ensure_utc(row.created_at)}
                for row in federation.identities_for(db, ctx.user)
            ],
            "oidc_reason": federation.unavailable_reason(settings),
            **oidc_context(shell),
            **sessions_context(db, ctx),
            **keys_context(db, ctx),
            **extra,
        }, status_code=status_code)

    @app.get("/profile", response_class=HTMLResponse)
    def account_page(request: Request, saved: str = "", error: str = ""):
        """`saved` names WHAT was saved: the page has several forms, and one
        message for all of them told you your password had changed when you
        picked a colour."""
        with shell.scoped(request) as (ctx, db):
            return profile_page(request, ctx, db, saved=saved, error=error)

    # ----------------------------------------------------------------------- #
    # Password
    # ----------------------------------------------------------------------- #

    @app.post("/profile/password")
    async def account_password(request: Request, current_password: str = Form(...),
                               password: str = Form(...), confirm: str = Form(...)):
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            if not await asyncio.to_thread(auth.verify_password, ctx.user.password_hash,
                                           current_password):
                error = "Current password is incorrect."
            elif password != confirm:
                error = "The new passwords don't match."
            else:
                error = auth.password_problem(password)
            if error:
                return profile_page(request, ctx, db, error=error)
            ctx.user.password_hash = await asyncio.to_thread(auth.hash_password, password)
            ctx.user.must_change_password = False
            db.flush()
            # Every session for this account is invalidated, this one included,
            # and a new one takes its place.
            active = ctx.active_tenant_id
            auth.destroy_sessions_for(db, ctx.user.id)
            raw = auth.create_session(
                db, ctx.user, settings, active_tenant_id=active,
                ip=auth.client_ip(request), user_agent=request.headers.get("user-agent"))
            log.info("password changed for user %d", ctx.user.id)
        resp = shell.redirect("/profile?saved=password")
        shell.set_session_cookie(resp, raw)
        return resp

    # ----------------------------------------------------------------------- #
    # Where you're signed in
    # ----------------------------------------------------------------------- #

    @app.post("/profile/sessions/{session_id}/revoke")
    async def revoke_session(request: Request, session_id: RowId):
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            row = db.get(t.UserSession, session_id)
            # Own sessions only. Without the ownership check this would be a way
            # to sign anybody out by guessing a small integer.
            if row is None or row.user_id != ctx.user.id:
                raise HTTPException(404, "no such session")
            if row.token_hash == ctx.session.token_hash:
                return shell.redirect("/profile?error=current-session")
            db.delete(row)
        return shell.redirect("/profile?saved=session-revoked")

    @app.post("/profile/sessions/revoke-others")
    async def revoke_other_sessions(request: Request):
        """Sign out everywhere else — the thing you want after losing a laptop."""
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            others = [row for row in db.scalars(
                select(t.UserSession).where(t.UserSession.user_id == ctx.user.id))
                if row.token_hash != ctx.session.token_hash]
            for row in others:
                db.delete(row)
            log.info("user %s revoked %d other sessions", ctx.user.id, len(others))
        return shell.redirect("/profile?saved=sessions-revoked")

    # ----------------------------------------------------------------------- #
    # Two-factor authentication. Enrolment is two requests and the unconfirmed
    # secret is never enforced — stocktake decisions.md #39.
    # ----------------------------------------------------------------------- #

    @app.get("/profile/2fa", response_class=HTMLResponse)
    def twofactor_setup(request: Request, error: str = ""):
        with shell.scoped(request) as (ctx, db):
            if twofactor.is_enabled(ctx.user):
                return shell.redirect("/profile")
            return shell.render(request, ctx, "twofactor_setup.html", {
                "error": error, "active_nav": "account",
                "enrol": enrolment(shell, db, ctx.user)})

    @app.post("/profile/2fa/enable")
    async def twofactor_enable(request: Request, code: str = Form(...)):
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            if twofactor.is_enabled(ctx.user):
                return shell.redirect("/profile")
            # The PENDING secret, not one posted with the form: a caller that
            # supplied its own would be enrolling an authenticator this account
            # never scanned. The code proves the app holds it, and skipping that
            # check is how people lock themselves out.
            secret = ctx.user.totp_secret
            if not twofactor.accept_code(db, ctx.user, code):
                return shell.redirect("/profile/2fa?error=" + quote_plus(
                    "That code isn't right — check the app and try again."))
            codes = twofactor.enable(db, ctx.user, secret)
            log.info("2FA enabled for user %s", ctx.user.id)
            return profile_page(request, ctx, db, new_codes=codes)

    @app.post("/profile/2fa/disable")
    async def twofactor_disable(request: Request, password: str = Form(...),
                                code: str = Form("")):
        """Turning it off needs the password AND a current code.

        Both, deliberately: the password alone would let someone who walked up to
        an unlocked screen remove the factor, and a code alone would let anyone
        holding the phone do it.
        """
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            if not twofactor.is_enabled(ctx.user):
                return shell.redirect("/profile")
            if not await asyncio.to_thread(auth.verify_password, ctx.user.password_hash,
                                           password):
                return shell.redirect("/profile?error=password")
            if not (twofactor.accept_code(db, ctx.user, code)
                    or twofactor.consume_recovery_code(db, ctx.user, code)):
                return shell.redirect("/profile?error=code")
            twofactor.disable(db, ctx.user)
            log.info("2FA disabled for user %s", ctx.user.id)
        return shell.redirect("/profile?saved=2fa-off")

    @app.post("/profile/recovery/later")
    async def account_recovery_later(request: Request):
        """Put the banner away until the next sign-in.

        On the session rather than the user: an account with no saved codes is
        one forgotten password from being unreachable, so "not now" must not mean
        "never". A new session asks again.
        """
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            ctx.session.codes_banner_hidden = True
        return shell.redirect(back_to_referer(request))

    @app.post("/profile/recovery")
    async def account_recovery_codes(request: Request, password: str = Form("")):
        """Issue a fresh set of recovery codes and show them once.

        Always a REGENERATION, never a re-display. They are stored hashed, so the
        originals genuinely cannot be shown again, and a page that offered to
        "view" them would be promising something it cannot do. The consequence is
        real and the page says it: any list already written down stops working.

        A POST rather than a GET because it changes state, and because a link
        that silently invalidated somebody's printed codes on hover-preview would
        be a poor thing to have built.

        A code stands in for the password, so a list after the first asks for
        it: a browser somebody left open must not become the account.
        """
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            if asks_for_password(ctx.user) and not await asyncio.to_thread(
                    auth.verify_password, ctx.user.password_hash, password):
                return shell.redirect("/profile?error=password")
            codes = twofactor.generate_recovery_codes(db, ctx.user)
            ctx.user.recovery_codes_seen_at = dt.datetime.now(dt.timezone.utc)
            db.flush()
            log.info("recovery codes reissued for user %d", ctx.user.id)
            return shell.render(request, ctx, "recovery_codes.html", {
                "active_nav": "", "codes": codes,
                "totp_on": twofactor.is_enabled(ctx.user)})

    # ----------------------------------------------------------------------- #
    # Passkeys. Two ceremonies, each two requests: the browser asks for options,
    # talks to the authenticator, and posts back what it signed. The challenge
    # lives in a row between the two — passkeys.py.
    # ----------------------------------------------------------------------- #

    @app.get("/profile/passkeys", response_class=HTMLResponse)
    def passkeys_page(request: Request, error: str = "", saved: str = ""):
        with shell.scoped(request) as (ctx, db):
            return shell.render(request, ctx, "passkeys.html", {
                "saved": saved, "error": error or None, "active_nav": "account",
                "totp_enabled": twofactor.is_enabled(ctx.user),
                **passkey_context(shell, request, db, ctx.user)})

    @app.post("/profile/passkeys/options")
    async def passkeys_options(request: Request):
        """Step one of enrolment: what the browser should ask the authenticator."""
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            if not passkeys.configured(settings) or not auth.is_secure_request(
                    request, settings):
                raise HTTPException(400, "Passkeys are not available here")
            options, token = passkeys.registration_options(db, ctx.user, settings)
        return JSONResponse({"options": json.loads(options), "token": token})

    @app.post("/profile/passkeys")
    async def passkeys_register(request: Request):
        """Step two: store what the authenticator signed."""
        form = await request.form()
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            try:
                passkeys.verify_registration(
                    db, ctx.user, str(form.get("credential") or ""),
                    str(form.get("token") or ""), settings, name=str(form.get("name") or ""))
            except passkeys.PasskeyError as exc:
                return shell.redirect("/profile/passkeys?error=" + quote_plus(exc.message))
            log.info("passkey registered for user %s", ctx.user.id)
        return shell.redirect("/profile/passkeys?saved=added")

    @app.post("/profile/passkeys/{credential_id}/remove")
    async def passkeys_remove(request: Request, credential_id: RowId):
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            removed = passkeys.remove(db, ctx.user, credential_id)
            if removed:
                log.info("passkey removed for user %s", ctx.user.id)
        return shell.redirect("/profile/passkeys?saved=" + ("removed" if removed else ""))

    # ----------------------------------------------------------------------- #
    # An identity provider
    # ----------------------------------------------------------------------- #

    @app.post("/profile/oidc/link")
    async def profile_oidc_link(request: Request):
        """Link the account already signed in to a provider identity.

        Deliberately a signed-in action: it is how an existing local account
        gains a provider without email matching ever being involved — stocktake
        decisions.md #119.
        """
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            try:
                # In a thread: the first one asks the provider for its endpoints.
                url, token = await asyncio.to_thread(
                    federation.begin, db, settings, link_to=ctx.user)
            except (federation.FederationError, oidc.OidcError) as exc:
                return shell.redirect("/profile?error=" + quote_plus(str(exc)))
        resp = shell.redirect(url)
        shell.set_cookie(resp, shell.cookie("oidc"), token, OIDC_STATE_SECONDS)
        return resp

    @app.post("/profile/oidc/{identity_id}/unlink")
    async def profile_oidc_unlink(request: Request, identity_id: RowId):
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            try:
                federation.unlink(db, ctx.user, identity_id)
            except federation.FederationError as exc:
                return shell.redirect("/profile?error=" + quote_plus(str(exc)))
        return shell.redirect("/profile?saved=oidc")

    # ----------------------------------------------------------------------- #
    # Appearance
    # ----------------------------------------------------------------------- #

    @app.post("/profile/appearance")
    async def account_appearance(request: Request, theme: str = Form("auto"),
                                 nav_style: str = Form("both")):
        """Theme, menu style, which nav entries to show, and what a sign-in opens.

        **Accent is not set here.** The Theme colours section does it, to any
        colour, and two controls for one value is how they end up disagreeing.
        """
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            if theme not in THEMES or nav_style not in NAV_STYLES:
                raise HTTPException(400, "unknown appearance option")
            ctx.user.theme = theme
            ctx.user.nav_style = nav_style
            form = await request.form()
            # Only offered with more than one, so only changed when sent.
            if "default_tenant" in form:
                wanted = str(form.get("default_tenant") or "")
                chosen = row_id(wanted)
                if not wanted:
                    ctx.user.default_tenant_id = None          # the last one opened
                elif chosen in {m.tenant_id for m in ctx.memberships}:
                    ctx.user.default_tenant_id = chosen
                else:
                    raise HTTPException(400, f"not one of your {shell.words.tenants}")
            # Checkboxes say what to SHOW; what gets stored is what to hide. An
            # unticked box submits nothing, so "shown" cannot be read from
            # absence, and storing the hidden set means a nav entry added to the
            # app later appears for everybody rather than staying invisible until
            # they find this page.
            shown = set(form.getlist("nav_show"))
            ctx.user.nav_hidden = [
                item.key for item in shell.nav_for_hiding() if item.key not in shown] or None
        return shell.redirect("/profile?saved=appearance")

    @app.post("/profile/colors")
    async def account_colors(request: Request):
        """Save this person's colour overrides.

        A blank field means "back to the default", which is stored as an ABSENT
        key rather than an empty string, so the stylesheet's own value shows
        through and a later change to it still reaches them. An all-blank form
        therefore stores NULL, the same state a fresh account is in.

        Validation lives in `theming.clean`: anything that is not a hex colour is
        dropped rather than saved, because a value the `<input type="color">`
        beside it cannot round-trip is worse than being told no.
        """
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            ctx.user.theme_colors = theming.clean(await request.form()) or None
        return shell.redirect("/profile")

    @app.post("/profile/colors/reset")
    async def account_colors_reset(request: Request):
        """Back to the built-in palette.

        Stores NULL, not a copy of the defaults. A stored copy would freeze
        today's colours into the account and quietly opt them out of every future
        change to them.
        """
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            ctx.user.theme_colors = None
        return shell.redirect("/profile")

    # ----------------------------------------------------------------------- #
    # API keys
    # ----------------------------------------------------------------------- #

    @app.post("/keys/new")
    async def keys_new(request: Request, name: str = Form(...), scopes: str = Form("read"),
                       tenants: Annotated[list[RowId], Form()] = []):  # noqa: B006
        """Issue an API key for yourself, reaching what you choose of your own.

        Anyone with access may, at any role: a key never does more than its
        creator can do there now (auth.key_reach), and a viewer can already read
        everything a read key would show.

        The raw value is shown once, in THIS response. In a redirect's query
        string it would be a live key in browser history and in the proxy's
        access log.
        """
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            if scopes not in ("read", "read,write"):
                raise HTTPException(400, "scopes must be 'read' or 'read,write'")
            chosen = sorted(set(tenants))
            if not set(chosen) <= {m.tenant_id for m in ctx.memberships}:
                raise HTTPException(
                    400, f"a key can only reach {shell.words.tenants} you belong to")
            if not chosen:
                return profile_page(request, ctx, db,
                                    error=f"Choose at least one {word} for the key.")
            raw, key_hash, prefix = auth.new_api_key(shell.key_prefix)
            db.add(t.ApiKey(
                name=name.strip()[:80] or "unnamed", key_hash=key_hash, prefix=prefix,
                scopes=scopes, created_by=ctx.user.id,
                tenants=list(db.scalars(select(t.Tenant).where(t.Tenant.id.in_(chosen))))))
            db.flush()
            log.info("api key %s issued by user %d for %s", prefix, ctx.user.id, chosen)
            return profile_page(request, ctx, db, new_key=raw)

    @app.post("/keys/{key_id}/revoke")
    async def keys_revoke(request: Request, key_id: RowId):
        """Your own keys only. Somebody else's stops when their access does."""
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            key = db.get(t.ApiKey, key_id)
            if key is None or key.created_by != ctx.user.id:
                raise HTTPException(404, "no such key")
            key.revoked_at = dt.datetime.now(dt.timezone.utc)
        return shell.redirect("/profile?saved=key-revoked#keys")
