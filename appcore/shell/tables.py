"""The tables every app in the suite has: accounts, sign-in, and sharing.

An app calls `declare()` once, in its own `models.py`, naming what it shares
out: a portfolio, a plan, a taxpayer. That word names the tables and columns,
so a database reads as the app's own (`plan_member.plan_id`), while the code
here says `Member.tenant_id` whichever app it is running in.

    tables = declare("plan", tenant=PlanColumns)

    class Pot(tables.Scoped, Base):       # a table holding one plan's data
        __tablename__ = "pot"

The app owns the result: these are ordinary models on `appcore.Base`, the app's
own Alembic history creates them, and nothing here ships a migration.

One app per process, which `appcore.Base` already assumes, so what was declared
is kept on `t` for the rest of this package to read.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Annotated, Any

from pydantic import Field
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    false,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from appcore import Base, JSONType

# The largest id a row can have. Ids are INTEGER, four bytes on Postgres, so a
# bigger number names nothing, and from 2**63 looking one up was itself a 500:
# an OverflowError on SQLite, "integer out of range" on Postgres. A route takes
# an id as `RowId`, so FastAPI refuses it first (422). In a form it has to be
# `Annotated[RowId, Form()]`: `RowId = Form(...)` replaces the bounds and
# silently drops them.
ROW_ID_MAX = 2**31 - 1
RowId = Annotated[int, Field(ge=1, le=ROW_ID_MAX)]


def row_id(raw: str) -> int | None:
    """An id as a form, a cookie or a query string sends it, else None. ASCII
    digits only: `isdigit()` also passes "²", which `int()` cannot parse, and
    5000 digits, which it refuses."""
    return int(raw) if re.fullmatch(r"[0-9]{1,18}", raw) else None


# Deliberately coarse. owner: manage the people and the settings. member:
# record and edit. viewer: read everything, change nothing — for showing family
# the numbers without risking an edit.
MEMBER_ROLES = ("owner", "member", "viewer")
WRITE_ROLES = ("owner", "member")
THEMES = ("auto", "light", "dark")
ACCENTS = ("blue", "teal", "violet", "amber")
NAV_STYLES = ("both", "text", "icon")


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _new_public_id() -> str:
    """A random UUID4 as text.

    Text rather than a native UUID column because Postgres has one and SQLite
    does not, and the apps ship on both.
    """
    return str(uuid.uuid4())


class Declared:
    """What the app declared, read as `t.User`, `t.Tenant` and so on."""

    def __init__(self) -> None:
        self.name = ""                          # "plan": the tenant's table
        self.scoped_models: list[type] = []     # every table with a tenant's data

    def __getattr__(self, name: str):
        # Only reached for a name that was never set.
        raise AttributeError(
            f"no table called {name}: call appcore.shell.tables.declare() in the "
            "app's models before using the shell")


t = Declared()


class _Nothing:
    """No extra columns."""


def declare(noun: str, *, tenant: type = _Nothing, user: type = _Nothing) -> Declared:
    """Build the shell's models around a tenant called `noun`.

    `tenant` and `user` are plain classes holding whatever columns the app adds
    to each. Everything else is the same in every app, and declared here.
    """
    if t.name:
        raise RuntimeError(f"the shell's tables are already declared, for a {t.name}")

    # Many columns below carry BOTH `default=` and `server_default=`. They are
    # different mechanisms and the pair must stay in step — stocktake
    # decisions.md #31.

    def to_tenant(*, primary_key: bool = False, index: bool = True):
        return mapped_column(
            f"{noun}_id", ForeignKey(f"{noun}.id", ondelete="CASCADE"),
            primary_key=primary_key, index=index)

    class Tenant(tenant, Base):  # type: ignore[misc, valid-type]
        """What is shared out: one person's own, or one several contribute to."""

        __tablename__ = noun

        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(String(80))
        created_at: Mapped[dt.datetime] = mapped_column(
            DateTime(timezone=True), default=_utcnow)

        members: Mapped[list[Any]] = relationship(
            "Member", back_populates="tenant", cascade="all, delete-orphan")

    class User(user, Base):  # type: ignore[misc, valid-type]
        __tablename__ = "user"

        id: Mapped[int] = mapped_column(primary_key=True)
        # A stable, opaque identifier for this account, safe to hand to another
        # application: the `sub` it would be known by if this app signed people
        # in to the others. Never reissued — stocktake decisions.md #23, #24.
        public_id: Mapped[str] = mapped_column(
            String(36), index=True, default=_new_public_id)
        email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
        # What a sign-in opens. NULL means the last one opened, from a cookie
        # holding only its id; either is used only while the person is a member
        # of it.
        default_tenant_id: Mapped[int | None] = mapped_column(
            f"default_{noun}_id",
            ForeignKey(f"{noun}.id", name=f"fk_user_default_{noun}", ondelete="SET NULL"))
        name: Mapped[str] = mapped_column(String(120))
        # NULL where the account signs in another way: one provisioned by an
        # identity provider never had one. `auth.verify_password` refuses None
        # rather than treating it as "any password" — stocktake decisions.md #120.
        password_hash: Mapped[str | None] = mapped_column(String(255))  # argon2id
        is_active: Mapped[bool] = mapped_column(
            Boolean, default=True, server_default=true())
        # The first account (via /setup) is admin: it manages the others.
        is_admin: Mapped[bool] = mapped_column(
            Boolean, default=False, server_default=false())
        # Forces a password change at next login (admin-created / reset accounts).
        must_change_password: Mapped[bool] = mapped_column(
            Boolean, default=False, server_default=false())
        # TOTP second factor, stored as issued: base32, in the clear. Encrypting
        # it here would be theatre, because the key would live in the same
        # process. NULL = never enrolled; `totp_enabled_at` set = enforced.
        totp_secret: Mapped[str | None] = mapped_column(String(64))
        totp_enabled_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
        # The 30-second step of the last code accepted, so no code is accepted
        # twice (RFC 6238 §5.2) — twofactor.accept_code. Cleared with the secret.
        totp_last_step: Mapped[int | None] = mapped_column(Integer)
        # Appearance belongs to the person, not to what they share.
        theme: Mapped[str] = mapped_column(          # auto|light|dark
            String(8), default="auto", server_default="auto")
        accent: Mapped[str] = mapped_column(
            String(8), default="blue", server_default="blue")
        nav_style: Mapped[str] = mapped_column(      # both|text|icon
            String(8), default="both", server_default="both")
        # Nav keys this person has hidden. NULL means "hide nothing", so an
        # account that has never opened the setting keeps the bar it has.
        nav_hidden: Mapped[list | None] = mapped_column(JSONType)
        # Colours this person has overridden, as {mode: {token: "#rrggbb"}} —
        # theming.py. NULL means "the built-in palette", so a later change to the
        # defaults reaches everyone who has not chosen, and nobody who has.
        theme_colors: Mapped[dict | None] = mapped_column(JSONType)
        # When this person was last shown their recovery codes. NULL means
        # never. Codes nobody has seen are codes nobody has, so this drives a
        # banner rather than a quiet note on the profile page.
        recovery_codes_seen_at: Mapped[dt.datetime | None] = mapped_column(
            DateTime(timezone=True))
        created_at: Mapped[dt.datetime] = mapped_column(
            DateTime(timezone=True), default=_utcnow)

        __table_args__ = (UniqueConstraint("public_id", name="uq_user_public_id"),)

    class Member(Base):
        __tablename__ = f"{noun}_member"

        id: Mapped[int] = mapped_column(primary_key=True)
        tenant_id: Mapped[int] = to_tenant()
        user_id: Mapped[int] = mapped_column(
            ForeignKey("user.id", ondelete="CASCADE"), index=True)
        role: Mapped[str] = mapped_column(
            String(8), default="member", server_default="member")
        created_at: Mapped[dt.datetime] = mapped_column(
            DateTime(timezone=True), default=_utcnow)

        tenant: Mapped[Any] = relationship("Tenant", back_populates="members")
        user: Mapped[Any] = relationship("User")

        __table_args__ = (
            UniqueConstraint(f"{noun}_id", "user_id", name=f"uq_member_{noun}_user"),
            CheckConstraint("role IN ('owner','member','viewer')", name="member_role"),
        )

    class ApiKey(Base):
        """Machine access for the other apps in the suite, belonging to the
        PERSON who made it — stocktake decisions.md #128.

        It reaches the tenants chosen when it was made (`ApiKeyTenant`), picked
        from its creator's own, and never does more in one than its creator can
        do there now: `auth.api_session` checks that on every request.

        Same token discipline as sessions: the raw key is shown once and only its
        SHA-256 is stored. `prefix` is the leading public chunk, kept so a key is
        identifiable in the UI and in logs without being usable.
        """

        __tablename__ = "api_key"

        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(String(80))
        key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
        prefix: Mapped[str] = mapped_column(String(16))
        # "read" or "read,write".
        scopes: Mapped[str] = mapped_column(
            String(32), default="read", server_default="read")
        created_by: Mapped[int | None] = mapped_column(
            ForeignKey("user.id", ondelete="SET NULL"))
        created_at: Mapped[dt.datetime] = mapped_column(
            DateTime(timezone=True), default=_utcnow)
        last_used_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
        revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

        tenants: Mapped[list[Any]] = relationship(
            "Tenant", secondary=f"api_key_{noun}", order_by="Tenant.name")

        @property
        def can_write(self) -> bool:
            return "write" in self.scopes.split(",")

        @property
        def active(self) -> bool:
            return self.revoked_at is None

    class ApiKeyTenant(Base):
        """One tenant a key reaches. Chosen when the key is made, from its
        creator's own; whether the creator is STILL a member there is checked at
        use, not here."""

        __tablename__ = f"api_key_{noun}"

        api_key_id: Mapped[int] = mapped_column(
            ForeignKey("api_key.id", ondelete="CASCADE"), primary_key=True)
        tenant_id: Mapped[int] = to_tenant(primary_key=True)

    class UserSession(Base):
        """Server-side session; the cookie holds a 256-bit token, we store its
        SHA-256. Sliding expiry. (Named UserSession so it never reads as a
        SQLAlchemy Session.)"""

        __tablename__ = "user_session"

        id: Mapped[int] = mapped_column(primary_key=True)
        token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
        user_id: Mapped[int] = mapped_column(
            ForeignKey("user.id", ondelete="CASCADE"), index=True)
        # Which tenant this session is acting in. Scoped queries take the id
        # from HERE, never from a form field or query string.
        active_tenant_id: Mapped[int | None] = mapped_column(
            f"active_{noun}_id", ForeignKey(f"{noun}.id", ondelete="SET NULL"))
        csrf_token: Mapped[str] = mapped_column(String(64))
        created_at: Mapped[dt.datetime] = mapped_column(
            DateTime(timezone=True), default=_utcnow)
        last_seen_at: Mapped[dt.datetime] = mapped_column(
            DateTime(timezone=True), default=_utcnow)
        expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), index=True)
        # Whether this session began at an identity provider. Signing out then
        # means signing out there too, but only for the sessions that did.
        via_oidc: Mapped[bool] = mapped_column(
            Boolean, default=False, server_default=false())
        # The PROVIDER'S id for its own session, from the ID token's `sid`: what
        # a back-channel logout is keyed on — stocktake decisions.md #127.
        oidc_sid: Mapped[str | None] = mapped_column(String(255), index=True)
        # The recovery-codes banner, put away for THIS session. Deliberately not
        # on the user: codes nobody has saved are codes nobody has.
        codes_banner_hidden: Mapped[bool] = mapped_column(
            Boolean, default=False, server_default=false())
        # Where this session was created. Captured once at login and never
        # updated. The UA is truncated: it is only parsed into "Firefox on
        # macOS", and the full string is a fingerprint with no reason to be kept.
        ip: Mapped[str | None] = mapped_column(String(45))
        user_agent: Mapped[str | None] = mapped_column(String(200))
        # Enforces ONE recovery code per sign-in — stocktake decisions.md #45.
        recovery_spent: Mapped[bool] = mapped_column(
            Boolean, default=False, server_default=false())
        # Half-authenticated: the password was right but the second factor
        # hasn't been given yet. `auth.load_session` refuses these outright, so
        # the refusal lives at the single choke point on purpose.
        awaiting_totp: Mapped[bool] = mapped_column(
            Boolean, default=False, server_default=false())

        user: Mapped[Any] = relationship("User")

    class LoginAttempt(Base):
        """One row per login attempt, for lockout. Not a long-term audit log."""

        __tablename__ = "login_attempt"

        id: Mapped[int] = mapped_column(primary_key=True)
        email: Mapped[str] = mapped_column(String(320), index=True)  # lowercased
        ip: Mapped[str] = mapped_column(String(45))
        success: Mapped[bool] = mapped_column(
            Boolean, default=False, server_default=false())
        created_at: Mapped[dt.datetime] = mapped_column(
            DateTime(timezone=True), default=_utcnow, index=True)

    class RecoveryCode(Base):
        """A single-use way back in when the authenticator app is gone.

        Hashed like a session token and for the same reason. Marked used rather
        than deleted, so "you have 3 of 16 left" is answerable and a replay is
        distinguishable from a code that was never issued.
        """

        __tablename__ = "recovery_code"

        id: Mapped[int] = mapped_column(primary_key=True)
        user_id: Mapped[int] = mapped_column(
            ForeignKey("user.id", ondelete="CASCADE"), index=True)
        code_hash: Mapped[str] = mapped_column(String(64), index=True)  # sha256
        used_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
        created_at: Mapped[dt.datetime] = mapped_column(
            DateTime(timezone=True), default=_utcnow)

    class WebauthnCredential(Base):
        """One enrolled passkey or security key. Written by `passkeys.py`.

        Credentials bind permanently to the rp_id they were registered under, so
        a passkey created at one hostname will not work from another. The
        canonical domain has to be settled before anyone enrols.
        """

        __tablename__ = "webauthn_credential"

        id: Mapped[int] = mapped_column(primary_key=True)
        user_id: Mapped[int] = mapped_column(
            ForeignKey("user.id", ondelete="CASCADE"), index=True)
        # Base64url of the raw credential id handed back by the authenticator.
        credential_id: Mapped[str] = mapped_column(String(255), index=True)
        public_key: Mapped[str] = mapped_column(String(1024))  # COSE key, base64url
        # Replay defence: authenticators that implement it return a counter that
        # must never go backwards. Most passkeys always send 0, which means "no
        # counter" rather than "replayed".
        sign_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
        transports: Mapped[str | None] = mapped_column(String(80))  # usb,nfc,ble,internal
        name: Mapped[str | None] = mapped_column(String(80))  # "YubiKey 5C", "iPhone"
        rp_id: Mapped[str] = mapped_column(String(253))  # what it was registered under
        created_at: Mapped[dt.datetime] = mapped_column(
            DateTime(timezone=True), default=_utcnow)
        last_used_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

        __table_args__ = (
            UniqueConstraint("credential_id", name="uq_webauthn_credential_id"),)

    class WebauthnChallenge(Base):
        """One issued challenge, waiting for the browser to come back with it.

        A WebAuthn ceremony is two requests, and the server has to remember the
        nonce between them. The browser holds only a random token, stored HASHED,
        so a database copy cannot be replayed. `user_id` is null for a sign-in:
        that ceremony is discoverable, and the authenticator names the account.
        """

        __tablename__ = "webauthn_challenge"

        id: Mapped[int] = mapped_column(primary_key=True)
        token_hash: Mapped[str] = mapped_column(String(64), index=True)
        challenge: Mapped[str] = mapped_column(String(255))  # base64url
        user_id: Mapped[int | None] = mapped_column(
            ForeignKey("user.id", ondelete="CASCADE"), index=True)
        created_at: Mapped[dt.datetime] = mapped_column(
            DateTime(timezone=True), default=_utcnow)
        expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))

        __table_args__ = (
            UniqueConstraint("token_hash", name="uq_webauthn_challenge_token"),)

    class ExternalIdentity(Base):
        """One account, as one identity provider knows it.

        Matched on `(issuer, subject)` and never on the email address: an address
        is something a directory can often be *told*, so matching on it would be
        a way to take over an existing account — stocktake decisions.md #119.
        """

        __tablename__ = "external_identity"

        id: Mapped[int] = mapped_column(primary_key=True)
        user_id: Mapped[int] = mapped_column(
            ForeignKey("user.id", ondelete="CASCADE"), index=True)
        issuer: Mapped[str] = mapped_column(String(255), index=True)
        subject: Mapped[str] = mapped_column(String(255))
        # What the provider called them when they linked. For the profile page
        # only; it is never matched on.
        email: Mapped[str | None] = mapped_column(String(320))
        created_at: Mapped[dt.datetime] = mapped_column(
            DateTime(timezone=True), default=_utcnow)
        last_used_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

        __table_args__ = (
            UniqueConstraint("issuer", "subject", name="uq_external_identity_subject"),)

    class Invite(Base):
        """An offer of access to one tenant, at one role, for one person.

        Single use, revocable, and stored HASHED. The URL is a credential for as
        long as it is live: whoever holds it gets the role it names, so it is
        shown once and a database copy cannot be replayed.
        """

        __tablename__ = f"{noun}_invite"

        id: Mapped[int] = mapped_column(primary_key=True)
        token_hash: Mapped[str] = mapped_column(String(64), index=True)
        tenant_id: Mapped[int] = to_tenant()
        role: Mapped[str] = mapped_column(String(20))
        # Who is answerable for it. Kept after use, because "who let this person
        # in" is the question an owner asks later.
        created_by: Mapped[int | None] = mapped_column(
            ForeignKey("user.id", ondelete="SET NULL"))
        created_at: Mapped[dt.datetime] = mapped_column(
            DateTime(timezone=True), default=_utcnow)
        expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
        # Spent and withdrawn are different states and both are worth keeping.
        used_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
        used_by: Mapped[int | None] = mapped_column(
            ForeignKey("user.id", ondelete="SET NULL"))
        revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

        __table_args__ = (
            UniqueConstraint("token_hash", name=f"uq_{noun}_invite_token"),)

    class OidcState(Base):
        """One sign-in attempt through a provider, between the two requests.

        `state` defends the callback against forgery, `nonce` ties the ID token
        to this attempt, and the PKCE verifier proves the code is redeemed by
        whoever asked for it. `invite_id` rather than the invite's token: the
        token is a credential, and this row would otherwise hold a live one.
        """

        __tablename__ = "oidc_state"

        id: Mapped[int] = mapped_column(primary_key=True)
        token_hash: Mapped[str] = mapped_column(String(64), index=True)
        state: Mapped[str] = mapped_column(String(64))
        nonce: Mapped[str] = mapped_column(String(64))
        verifier: Mapped[str] = mapped_column(String(128))
        invite_id: Mapped[int | None] = mapped_column(
            ForeignKey(f"{noun}_invite.id", ondelete="SET NULL"))
        # Set when the attempt started from the profile page: the identity that
        # comes back is attached to THIS account rather than signing one in.
        link_user_id: Mapped[int | None] = mapped_column(
            ForeignKey("user.id", ondelete="CASCADE"))
        created_at: Mapped[dt.datetime] = mapped_column(
            DateTime(timezone=True), default=_utcnow)
        expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))

        __table_args__ = (
            UniqueConstraint("token_hash", name="uq_oidc_state_token"),)

    class Scoped:
        """A table holding one tenant's data: subclass this and `Base`.

        Subclassing is the whole registration. `tenancy` filters every table
        that does, so there is no list to forget to add one to.
        """

        tenant_id: Mapped[int] = to_tenant()

        def __init_subclass__(cls, **kwargs) -> None:
            super().__init_subclass__(**kwargs)
            t.scoped_models.append(cls)

    class Link(Scoped, Base):
        """Another app in the suite this tenant reads from — `links.py`.

        `key` is that app's API key as issued, because it has to be sent. It is a
        live credential at rest: never rendered back, never logged, and removed
        with the link.
        """

        __tablename__ = "link"

        id: Mapped[int] = mapped_column(primary_key=True)
        app: Mapped[str] = mapped_column(String(32))
        key: Mapped[str] = mapped_column(String(255))
        # Which of its tenants. A key can reach several, and the name is kept so
        # the page can say which without asking.
        remote_id: Mapped[int | None] = mapped_column(Integer)
        remote_name: Mapped[str | None] = mapped_column(String(80))
        created_by: Mapped[int | None] = mapped_column(
            ForeignKey("user.id", ondelete="SET NULL"))
        created_at: Mapped[dt.datetime] = mapped_column(
            DateTime(timezone=True), default=_utcnow)
        # The last attempt, and the last that worked: a page has to be able to
        # say its figures are old without a request to find out.
        tried_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
        synced_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
        problem: Mapped[str | None] = mapped_column(String(300))

        __table_args__ = (
            UniqueConstraint(f"{noun}_id", "app", name=f"uq_link_{noun}_app"),)

    t.name = noun
    for model in (Tenant, User, Member, ApiKey, ApiKeyTenant, UserSession, LoginAttempt,
                  RecoveryCode, WebauthnCredential, WebauthnChallenge, ExternalIdentity,
                  Invite, OidcState, Scoped, Link):
        setattr(t, model.__name__, model)
    return t
