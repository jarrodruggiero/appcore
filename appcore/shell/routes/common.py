"""What more than one of these modules needs."""

from __future__ import annotations

import re
import urllib.parse

from fastapi import Request
from fastapi.responses import Response
from sqlalchemy import select

from .. import auth, federation, navigation, passkeys
from ..tables import row_id, t

# A query string and nothing else: no scheme, no host, no path, so the value can
# only ever be appended to a path the server chose.
_QUERY_ONLY = re.compile(r"^\?[A-Za-z0-9_=&%.,+:~-]*$")


def safe_query(back: str | None) -> str:
    return back if back and _QUERY_ONLY.match(back) else ""


def back_to_referer(request: Request, fallback: str = "/") -> str:
    """Where the request came from, or `fallback`.

    The PATH of the referer, never the whole header: it is client-supplied, and
    an absolute URL somebody else chose would be an open redirect.
    """
    path = urllib.parse.urlparse(request.headers.get("referer") or "").path
    return navigation.safe_path(path, fallback)


def name_or_email(name: str, email: str) -> str:
    """The name somebody typed, or their email when they left it blank.

    The fallback is a value the app picks, not text a person typed, so it is cut
    to the column. Typed text is refused instead, by `textfield`.
    """
    return (name.strip() or email.strip())[:t.User.name.type.length]


async def confirm_problem(request: Request, password: str) -> str | None:
    """A mismatch with the confirm field, when the form has one — the account
    forms do. Read from the raw form because an empty field would otherwise
    arrive as "not sent", and an empty confirm is a mismatch."""
    form = await request.form()
    if "confirm" in form and form.get("confirm") != password:
        return "The passwords don't match."
    return None


def passkeys_usable(shell, request: Request) -> bool:
    """Configured by the deployment, and reached over HTTPS: a browser refuses
    WebAuthn outside a secure context, so offering the button on plain HTTP is
    offering a failure with no visible cause."""
    return passkeys.configured(shell.settings) and auth.is_secure_request(
        request, shell.settings)


def oidc_context(shell) -> dict:
    """Whether to offer provider sign-in, and what to call it.

    No secure-context requirement, unlike passkeys: OIDC is a redirect, and the
    provider enforces its own transport. The redirect URL is the thing that has
    to be right, and it is declared rather than guessed.
    """
    return {"oidc_usable": federation.configured(shell.settings),
            "oidc_label": shell.settings.auth.oidc.button_label}


def _tenant_cookie(shell) -> str:
    return shell.cookie(shell.words.tenant)


def remember_tenant(shell, resp: Response, tenant_id: int | None) -> None:
    """Note which one is open, for the next sign-in on this browser.

    The id and nothing else, and a hint, never a credential: `landing_tenant`
    uses it only for one the person is a member of. It outlives the session on
    purpose. Set only once a sign-in is complete, never by a password still
    waiting on its code.
    """
    if tenant_id is not None:
        shell.set_cookie(resp, _tenant_cookie(shell), str(tenant_id), 365 * 86400)


def landing_tenant(shell, db, user, request: Request) -> int | None:
    """Where a sign-in lands. Shared by every way in, so they cannot drift.

    The one chosen in the profile; else the last one opened on this browser;
    else one they own before one merely shared with them — otherwise the lowest
    id wins, and someone invited into an older one opens somebody else's figures
    instead of their own. The first two count only while the person is still a
    member: the cookie is whatever the browser sends, and a default can outlast
    a membership.
    """
    mine = set(db.scalars(select(t.Member.tenant_id).where(t.Member.user_id == user.id)))
    remembered = row_id(request.cookies.get(_tenant_cookie(shell), ""))
    for wanted in (user.default_tenant_id, remembered):
        if wanted in mine:
            return wanted
    return db.scalar(
        select(t.Member.tenant_id)
        .where(t.Member.user_id == user.id)
        .order_by(t.Member.role != "owner",  # owners first
                  t.Member.tenant_id))
