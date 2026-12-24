"""One app, assembled: its settings, its words, its pages, and the shared chrome.

    shell = Shell(
        key="innings", name="Innings", app_dir=APP_DIR,
        settings=load_config(InningsSettings),
        words=Words("plan"), nav=NAV, ...)
    app = shell.app

The app then registers its own routes on `shell.app`, opening each with
`shell.scoped(request)` and answering with `shell.render(...)`.

Access control has two independent layers, on purpose:
  * `require_login` (middleware) — nothing but the probes, the static files and
    the login/setup pages is reachable logged out.
  * `tenancy` — every query for personal data is filtered to the session's
    tenant, so even a route that forgets to filter cannot serve another one's.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import math
from collections.abc import Iterator
from contextlib import asynccontextmanager, contextmanager
from decimal import Decimal
from http import HTTPStatus
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session as DbSession
from starlette.exceptions import HTTPException as StarletteHTTPException

from appcore import create_app

from . import (
    auth,
    clock,
    configfile,
    links,
    logbuffer,
    maintenance,
    metrics,
    money,
    navigation,
    submissions,
    theming,
    typed,
)
from .database import Database
from .features import Features
from .settings import ShellSettings, cookie_prefix
from .tables import t
from .wizard import Wizard
from .wording import Words, plural

log = logging.getLogger(__name__)

HERE = Path(__file__).parent

# Reachable without a session: probes, the login/setup flow, and the assets
# those pages need. `/login/code`, `/session/status` and `/metrics` are public
# to the MIDDLEWARE only, and each guards itself — stocktake decisions.md #29.
PUBLIC_PATHS = frozenset({
    "/healthz", "/readyz", "/login", "/login/code", "/login/recover",
    # Signing in with a passkey happens before there is a session, so both
    # halves of the ceremony are public. Each verifies the pre-auth CSRF token,
    # and the second only trusts a signature.
    "/login/passkey", "/login/passkey/options",
    # The provider redirects the browser back here before there is a session;
    # `state` is what makes the callback trustworthy.
    "/login/oidc", "/login/oidc/callback",
    # The provider POSTs here with no cookie and no CSRF token. The signature on
    # the `logout_token` is the authentication.
    "/oidc/backchannel-logout",
    "/setup", "/session/status", "/metrics"})
# Prefixes the login middleware waves through, each of which guards itself.
# **Both failure modes are silent publication of an endpoint:**
#   * a route under /api/ that does not open with `auth.api_session(...)`
#   * a route under /setup/ that does not open with `step(...)`
# `/invite/` is public because the person opening one has no account yet: the
# token in the URL is the only authorisation, and every route checks it.
PUBLIC_PREFIXES = ("/static/", "/api/", "/setup/", "/invite/")
# The subset that must answer with NO database at all. Everything else — /login
# included — needs one to say anything useful, and gets sent to the wizard
# instead of a 500 from its first query.
NO_DATABASE_PATHS = frozenset({"/healthz", "/readyz", "/setup", "/metrics"})
NO_DATABASE_PREFIXES = ("/static/", "/setup/")

# MUST comfortably outlive the session idle window, or the login page you were
# just sent to fails its own CSRF check — stocktake decisions.md #94.
PRE_AUTH_CSRF_SECONDS = 12 * 3600

# A refusal that says no more than its status line gets a sentence instead.
_SAID_PLAINLY = {404: "There's nothing at this address.",
                 405: "This address doesn't take that kind of request."}


class Shell:
    """An app's configuration of the shared shell. See the module docstring."""

    def __init__(
        self,
        *,
        key: str,                       # "innings": cookies and metrics are named for it
        name: str,                      # "Innings": what a person reads
        app_dir: Path,                  # the app's package: templates, static, migrations
        settings: ShellSettings,
        words: Words,
        brand,                          # a branding.Brand
        nav=(),                         # navigation.NavItem, in order
        docs_url: str = "",
        key_prefix: str = "",           # what its API keys start with
        chart_colours: int = 0,         # how many its charts use, and so may be changed
        options=(),                     # its own configfile.Option rows
        features=(),                    # features.Feature
        siblings=(),                    # links.Sibling: the apps it reads from
        polled=(),                      # its own paths a page asks on a timer
        housekeeping=(),                # (name, step) pairs, as maintenance.STEPS
        series=None,                    # (db | None) -> [metrics.Series]
        tenant_form=None,               # (db, tenant, form) -> a problem, or None
        tenant_context=None,            # (db, tenant | None) -> template values
    ) -> None:
        self.key, self.name = key, name
        self.app_dir = Path(app_dir)
        self.settings = settings
        self.words = words
        self.brand = brand
        self.nav = tuple(nav)
        self.docs_url = docs_url
        self.key_prefix = key_prefix or key[:3]
        self.chart_colours = chart_colours
        self.features = Features(features, settings)
        self.siblings = {one.key: one for one in siblings}
        self.polled = frozenset(polled)
        self.housekeeping = tuple(housekeeping)
        self.series = series
        self.tenant_form = tenant_form
        self.tenant_context = tenant_context or (lambda db, tenant: {})
        self.link_runs = metrics.Runs("link_sync", "Syncs with the other apps")
        for one in self.siblings.values():
            if not hasattr(settings.links, one.key):
                raise ValueError(f"the sibling {one.key!r} has no address under links:")

        # A feature's name and description live with the feature, and a sibling's
        # with the sibling: repeating them here would give the settings page a
        # second chance to disagree with the wizard.
        self.config = configfile.ConfigFile(
            (*configfile.SHARED, *options,
             *(links.option(one) for one in self.siblings.values()),
             *((links.REFRESH,) if self.siblings else ()),
             *(configfile.Option(("features", one.key), one.name, "bool", one.blurb)
               for one in self.features.all)),
            self.app_dir)
        self.wizard = Wizard(words, features=bool(self.features.all))

        # Before anything can ask what day it is: a container runs in UTC.
        clock.configure(settings.timezone)
        self.db = Database(str(self.app_dir / "migrations"))
        self.app = create_app(settings, readiness_check=self._ready, lifespan=self._lifespan)
        # Installed here rather than in the lifespan so it is collecting before
        # the first request: startup is when the interesting failures happen.
        logbuffer.install()
        # Conditional, so a fresh install can serve the wizard instead.
        self.db.start(settings)

        self.app.state.shell = self
        self.app.state.session_factory = self.session
        self.app.mount("/static", StaticFiles(
            directory=self.app_dir / "static", packages=[("appcore.shell", "static")]),
            name="static")
        self.templates = self._make_templates()
        self.app.state.templates = self.templates
        self._add_middleware()
        self._add_error_pages()

        from . import routes  # noqa: PLC0415 - they import this module's names

        routes.add(self)

    # ----------------------------------------------------------------------- #
    # Sessions
    # ----------------------------------------------------------------------- #

    def session(self) -> DbSession:
        """A database session. A method rather than the sessionmaker, because the
        factory behind it is built at connect time and the wizard can replace it."""
        return self.db.session()

    scoped = staticmethod(auth.scoped_session)

    @contextmanager
    def anon(self) -> Iterator[DbSession]:
        """A session for the pre-login flows (users, sessions, login attempts)."""
        db = self.session()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def users_exist(db: DbSession) -> bool:
        return (db.scalar(select(func.count()).select_from(t.User)) or 0) > 0

    def accounts_exist(self) -> bool:
        """Whether anybody has signed up, answered safely with no database."""
        if not self.db.is_ready():
            return False
        try:
            with self.anon() as db:
                return self.users_exist(db)
        except Exception:
            # A configured database that will not answer. Not "no accounts": the
            # wizard must not offer to create one over the top of a database it
            # simply cannot reach.
            log.exception("could not check for existing accounts")
            return True

    def _ready(self) -> bool:
        """Readiness, which is not the same question as "is there a database".

        An unconfigured install is *ready*: it can serve the wizard, which is
        the only thing there is to serve. Reporting not-ready would be a
        deadlock, because Kubernetes would keep traffic from the page that
        fixes it.
        """
        if not self.db.is_ready():
            return True
        try:
            with self.session() as db:
                db.execute(text("SELECT 1"))
            return True
        except Exception:
            return False

    # ----------------------------------------------------------------------- #
    # Cookies
    # ----------------------------------------------------------------------- #

    def cookie(self, kind: str) -> str:
        """`innings_csrf` and so on. Named for the app because a cookie ignores
        the port, so two apps on one host would otherwise read each other's."""
        return f"{cookie_prefix(self.key)}_{kind}"

    def set_cookie(self, resp: Response, name: str, value: str, seconds: int) -> None:
        """HttpOnly and SameSite=Lax for every one of them. Lax rather than
        Strict: an identity provider redirects the browser BACK here, a
        top-level navigation, and Strict would drop the cookie on exactly the
        request that needs it."""
        resp.set_cookie(name, value, max_age=seconds, httponly=True, samesite="lax",
                        secure=self.settings.auth.cookie_secure, path="/")

    def set_session_cookie(self, resp: Response, raw_token: str) -> None:
        self.set_cookie(resp, self.settings.auth.cookie_name, raw_token,
                        self.settings.auth.session_ttl_days * 86400)

    def set_pre_auth_csrf(self, resp: Response, token: str) -> None:
        # A double-submit token, paired with a hidden form field. Scripts read
        # the field, never the cookie.
        self.set_cookie(resp, self.cookie("csrf"), token, PRE_AUTH_CSRF_SECONDS)

    # ----------------------------------------------------------------------- #
    # Answers
    # ----------------------------------------------------------------------- #

    @staticmethod
    def redirect(url: str) -> RedirectResponse:
        return RedirectResponse(url, status_code=303)

    def render(self, request: Request, ctx, name: str, extra: dict,
               status_code: int = 200) -> HTMLResponse:
        """Render with what the chrome always needs: auth, the nav list, and
        which entry to highlight (routes pass `active_nav`)."""
        return self.templates.TemplateResponse(
            request, name,
            {
                "auth": ctx,
                "nav": navigation.visible(self.nav, ctx, self.features.hidden_nav_keys()),
                # The idle overlay reads this off <body> so the warning lead time
                # is configurable without templating JavaScript.
                "idle_warning_seconds": self.settings.auth.idle_warning_seconds,
                "theme_css": theming.stylesheet(ctx.user.theme_colors),
                **extra,
            },
            status_code=status_code)

    def nav_for_hiding(self) -> list[navigation.NavItem]:
        """The entries the appearance setting offers. One belonging to a
        switched-off feature is not among them: listing it would let somebody
        "show" something that cannot appear."""
        hidden = self.features.hidden_nav_keys()
        return [item for item in self.nav if item.key not in hidden]

    def _make_templates(self) -> Jinja2Templates:
        """The app's templates first, then the shared ones, so an app replaces a
        page by having one of the same name."""
        templates = Jinja2Templates(directory=[self.app_dir / "templates", HERE / "templates"])
        env = templates.env
        env.globals.update({
            "admin_nav": navigation.ADMIN_ITEM,
            "app_name": self.name,
            "app_key": self.key,
            "key_prefix": self.key_prefix,
            "siblings": tuple(self.siblings.values()),
            "connect_offer": lambda ctx: links.offer(self, ctx),
            "words": self.words,
            "role_labels": self.words.role_labels,
            "brand": self.brand,
            "docs_url": self.docs_url,
            "reporting_ccy": money.REPORTING,
            # A fresh id each time a creating form renders — submissions.py.
            "submission_id": submissions.mint,
            # Cache-buster for static assets: any asset change is a new URL.
            "asset_v": str(int(max(
                p.stat().st_mtime for folder in (self.app_dir / "static", HERE / "static")
                for p in folder.rglob("*") if p.is_file()))),
            # Whether the app has a stylesheet of its own to load after ours.
            "app_css": (self.app_dir / "static" / "app.css").is_file(),
        })
        env.filters.update({
            "trend": trend, "arrow": arrow, "plural": plural,
            # In a table, under a heading that names the currency.
            "money": money_html, "whole_money": whole_money_html,
            # And anywhere else.
            "cash": cash_html, "whole": whole_html, "money_plain": money.plain,
            # A figure as it goes back in its box, and a date as it is written.
            "shown": typed.shown, "said": typed.said,
            # A rate as somebody would say it: 6%, 2.5%, 6.05%.
            "rate": lambda v: "—" if v is None else f"{float(v):g}%",
            # Signed, as a change is, but no change has no sign.
            "pct": lambda v: ("—" if v is None else "0.00%" if v == 0 else f"{v * 100:+.2f}%"),
        })
        return templates

    # ----------------------------------------------------------------------- #
    # Middleware. Each added wraps the ones before it, so the last is outermost.
    # ----------------------------------------------------------------------- #

    def _add_middleware(self) -> None:
        app = self.app

        @app.middleware("http")
        async def optional_features(request: Request, call_next):
            """Refuse the routes owned by a switched-off optional feature.

            Middleware rather than a check in each route, because a feature owns
            a *family* of paths, and a per-route guard is a list that falls
            behind them: with the nav entry hidden, a stale tab is exactly how a
            write to a switched-off feature arrives.

            **410 Gone, not 404.** The page exists and is turned off; saying
            "not found" would send somebody hunting for a typo.
            """
            feature = self.features.owning(request.url.path)
            if feature is not None and not self.features.enabled(feature.key):
                message = (f"{feature.name} is switched off for this install. An "
                           "administrator can turn it back on under Admin → Settings.")
                if wants_page(request):
                    return self.error_page(request, 410, message)
                return PlainTextResponse(message, status_code=410)
            return await call_next(request)

        @app.middleware("http")
        async def refuse_nul(request: Request, call_next):
            """A NUL character anywhere a request carries text is refused.

            Nobody types one, and Postgres refuses text containing one even to
            look something up, so wherever one reached a query it was a 500. One
            check here rather than one per field — stocktake decisions.md #133.

            An upload is let through, because a file is bytes. Only a form or
            JSON body is read, and Starlette hands the route the same body
            afterwards.
            """
            if "\x00" in request.url.path or b"%00" in request.scope.get("query_string", b""):
                return _nul_refused()
            kind = request.headers.get("content-type", "")
            if kind.startswith(("application/x-www-form-urlencoded", "application/json")):
                body = await request.body()
                # Encoded as %00 in a form, \u0000 in JSON, or sent raw.
                if b"%00" in body or b"\\u0000" in body or b"\x00" in body:
                    return _nul_refused()
            return await call_next(request)

        @app.middleware("http")
        async def require_login(request: Request, call_next):
            """Single gate for the whole app: a new route is protected by default.

            Unauthenticated HTML requests are sent to /login; anything else gets
            a 401 rather than a redirect, so a stale fetch doesn't silently
            render a page.
            """
            path = request.url.path
            if path.startswith(NO_DATABASE_PREFIXES) or path in NO_DATABASE_PATHS:
                return await call_next(request)
            page = "text/html" in request.headers.get("accept", "")
            # No database means no sessions, no users, and nothing any other
            # route can do. Checked BEFORE the public paths: /login is public and
            # opens a session to look for the account, so an unconfigured app
            # answered it with a 500 on the page people land on most.
            if not self.db.is_ready():
                if not page:
                    return PlainTextResponse("not set up yet — visit /setup", status_code=503)
                return self.redirect("/setup")
            if path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES):
                return await call_next(request)
            with self.anon() as db:
                ctx = auth.load_auth(request, db)
                first_run = ctx is None and not self.users_exist(db)
                must_change = ctx is not None and ctx.user.must_change_password
            if ctx is None:
                if not page:
                    return PlainTextResponse("not authenticated", status_code=401)
                return self.redirect("/setup" if first_run else "/login")
            # A temporary password must be replaced before anything else is
            # reachable.
            if must_change and path not in ("/profile", "/profile/password", "/logout"):
                return self.redirect("/profile")
            # The wizard creates the account BEFORE it has finished, so from
            # there on a session exists and every page would answer: leaving
            # mid-wizard would mean a half-configured app. Setup is finished when
            # the draft is discarded. `/logout` stays open.
            if self.wizard.in_progress() and path != "/logout":
                if not page:
                    return PlainTextResponse("setup is not finished", status_code=503)
                return self.redirect(self.wizard_url())
            return await call_next(request)

        @app.middleware("http")
        async def security_headers(request: Request, call_next):
            """Headers every response carries. Outermost, so that a refusal and a
            redirect have them too.

            Nothing loads from a CDN, so every CSP source is `'self'`.
            **`'unsafe-inline'` is present and is the weak part**: the templates
            still carry inline blocks, so the real XSS defence is the escaping —
            stocktake decisions.md #97.
            """
            response = await call_next(request)
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("X-Frame-Options", "DENY")
            response.headers.setdefault("Referrer-Policy", "same-origin")
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                "font-src 'self'; connect-src 'self'; form-action 'self'; "
                "base-uri 'self'; frame-ancestors 'none'")
            return response

    def wizard_url(self) -> str:
        """The step the wizard is actually on. NOT `/setup`: welcome closes the
        moment an account exists, so redirecting there sends somebody to /login,
        which sends them to /, which arrives back here — a loop."""
        from .database import source  # noqa: PLC0415 - read when asked
        from .routes.setup import URLS  # noqa: PLC0415

        return URLS[self.wizard.next_step(
            database_configured=source(self.settings).configured,
            account_exists=self.accounts_exist())]

    # ----------------------------------------------------------------------- #
    # Refusals and faults, as pages
    # ----------------------------------------------------------------------- #

    def error_page(self, request: Request, status: int, message: str,
                   headers: dict | None = None) -> HTMLResponse:
        """Every refusal and fault a browser meets. No session is read for it:
        a fault may be the database itself, so the page has no nav."""
        heading = ("Something went wrong" if status >= 500
                   else {403: "Not allowed", 404: "Not found",
                         410: "Switched off"}.get(status, "That didn't work"))
        return self.templates.TemplateResponse(
            request, "error.html",
            {"auth": None, "heading": heading, "message": message[:1].upper() + message[1:]},
            status_code=status, headers=headers)

    def _add_error_pages(self) -> None:
        app = self.app

        @app.exception_handler(StarletteHTTPException)
        async def refused(request: Request, exc: StarletteHTTPException):
            if exc.status_code < 400 or not wants_page(request):
                return await http_exception_handler(request, exc)
            phrase = HTTPStatus(exc.status_code).phrase
            message = exc.detail if isinstance(exc.detail, str) and exc.detail != phrase else ""
            return self.error_page(
                request, exc.status_code,
                message or _SAID_PLAINLY.get(exc.status_code, f"{phrase}."), exc.headers)

        @app.exception_handler(auth.NoTenant)
        async def nowhere(request: Request, exc: auth.NoTenant):
            """A way out of belonging to nothing, rather than a refusal on every
            page there is."""
            if not wants_page(request):
                return await http_exception_handler(request, exc)
            return self.templates.TemplateResponse(
                request, "nowhere.html", {"auth": None, "csrf": exc.csrf}, status_code=403)

        @app.exception_handler(Exception)
        async def fault(request: Request, exc: Exception):
            """Saying nothing of the code. The server still logs the traceback:
            Starlette raises it again after this."""
            if wants_page(request):
                return self.error_page(request, 500, "This could not be finished. The "
                                                     "application's log has the details.")
            return PlainTextResponse("Internal Server Error", status_code=500)

        @app.exception_handler(RequestValidationError)
        async def validation_failed(request: Request, exc: RequestValidationError):
            """FastAPI's own 422, able to say what it refused.

            The default echoes each bad value back as `input`, and a bare NaN in
            a JSON body cannot be written back out as JSON, so a request rightly
            refused ended in a 500. A browser gets a page naming the fields.
            """
            if wants_page(request):
                fields = sorted({str(error["loc"][-1]).replace("_", " ")
                                 for error in exc.errors()})
                return self.error_page(request, 422,
                                       f"Missing or unreadable: {', '.join(fields)}.")
            return JSONResponse(status_code=422,
                                content={"detail": jsonable_encoder(_finite(exc.errors()))})

    # ----------------------------------------------------------------------- #
    # What runs in the background
    # ----------------------------------------------------------------------- #

    @asynccontextmanager
    async def _lifespan(self, _app):
        tasks = []
        if self.settings.maintenance.enabled:
            tasks.append(asyncio.create_task(self._maintenance_loop()))
        if self.siblings:
            tasks.append(asyncio.create_task(self._links_loop()))
        yield
        for task in tasks:
            task.cancel()

    async def _await_database(self, what: str) -> None:
        """Block until the wizard has chosen a database, so a fresh install's
        first log lines are not two loops' tracebacks. Polling rather than an
        event because a poll cannot miss an edge."""
        if self.db.is_ready():
            return
        log.info("%s waiting: no database configured yet (finish the setup wizard)", what)
        while not self.db.is_ready():
            await asyncio.sleep(2)
        log.info("%s starting: database is now configured", what)

    async def _maintenance_loop(self) -> None:
        """Housekeeping, once at startup and daily thereafter. The schedule and
        the zone are read on every pass: the settings page applies them live."""
        loop = asyncio.get_running_loop()
        await self._await_database("maintenance")
        while True:
            try:
                await loop.run_in_executor(
                    None, maintenance.run, self.session, self.settings, self.housekeeping)
            except Exception:
                log.exception("maintenance run failed")
            now = clock.now()
            target = next_run(now, self.settings.maintenance.hour,
                              self.settings.maintenance.minute)
            await asyncio.sleep((target - now).total_seconds())

    async def _links_loop(self) -> None:
        """Fetch what the other apps hold, every so often. A page never waits on
        one: it reads what was last saved, and says when that was."""
        loop = asyncio.get_running_loop()
        await self._await_database("linked apps")
        while True:
            hours = self.settings.links.refresh_hours
            if hours:
                try:
                    await loop.run_in_executor(None, links.sync_all, self)
                except Exception:
                    log.exception("fetching from the linked apps failed")
            # Off still wakes, so that switching it on is not a restart.
            await asyncio.sleep(3600 * (hours or 1))


