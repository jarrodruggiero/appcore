"""What an application's tests stand in for: an identity provider, the other
applications it reads from, and the file a pay calculator makes.

Shipped rather than copied. Every application built on this needs them, and four
hand-written fakes would disagree about what a provider does long before anyone
noticed.

`FakeIdp` **really signs**: an RSA key generated in the test, and tokens
verified by the same code that verifies a real provider's. A stub returning
claims directly would agree that an unsigned token was fine, which is the one
thing worth checking.

Nothing here reaches the network — `install()` redirects both the discovery
fetch and the key lookup, and the suite that uses it should fail any test that
tries to open a socket.

    def test_a_signed_token_is_accepted(monkeypatch):
        idp = FakeIdp()
        idp.install(monkeypatch)
        provider = oidc.Provider(issuer=idp.issuer, client_id=idp.client_id,
                                 client_secret="s", redirect_uri=REDIRECT)
        url, pending = oidc.begin(provider)
        idp.claims = {"nonce": pending["nonce"]}
        identity = oidc.complete(provider, code="c", pending=pending)

`OtherApps` answers for the applications a `sibling.Client` asks, and keeps a list
of what it was asked.

`pay_calculator` writes the spreadsheet `paycalculator.read` reads.

`empty` takes every row out of a Postgres database between one test and the next.

`keeps_rows` runs an application's migrations over the rows a test has made.
"""

from __future__ import annotations

import base64
import datetime as dt
import io
import json
import urllib.parse
import zipfile
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Any, Self
from xml.sax.saxutils import escape

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, inspect, text

# The one member a logout token's `events` claim must carry. Taken from `oidc`
# rather than spelled twice: a test asserting that a WRONG event is refused
# needs the right one to contrast against, and two copies would drift.
from .oidc import BACKCHANNEL_EVENT

DEFAULT_ISSUER = "https://idp.example.test"
DEFAULT_CLIENT_ID = "an-application"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


