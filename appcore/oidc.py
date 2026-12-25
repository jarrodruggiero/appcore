"""OpenID Connect, as a relying party: hand sign-in to somebody else's IdP.

Here rather than in an application because none of it is about that
application — it turns an authorisation code into a verified identity and knows
nothing about what happens next. Storage, account linking and provisioning are
the caller's business and are deliberately absent.

**Nothing here runs unless it is configured.** No discovery on import, no
background refresh: the first outbound request happens when somebody presses
the sign-in button. An installation that leaves this off makes no requests at
all.

Three things this file exists to get right:

* **The ID token is verified, not decoded.** Signature against the issuer's
  published keys, then issuer, audience, expiry and nonce. A decoded-but-
  unverified token is a value the caller chose.
* **`state` and `nonce` are the caller's to store.** They are returned for the
  application to keep somewhere single-use; this module only checks what comes
  back against what it is given.
* **PKCE always.** The spec makes it optional for confidential clients. It
  costs one hash and removes a whole class of code-interception bug. It is
  also what carries a public client, where `client_auth` is `none` and the
  verifier is the only thing proving the redemption.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import secrets
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

# An IdP that has gone away must not hold a web worker open.
TIMEOUT_SECONDS = 10
USER_AGENT = "appcore"
_UNREADABLE = "The identity provider's address answered, but not the way a provider does."

# The one member a back-channel logout token's `events` claim must carry.
# Checking it is what stops an ID TOKEN being accepted as an instruction to log
# somebody out: same key, same issuer, same audience, and the token an attacker
# is most likely to have seen.
BACKCHANNEL_EVENT = "http://schemas.openid.net/event/backchannel-logout"


class OidcError(Exception):
    """A sign-in that could not be completed. The message is safe to show."""


@dataclass
class Provider:
    """A configured identity provider, and what discovery told us about it."""

    issuer: str
    client_id: str
    client_secret: str | None
    redirect_uri: str
    scopes: tuple[str, ...] = ("openid", "email", "profile")
    # `basic` sends the secret as client_secret_basic; `none` is a public
    # client. Explicit rather than inferred from a missing secret, so a secret
    # dropped from the environment fails instead of downgrading — decisions.md #121.
    client_auth: str = "basic"
    # Filled by `discover()`. Cached on the instance rather than globally so a
    # settings change takes effect without a process restart.
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Identity:
    """Who the provider says this is. Claims beyond these stay unread — a
    relying party that maps groups to roles is a bigger promise than
    authenticating somebody."""

    subject: str
    issuer: str
    email: str | None
    email_verified: bool
    name: str | None
    # NOT a claim about the person: `sid` identifies the PROVIDER'S session,
    # and it is here because it arrives in the same token and nothing else can
    # carry it. An application that stores it can end exactly the session a
    # back-channel logout names, rather than every session this subject holds.
    # None when the provider issues no `sid`.
    session_id: str | None = None


@dataclass(frozen=True)
class LogoutNotice:
    """A verified instruction from the provider that a session has ended.

    `session_id` is the precise form and `subject` the blunt one. A token may
    carry either — the spec requires at least one — so the caller is told which
    it got rather than handed one shape and left to guess: ending every session
    for a subject when the provider named one is more than it asked for.

    What to DO about it is the application's. This says only that a genuine
    provider said so, and about whom.
    """

    issuer: str
    subject: str | None
    session_id: str | None


# --------------------------------------------------------------------------- #
# Talking to the provider
# --------------------------------------------------------------------------- #

def _fetch(url: str, data: dict[str, str] | None = None,
           auth: tuple[str, str] | None = None) -> dict:
    """One request to the provider. Separate so tests can stub exactly this.

    A test that reaches a real IdP would pass or fail on somebody else's
    uptime, so every test here stubs this rather than reaching the network.
    """
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    body = None
    if data is not None:
        body = urllib.parse.urlencode(data).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if auth is not None:
        token = base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
        headers["Authorization"] = f"Basic {token}"
    try:
        request = urllib.request.Request(url, data=body, headers=headers)
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            body = response.read()
    except urllib.error.HTTPError as exc:
        # The body carries the provider's own `error_description`, which says
        # far more than "HTTP 400" — a wrong client secret reads as exactly
        # that, and guessing is what makes this hard to set up.
        detail = ""
        try:
            detail = json.loads(exc.read().decode()).get("error_description", "")
        except Exception:  # noqa: BLE001 - the body may be anything at all
            pass
        raise OidcError(f"The identity provider refused: {detail or exc.reason}") from exc
    except (OSError, ValueError, http.client.InvalidURL) as exc:
        raise OidcError(f"Could not reach the identity provider: {exc}") from exc
    except http.client.HTTPException as exc:
        # Something is there. It doesn't speak HTTP, or stopped half way.
        raise OidcError(_UNREADABLE) from exc
    try:
        answer = json.loads(body)
    except ValueError as exc:
        raise OidcError(_UNREADABLE) from exc
    if not isinstance(answer, dict):
        raise OidcError(_UNREADABLE)
    return answer


def discover(provider: Provider) -> dict:
    """The provider's published configuration, fetched once per Provider.

    The issuer in the document must match the one configured. A document that
    names a different issuer is either a misconfiguration or somebody else's
    provider answering, and both should stop here.
    """
    if provider.metadata:
        return provider.metadata
    url = provider.issuer.rstrip("/") + "/.well-known/openid-configuration"
    document = _fetch(url)
    if str(document.get("issuer")).rstrip("/") != provider.issuer.rstrip("/"):
        raise OidcError(
            "The provider's configuration names a different issuer "
            f"({document.get('issuer')!r}) than the one configured.")
    for required in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not document.get(required):
            raise OidcError(f"The provider did not publish a {required}.")
    provider.metadata = document
    return document


# --------------------------------------------------------------------------- #
# The redirect out
# --------------------------------------------------------------------------- #

def _verifier() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


def end_session_url(provider: Provider, *, id_token: str | None = None,
                    redirect_to: str | None = None) -> str | None:
    """Where to send somebody to sign out of the PROVIDER too, or None.

    Optional in the discovery document and absent from several providers, so
    None is an ordinary answer rather than a failure — the local sign-out has
    already happened by the time this is asked.
    """
    document = discover(provider)
    endpoint = document.get("end_session_endpoint")
    if not endpoint:
        return None
    query = {"client_id": provider.client_id}
    if id_token:
        query["id_token_hint"] = id_token
    if redirect_to:
        query["post_logout_redirect_uri"] = redirect_to
    return f"{endpoint}?{urllib.parse.urlencode(query)}"


def begin(provider: Provider) -> tuple[str, dict[str, str]]:
    """Where to send the browser, and what the caller must remember.

    The second value is opaque to the caller beyond needing to survive until
    the callback: `state` defends the callback against forgery, `nonce` ties
    the ID token to this attempt, and the PKCE verifier proves the code is
    being redeemed by whoever asked for it.
    """
    document = discover(provider)
    verifier, challenge = _verifier()
    pending = {
        "state": secrets.token_urlsafe(32),
        "nonce": secrets.token_urlsafe(32),
        "verifier": verifier,
    }
    query = urllib.parse.urlencode({
        "response_type": "code",
        "client_id": provider.client_id,
        "redirect_uri": provider.redirect_uri,
        "scope": " ".join(provider.scopes),
        "state": pending["state"],
        "nonce": pending["nonce"],
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    return f"{document['authorization_endpoint']}?{query}", pending


# --------------------------------------------------------------------------- #
# The callback
# --------------------------------------------------------------------------- #

def _basic_auth(provider: Provider) -> tuple[str, str] | None:
    """The token request's credentials, or None for a public client.

    Only the exact value `none` drops them: an unrecognised setting has to
    authenticate, or a typo would be a silent downgrade — decisions.md #121.
    """
    if provider.client_auth == "none":
        return None
    if not provider.client_secret:
        # Names the condition, not the settings that fix it: this module is
        # lifted into applications where those keys do not exist. The caller
        # knows what its own configuration is called — decisions.md #122.
        raise OidcError(
            "This client is configured to authenticate with a secret and has "
            "none. Either give it one, or configure it as a public client.")
    return provider.client_id, provider.client_secret


def complete(provider: Provider, *, code: str, pending: dict[str, str]) -> Identity:
    """Redeem the code and return the identity the ID token proves.

    `pending` is what `begin` handed out. The caller is responsible for having
    looked it up by the `state` the browser came back with, and for making that
    lookup single-use — a state that can be spent twice is not a defence.
    """
    document = discover(provider)
    tokens = _fetch(
        document["token_endpoint"],
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": provider.redirect_uri,
            "client_id": provider.client_id,
            "code_verifier": pending["verifier"],
        },
        auth=_basic_auth(provider),
    )
    raw = tokens.get("id_token")
    if not raw:
        raise OidcError("The provider returned no ID token.")
    return _verify(provider, raw, nonce=pending["nonce"])


def _verify(provider: Provider, raw: str, *, nonce: str) -> Identity:
    """Signature, issuer, audience, expiry, nonce — in that order, all of them.

    Decoding without verifying would make every claim below a value the caller
    chose, which is the difference between "signed in" and "said so".
    """
    import jwt  # noqa: PLC0415 - imported on use, like the other optional deps
    from jwt import PyJWKClient  # noqa: PLC0415

    document = discover(provider)
    try:
        key = PyJWKClient(document["jwks_uri"]).get_signing_key_from_jwt(raw)
        claims = jwt.decode(
            raw,
            key.key,
            algorithms=document.get("id_token_signing_alg_values_supported")
            or ["RS256"],
            audience=provider.client_id,
            issuer=provider.issuer,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except Exception as exc:
        raise OidcError(f"That sign-in could not be verified: {exc}") from exc

    # Checked here rather than left to the library: `nonce` is what ties this
    # token to the redirect this browser started, and PyJWT does not know it.
    if claims.get("nonce") != nonce:
        raise OidcError("That sign-in did not match the request that started it.")

    return Identity(
        subject=str(claims["sub"]),
        issuer=str(claims["iss"]),
        email=claims.get("email"),
        # Absent means NOT verified. Treating a missing claim as true is how an
        # unverified address ends up trusted enough to match an account.
        email_verified=bool(claims.get("email_verified")),
        name=claims.get("name") or claims.get("preferred_username"),
        # Stored by the application, used by back-channel logout. Protocol
        # machinery rather than a statement about the person — see `Identity`.
        session_id=claims.get("sid"),
    )


# --------------------------------------------------------------------------- #
# The provider telling us a session ended
# --------------------------------------------------------------------------- #

def verify_logout_token(provider: Provider, raw: str) -> LogoutNotice:
    """Check a back-channel `logout_token` and say what it names.

    **The signature is the whole authentication.** There is no client secret on
    this endpoint — the spec is explicit that the signed token exists "to
    prevent denial of service attacks by enabling the RP to verify that the
    logout request is coming from a legitimate party". So a PUBLIC client can
    implement this fully, and every check below is load-bearing.

    Two of those checks exist to stop an **ID token** being accepted as an
    instruction to log somebody out. An ID token carries the same signature,
    issuer and audience, and is the token most likely to have been seen by
    somebody — so the spec requires an `events` claim naming back-channel
    logout, and forbids a `nonce`. Both are checked here.

    `jti` is required and NOT remembered. Replaying an ID token would be a
    sign-in; replaying a logout token ends a session that is already ended, so
    the ledger a replay cache would cost buys an idempotent no-op. A token
    missing `jti` is still refused, because it is not a conforming one.

    Returns what the provider named. It does not decide what to end: sessions
    are the application's, and this module does not know what one is here.
    """
    import jwt  # noqa: PLC0415 - imported on use, like the other optional deps
    from jwt import PyJWKClient  # noqa: PLC0415

    document = discover(provider)
    try:
        key = PyJWKClient(document["jwks_uri"]).get_signing_key_from_jwt(raw)
        claims = jwt.decode(
            raw,
            key.key,
            algorithms=document.get("id_token_signing_alg_values_supported")
            or ["RS256"],
            audience=provider.client_id,
            issuer=provider.issuer,
            # `exp` is not in the spec's required list, but PyJWT enforces it
            # when present and a provider that sends one means it.
            options={"require": ["iat", "iss", "aud", "jti"]},
        )
    except Exception as exc:
        raise OidcError(f"That logout could not be verified: {exc}") from exc

    # A logout token MUST NOT carry a nonce. Its presence means this is an ID
    # token wearing a costume — see the docstring.
    if "nonce" in claims:
        raise OidcError("That logout token carries a nonce, so it is not one.")

    events = claims.get("events")
    if not isinstance(events, dict) or BACKCHANNEL_EVENT not in events:
        raise OidcError("That token does not announce a back-channel logout.")

    subject, session_id = claims.get("sub"), claims.get("sid")
    if not subject and not session_id:
        raise OidcError("That logout token names neither a session nor a subject.")

    return LogoutNotice(
        issuer=str(claims["iss"]),
        subject=str(subject) if subject else None,
        session_id=str(session_id) if session_id else None,
    )