def next_run(now: dt.datetime, hour: int, minute: int) -> dt.datetime:
    """The next occurrence of hh:mm, today or tomorrow."""
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return target if target > now else target + dt.timedelta(days=1)


def wants_page(request: Request) -> bool:
    """A person in a browser, who gets a page rather than JSON. The API's
    clients, and a page's own fetch() calls, ask for anything else."""
    return (not request.url.path.startswith("/api/")
            and "text/html" in request.headers.get("accept", ""))


def _nul_refused() -> PlainTextResponse:
    return PlainTextResponse("Text can't contain a NUL character.", status_code=400)


def _finite(value):
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {k: _finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(v) for v in value]
    return value


# --------------------------------------------------------------------------- #
# Template filters
# --------------------------------------------------------------------------- #

def covered(figure: str) -> Markup:
    """Somebody's own figure, as everything that prints one has to write it: a page
    left idle blurs what is in here, and nothing else."""
    return Markup('<span class="m">{}</span>').format(figure)


def money_html(value) -> Markup:
    """The digits, no symbol, for table cells, whose column header names the
    currency — money.py. Use `money_plain` inside an HTML attribute."""
    return covered(money.plain(value))


def whole_money_html(value) -> Markup:
    """The same to the dollar, for what was never good to the cent."""
    return covered(money.whole_plain(value))