class FakeIdp:
    """An identity provider: one key, a discovery document, and a token
    endpoint that mints whatever the test asks for.

    Set `claims` to override what the ID token says — a wrong `aud`, an expired
    `exp`, a `nonce` from somebody else's attempt. That is how the refusals are
    tested, and they are most of what matters.
    """

    def __init__(self, issuer: str = DEFAULT_ISSUER,
                 client_id: str = DEFAULT_CLIENT_ID):
        from cryptography.hazmat.primitives.asymmetric import rsa

        self.issuer = issuer
        self.client_id = client_id
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.kid = "test-key"
        self.claims: dict[str, Any] = {}
        # What actually reached the token endpoint, rather than what the caller
        # meant to send. `token_auth` is how a public client proves it sent no
        # credentials at all.
        self.token_requests: list[dict] = []
        self.token_auth: list[tuple[str, str] | None] = []
        self.omit_id_token = False
        self.omit_end_session = False

    # -- what the provider publishes ---------------------------------------- #

    def discovery(self) -> dict:
        document = {
            "issuer": self.issuer,
            "authorization_endpoint": f"{self.issuer}/authorize",
            "token_endpoint": f"{self.issuer}/token",
            "jwks_uri": f"{self.issuer}/jwks",
            "id_token_signing_alg_values_supported": ["RS256"],
        }
        if not self.omit_end_session:
            document["end_session_endpoint"] = f"{self.issuer}/end-session"
        return document

    def id_token(self, **overrides) -> str:
        import jwt

        now = dt.datetime.now(dt.UTC)
        claims = {
            "iss": self.issuer,
            "sub": "idp-subject-1",
            "aud": self.client_id,
            "iat": now,
            "exp": now + dt.timedelta(minutes=5),
            "email": "member@example.test",
            "email_verified": True,
            "name": "A Member",
            **self.claims,
            **overrides,
        }
        return jwt.encode(claims, self.key, algorithm="RS256",
                          headers={"kid": self.kid})

    def logout_token(self, **overrides) -> str:
        """A back-channel logout token, signed with the same key.

        Shipped here rather than hand-rolled per application, and defaulting to
        a CONFORMING token so a test that wants a refusal says which claim it
        is breaking: `logout_token(nonce="n")`, `logout_token(jti=None)`,
        `logout_token(events={...})`. Passing None for a claim removes it,
        which is how "required and missing" is expressed.

        **`self.claims` is deliberately NOT merged.** It configures the ID
        token, and after any sign-in it holds that sign-in's `nonce` — which
        would make the next logout token carry one, and a logout token with a
        nonce is refused by design. Use `**overrides` here instead.
        """
        import jwt

        now = dt.datetime.now(dt.UTC)
        claims = {
            "iss": self.issuer,
            "sub": "idp-subject-1",
            "aud": self.client_id,
            "iat": now,
            "exp": now + dt.timedelta(minutes=2),
            "jti": "logout-token-1",
            "sid": "session-1",
            "events": {BACKCHANNEL_EVENT: {}},
            **overrides,
        }
        return jwt.encode({k: v for k, v in claims.items() if v is not None},
                          self.key, algorithm="RS256",
                          headers={"kid": self.kid})

    # -- the stubs that stand in for the network ---------------------------- #

    def fetch(self, url: str, data: dict | None = None,
              auth: tuple[str, str] | None = None) -> dict:
        if url.endswith("/.well-known/openid-configuration"):
            return self.discovery()
        if url.endswith("/token"):
            self.token_requests.append(dict(data or {}))
            self.token_auth.append(auth)
            if self.omit_id_token:
                return {"access_token": "x"}
            return {"access_token": "x", "id_token": self.id_token()}
        raise AssertionError(f"unexpected request to {url}")

    def signing_key(self, token: str):  # noqa: ARG002 - matches PyJWKClient's
        """The public half, in the shape PyJWT's key lookup returns.

        Patched in place of `PyJWKClient.get_signing_key_from_jwt`, which would
        otherwise fetch the key set over HTTPS. The verification it wraps is
        left alone — that is the part worth exercising.
        """
        from jwt import PyJWK

        numbers = self.key.public_key().public_numbers()

        def b64(value: int) -> str:
            raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
            return base64.urlsafe_b64encode(raw).decode().rstrip("=")

        return PyJWK.from_dict({"kty": "RSA", "kid": self.kid, "alg": "RS256",
                                "use": "sig", "n": b64(numbers.n),
                                "e": b64(numbers.e)})

    def install(self, monkeypatch) -> FakeIdp:
        """Point appcore's OIDC client at this provider instead of the network."""
        from jwt import PyJWKClient

        from . import oidc

        monkeypatch.setattr(oidc, "_fetch", self.fetch)
        monkeypatch.setattr(PyJWKClient, "get_signing_key_from_jwt",
                            lambda _self, token: self.signing_key(token))
        return self


class OtherApps:
    """The other applications, as far as this one can tell: what each answers, and
    what it was asked.

        others = OtherApps().install(monkeypatch)
        others.answers["library/books"] = {"books": []}
        Client(LIBRARY, "http://library.example.test", "a key", 1).get("books")
        assert others.asked == ["library/books?shelf=1"]

    Each is known by the first part of its host name. A path nobody gave an answer to
    is one that application doesn't have.
    """

    def __init__(self) -> None:
        self.answers: dict[str, dict] = {}
        self.asked: list[str] = []

    def __call__(self, request) -> tuple[int, bytes]:
        address = urllib.parse.urlsplit(request.full_url)
        path = f"{address.hostname.split('.')[0]}/{address.path.removeprefix('/api/v1/')}"
        self.asked.append(path + ("?" + address.query if address.query else ""))
        if path not in self.answers:
            return 404, b'{"detail": "Not Found"}'
        return 200, json.dumps(self.answers[path], default=str).encode()

    def install(self, monkeypatch) -> Self:
        """Answer every `sibling.Client` in this process instead of the network."""
        from . import sibling

        monkeypatch.setattr(sibling, "_send", self)
        return self


def as_browser_sends(credential: dict) -> str:
    """A WebAuthn-style credential encoded the way a browser posts it.

    Buffers base64url'd, `id` left alone — it is ALREADY the base64url text of
    `rawId`, and encoding it again produces "id and raw_id were not
    equivalent". Here because more than one application will need it.
    """
    def encode(value):
        if isinstance(value, bytes):
            return _b64(value)
        if isinstance(value, dict):
            return {k: (v.decode().rstrip("=") if k == "id" and isinstance(v, bytes)
                        else encode(v))
                    for k, v in value.items()}
        return value

    return json.dumps(encode(credential))