def cash_html(value, currency: str | None = None) -> Markup:
    """The amount WITH its symbol, for headline numbers that have no column
    header to carry it."""
    return covered(money.text(value, currency))


def whole_html(value, currency: str | None = None) -> Markup:
    """The same to the dollar."""
    return covered(money.whole(value, currency))


def trend(value: Decimal | float | None) -> str:
    """`up`, `down`, or nothing: no change is neither a gain nor a loss."""
    if value is None or value == 0:
        return ""
    return "up" if value > 0 else "down"


def arrow(value) -> Markup | str:
    """Direction as a glyph beside the colour, which ~8% of men cannot tell
    apart. Nothing for no change."""
    way = trend(value)
    if not way:
        return ""
    return Markup(f'<span class="dir" aria-hidden="true">{"▲" if way == "up" else "▼"}</span>')


# --------------------------------------------------------------------------- #
# What a route checks
# --------------------------------------------------------------------------- #

def require_admin(ctx) -> None:
    """The person runs the install: its accounts and its settings."""
    if not ctx.is_admin:
        raise HTTPException(403, "admin only")


def require_owner(ctx) -> None:
    """The person runs this tenant: its settings and its people."""
    if not ctx.is_owner:
        raise HTTPException(403, "only an admin of this one can do that")


def require_write(ctx) -> None:
    if not ctx.can_write:
        raise HTTPException(403, "you have read-only access here")


async def allow_write(request: Request, ctx, db) -> None:
    """What a form that changes a tenant has to pass, whatever it is about: it came
    from this app's own page, and whoever sent it may write here."""
    await auth.verify_csrf(request, db)
    require_write(ctx)