# What "Download XLSX" gives for an invented $110,000, $10,000 of it sacrificed into
# super. Every word and figure is the site's own, as it made them in December 2026.
PAY_CALCULATOR: tuple[tuple, ...] = (
    ("PayCalculator Summary",),
    ("Tax year", "2026 to 2027"),
    ("Tax category", "Resident"),
    ("Salary includes super", "No (Super Guarantee of $13,200 is paid on top of your "
                              "$110,000 annual salary)"),
    ("Calculation date", "26th Dec 2026"),
    ("Options", "Salary Sacrifice Super"),
    ("Settings", "Salary Sacrifice Super $10,000 per Annually"),
    ("SALARY", 110000, "per year", ""),
    (),
    ("", "Weekly", "Fortnightly", "Monthly", "Annually"),
    ("Pay", 1489.0723076923077, 2978.1546153846157, 6452.336666666667, 77800),
    ("  ·  Gross salary", 2115.38, 4230.77, 9166.67, 110000),
    ("  ·  Income tax", -434, -868, -1881, -22200),
    ("  ·  Salary sacrifice (Super)", -192.30769230769232, -384.61538461538464,
     -833.3333333333334, -10000),
    ("Taxable Income", 1923.0723076923077, 3846.1546153846157, 8333.336666666666, 99000),
    ("  ·  Base salary", 2115.38, 4230.77, 9166.67, 110000),
    ("  ·  Deductions (Standard deductions)", "", "", "", -1000),
    ("  ·  Salary sacrifice super", -192.30769230769232, -384.61538461538464,
     -833.3333333333334, -10000),
    ("Superannuation", 446.15326923076924, 892.3076923076924, 1933.3333333333335, 23200),
    ("  ·  Super Guarantee", 253.84557692307692, 507.6923076923077, 1100, 13200),
    ("  ·  Salary Sacrifice Super (Reportable contributions)", 192.30769230769232,
     384.61538461538464, 833.3333333333334, 10000),
    ("  ·  Tax (Tax taken from your super fund)", "[$66.92]", "[$133.85]", "[$290.00]",
     "[$3,480.00]"),
    ("  ·  Concessional", 0, 0, 0, 23200),
    ("  ·  Non-concessional", 0, 0, 0, 0),
    ("Tax", 434, 868, 1881, 22200),
    ("  ·  Income tax", 395.53846153846155, 791.0769230769231, 1714.3333333333333, 20220),
    ("  ·  Medicare (Single, no dependants. )", 38.46153846153846, 76.92307692307692,
     166.66666666666666, 1980),
    ("Estimated Tax Return", 0, 0, 0, 372),
    ("  ·  Tax withheld credits (Excess income tax withheld)", "", "", "", 52),
    ("  ·  Taxable deductions benefit", "", "", "", 320),
    (),
    ("NOTES",),
    ("Superannuation is paid by your employer into your fund in addition to your wage.",),
    ("Adjusted Taxable Income is $109,000",),
    ("Figures in [square brackets] are not included in totals.",),
    ("The estimated tax return is based on the information provided.",),
    ("This calculator is an estimate.",),
)


def pay_calculator(rows: Iterable[Sequence] = PAY_CALCULATOR) -> bytes:
    """A pay calculator's spreadsheet with those rows in it, laid out as the library the
    site writes its own with lays one out: words in a list of their own, by number."""
    words: dict[str, int] = {}
    sheet = []
    for at, row in enumerate(rows, start=1):
        cells = []
        for column, value in zip("ABCDEFG", row):
            if isinstance(value, str):
                inside, kind = words.setdefault(value, len(words)), ' t="s"'
            else:
                inside, kind = value, ""
            cells.append(f'<c r="{column}{at}" s="1"{kind}><v>{inside}</v></c>')
        sheet.append(f'<row r="{at}">{"".join(cells)}</row>')
    listed = "".join(f'<si><t xml:space="preserve">{escape(word)}</t></si>' for word in words)
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    names = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    parts = {
        "xl/worksheets/sheet1.xml": f"<worksheet {names}><sheetData>{''.join(sheet)}"
                                    "</sheetData></worksheet>",
        "xl/sharedStrings.xml": f"<sst {names}>{listed}</sst>"}
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w") as book:
        for name, inside in parts.items():
            # Dated by itself, it would be a different file every other second.
            book.writestr(zipfile.ZipInfo(name), head + inside, zipfile.ZIP_DEFLATED)
    return file.getvalue()


# --------------------------------------------------------------------------- #
# A database to start again with
# --------------------------------------------------------------------------- #

def empty(engine: Engine) -> None:
    """Every row out of a Postgres database, and its ids back to the first. What a
    migration has run stays written down.

    Not TRUNCATE, which starts a new file for each table and each index of it. That was
    a third of a second before every test, where this is a few thousandths. Keep the
    engine for the whole run: a new connection has to look every table up again."""
    with engine.begin() as conn:
        tables = conn.execute(text(
            "SELECT relname, reloptions IS NULL FROM pg_class WHERE relkind = 'r' "
            "AND relnamespace = 'public'::regnamespace AND relname <> 'alembic_version'")).all()
        for name, new in tables:
            if new:
                # A vacuum lets later rows have the room of earlier ones, and what is
                # read in no order then comes back in another on some days.
                conn.execute(text(f'ALTER TABLE "{name}" SET (autovacuum_enabled = false)'))
        # Whatever the last test left running finishes first, as it did for TRUNCATE.
        conn.execute(text("LOCK TABLE " + ", ".join(f'"{name}"' for name, _ in tables)
                          + " IN ACCESS EXCLUSIVE MODE"))
        # In one statement, because they point at each other.
        conn.execute(text("WITH " + ", ".join(
            f'gone_{at} AS (DELETE FROM "{name}")' for at, (name, _) in enumerate(tables))
            + " SELECT setval(quote_ident(sequencename)::regclass, start_value, false) "
              "FROM pg_sequences WHERE schemaname = 'public' AND last_value IS NOT NULL"))


def keeps_rows(engine: Engine, migrations: str) -> list[str]:
    """Each migration after the first, over the rows that are there: the way down, then
    the way up again, which has to keep them all. Every other test starts with an empty
    database at the latest version, and no install does.

    What it tried comes back, latest first, so that a test can say what it expects. The
    database is left at the latest version."""
    config = Config()
    config.set_main_option("script_location", migrations)
    config.set_main_option("sqlalchemy.url", engine.url.render_as_string(
        hide_password=False).replace("%", "%%"))
    later = [one for one in ScriptDirectory.from_config(config).walk_revisions()
             if one.down_revision]
    latest = _rows(engine)
    try:
        for one in later:
            command.downgrade(config, one.down_revision)
            before = _rows(engine)
            emptied = [name for name, rows in before.items() if latest.get(name) and not rows]
            assert not emptied, (f"the way down from {one.revision} empties {', '.join(emptied)}, "
                                 "so nothing says the way up keeps them")
            command.upgrade(config, one.revision)
            after = _rows(engine)
            lost = [name for name, rows in before.items()
                    if name in after and _lost(rows, after[name])]
            assert not lost, f"{one.revision} loses or changes rows of {', '.join(lost)}"
            latest = before
    finally:
        command.upgrade(config, "head")
    return [one.revision for one in later]


def _rows(engine: Engine) -> dict[str, list[dict]]:
    """Every table there is, at whatever version the database is."""
    engine.dispose()      # Postgres keeps a query's columns with the connection it was made on
    with engine.connect() as conn:
        return {name: [dict(row) for row in conn.execute(text(f'SELECT * FROM "{name}"')).mappings()]
                for name in inspect(conn).get_table_names() if name != "alembic_version"}


def _lost(before: list[dict], after: list[dict]) -> Counter:
    """The rows that went or changed, by the columns that are in both."""
    both = sorted(set(before[0]) & set(after[0])) if before and after else []
    was, now = (Counter(repr([row[one] for one in both]) for row in rows)
                for rows in (before, after))
    return was - now
