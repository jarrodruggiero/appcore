"""The checks that visit every route an app has.

An app says what makes one of each thing it keeps, and which of its routes a
viewer may use; the routes and their fields are read from the app.

    WALK = Walk(shell, furnish=furnish, values={"amount": "100.00"},
                viewer_may={"/what-if": "computes, and saves nothing"})
    test_every_page_opens = WALK.pages()
    test_a_viewer_changes_nothing = WALK.viewers()
    test_a_viewer_is_offered_nothing_they_would_be_refused = WALK.offers()
    test_nothing_is_written_without_the_token = WALK.tokens()
    test_each_right_is_refused_to_the_role_just_below_it = WALK.rights()
    test_what_is_kept_is_published_or_says_why_not = WALK.published(
        {"bed.name": "beds[].name"}, {"plant": "The catalogue, which is everybody's."})
    test_a_migration_keeps_what_is_there = WALK.migrations()
    test_hostile_input_breaks_nothing = WALK.hostile()      # -m hostile
    test_no_page_has_a_layout_fault = WALK.layout()         # -m visual

The last two are slow and left out unless asked for. `SHOTS=folder` with the last
keeps a picture of every page, at both widths and in both modes.

The shell's own routes are left out: they are the same in every app, and
appcore's tests walk them.
"""

from __future__ import annotations

import datetime as dt
import inspect
import json
import os
import re
from dataclasses import dataclass, field
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import (
    JSON,
    BigInteger,
    Integer,
    Numeric,
    String,
    TypeDecorator,
    delete,
    select,
    text,
)

from appcore import Base
from appcore.testing import keeps_rows

from .. import money, tenancy
from ..tables import t
from . import HTML, all_routes, as_it_was, browser, make_key
from .guards import calls

# What a browser's form cannot send, or a server should not believe if one did.
# Every field gets every one: a date in a note is harmless, and deciding in
# advance which fields "are numbers" is the assumption that lets one through.
HOSTILE: dict[str, Any] = {
    # A number box cannot produce these, and Decimal() accepts all of them.
    "NaN": "NaN", "Infinity": "Infinity", "-Infinity": "-Infinity", "1E+999999": "1E+999999",
    # Past what a BIGINT holds, and past Python's own limit on digits in an int.
    "2**63": str(2**63), "5000 digits": "9" * 5000,
    # A digit to `isdigit()` and not to `int()`.
    "superscript two": "²",
    # A maxlength holds back a browser, not a POST.
    "5000 characters": "x" * 5000,
    # One character as typed, two once lowercased.
    "İ×300": "İ" * 300 + "@example.test",
    "blank": " ",
    # Postgres text cannot hold a NUL at all; SQLite stores it.
    "NUL": "a\x00b",
    "markup": '<img src=x onerror="alert(1)">',
    "far future date": "9999-12-31", "impossible date": "2026-02-30",
}
# What a file input takes without asking, made from the careful one.
HOSTILE_FILES: dict[str, Callable[[bytes], bytes]] = {
    "nothing at all": lambda careful: b"",
    "a field of 200,000 characters": lambda careful: b"a" * 200_000,
    "not text": lambda careful: bytes(range(256)) * 8,
    "a NUL in it": lambda careful: careful[:9] + b"\x00" + careful[9:],
    "half a character": lambda careful: careful + b"\xe2\x82",
}
# A JSON body can also send the wrong type, which a form cannot.
HOSTILE_JSON: dict[str, Any] = {
    **HOSTILE, "number": 12345, "huge number": 1e308, "bare NaN": float("nan"),
    "true": True, "null": None, "list": [], "object": {},
}


# The shell's routes that an app's own settings on a tenant are saved by.
TENANT_FORMS = ("/setup/first", "/admin")


@dataclass(frozen=True)
class Field:
    name: str
    where: str            # path, query, form, json, file
    kind: Any = str


@dataclass
class Walk:
    shell: Any
    # (session bound to the tenant, tenant id) -> {path or field name: value}, and
    # for each of its lists (rows.py) {that list's path: a row's id}. Called again
    # for every request, with the app's own rows from the last one gone: a route that
    # deletes one always has one, and the hundredth request finds what the first did.
    furnish: Callable[..., dict] = lambda db, tenant_id: {}
    # A careful value for a field: by name, or by "/path name" for one route's. A
    # function is given a number that is new each time; None leaves the field out.
    values: dict[str, Any] = field(default_factory=dict)
    # Fields nothing here can find: a handler reads its form itself, or a template
    # makes up their names. A route like that with none listed is an error.
    by_hand: dict[str, list[Field]] = field(default_factory=dict)
    files: dict[str, tuple] = field(default_factory=dict)
    # Routes that write and that a viewer may use, and why.
    viewer_may: dict[str, str] = field(default_factory=dict)
    # Routes with no token to leave out: they check something else.
    tokenless: dict[str, str] = field(default_factory=dict)
    # Routes whose careful request is refused, and why that is right.
    refuses: dict[str, str] = field(default_factory=dict)
    # Where a write that worked leaves you, when that looks like a refusal.
    lands: dict[str, str] = field(default_factory=dict)
    # Routes that shut the door behind them: each request gets a world of its own.
    renew: frozenset[str] = frozenset()
    skip: tuple[str, ...] = ()
    shells_own: bool = False

    # --- what there is to visit ------------------------------------------- #

    def routes(self) -> list:
        return [route for route in all_routes(self.shell.app)
                if route.path not in self.skip
                and not route.path.startswith(("/openapi", "/docs", "/redoc"))
                and (self.shells_own or hasattr(route.endpoint, "rows")
                     or not route.endpoint.__module__.startswith("appcore."))]

    def writes(self) -> list:
        return [route for route in self.routes() if method(route) != "GET"]

    def refused_to_a_viewer(self) -> list:
        return [route for route in self.writes() if route.path not in self.viewer_may]

    def fields(self, route) -> list[Field]:
        out = [Field(p.name, "path", p.field_info.annotation)
               for p in route.dependant.path_params]
        out += [Field(p.name, "query", p.field_info.annotation)
                for p in route.dependant.query_params]
        for p in route.dependant.body_params:
            kind, annotation = type(p.field_info).__name__, p.field_info.annotation
            if kind == "File":
                out.append(Field(p.name, "file"))
            elif kind == "Form":
                out.append(Field(p.name, "form", annotation))
            elif hasattr(annotation, "model_fields"):            # a pydantic body
                out += [Field(name, "json", info.annotation)
                        for name, info in annotation.model_fields.items()]
            else:
                out.append(Field(p.name, "json", annotation))
        known = {one.name for one in out}
        out += [Field(name, "query") for name in re.findall(
            r'request\.query_params\.get\("(\w+)"', inspect.getsource(route.endpoint))
            if name not in known]
        if route.path.startswith("/api/"):
            # Which tenant: read by `auth.api_session`, for every one of them.
            out.append(Field(self.shell.words.param, "query"))
        # Some forms are one template, so their fields are what is in it. Other
        # handlers read a form themselves, and what they read is not to be seen.
        rows, form, unread = getattr(route.endpoint, "rows", None), "", ""
        if method(route) != "GET":
            if rows:
                form = "" if route.path.endswith("/remove") else rows.form
            elif route.path in TENANT_FORMS:
                form = "_tenant_fields.html" if self.shell.tenant_form else ""
            elif "request.form()" in inspect.getsource(route.endpoint):
                unread = "it reads its form itself"
        if form:
            env = self.shell.templates.env
            source = env.loader.get_source(env, form)[0]
            out += [Field(name, "form")
                    for name in dict.fromkeys(re.findall(r'\bname="(\w+)"', source))]
            if re.search(r'\bname="[^"]*\{\{', source):
                unread = f"{form} makes up the names of some of its fields"
        by_hand = self.by_hand.get(route.path, [])
        # Said here, because a field nobody listed is one nobody abuses, and the walk
        # would pass all the same.
        assert by_hand or not unread, f"{route.path}: {unread}. List them in `by_hand`."
        return out + by_hand

    # --- one careful request ---------------------------------------------- #

    def careful(self, route, made: dict, n: int = 0) -> dict[str, Any]:
        """What a careful person would send: every field, with something in it
        that belongs there. `n` keeps two of them apart."""
        out = {}
        rows = getattr(route.endpoint, "rows", None)
        for one in self.fields(route):
            if one.name in ("submission", "_csrf") or one.where == "file":
                continue
            if rows and one.name == "row_id":
                out[one.name] = made[rows.path]
                continue
            for name in (f"{route.path} {one.name}", one.name):
                if name in self.values:
                    given = self.values[name]
                    given = given(n) if callable(given) else given
                    if given is not None:
                        out[one.name] = given
                    break
            else:
                out[one.name] = made.get(one.name, _ordinary(one, n))
        return out

    def changed(self, one: Field, value) -> dict[str, Any]:
        """What a hostile value replaces: the field, and any that must agree."""
        return {one.name: value}

    def send(self, world, route, values: dict, *, token: bool = True, upload: bytes | None = None):
        path, fields = route.path, self.fields(route)
        for one in fields:
            if one.where == "path":
                path = re.sub(r"\{" + one.name + r"(:\w+)?\}",
                              quote(str(values[one.name]), safe=""), path)
        there = {where: {one.name: values[one.name] for one in fields
                         if one.where == where and one.name in values}
                 for where in ("query", "form", "json")}
        if path.startswith("/api/"):
            headers = {"authorization": f"Bearer {world.key}"}
        else:
            headers = {**HTML, **({"x-csrf-token": world.browser.csrf} if token else {})}
        sent: dict[str, Any] = {"params": there["query"], "headers": headers,
                                "follow_redirects": False}
        if method(route) != "GET":
            if there["json"] or any(one.where == "json" for one in fields):
                # Encoded here: httpx refuses a bare NaN, and other clients do not.
                sent["content"] = json.dumps(there["json"])
                headers["content-type"] = "application/json"
            else:
                typed = {**there["form"], **({"_csrf": world.browser.csrf} if token else {})}
                if route.path in self.files:
                    name, careful, *rest = self.files[route.path]
                    sent["data"] = typed
                    sent["files"] = {"file": (name, careful if upload is None else upload, *rest)}
                elif hasattr(route.endpoint, "rows") and not path.endswith("/remove"):
                    # As a browser sends every list's form (`_row_form.html`). Sent the other
                    # way it is held to rules at the edge that this one never meets.
                    sent["files"] = [(name, (None, str(text))) for name, text in typed.items()]
                else:
                    sent["data"] = typed
        client = world.program if path.startswith("/api/") else world.browser
        return client.request(method(route), path, **sent)

    def furnished(self, session_factory, tenant_id: int) -> dict:
        own = {model.__table__: model for model in t.scoped_models
               if not model.__module__.startswith("appcore.")}
        with session_factory() as db:
            tenancy.bind_unchecked(db, tenant_id)
            for table in reversed(Base.metadata.sorted_tables):
                if table in own:
                    db.execute(delete(own[table]))
            made = self.furnish(db, tenant_id)
            db.commit()
        return {self.shell.words.param: tenant_id, **made}

    def world(self, route, shell, people, session_factory, sign_in, role: str = "owner"):
        """Somebody with that role signed in, and a key of theirs. The stranger is
        in a tenant of their own, which they own."""
        user_id = getattr(people, role)
        tenant = people.elsewhere if role == "stranger" else people.tenant
        with session_factory() as db:
            key = make_key(db, db.get(t.User, user_id), db.get(t.Tenant, tenant),
                           prefix=shell.key_prefix)
            db.commit()
        return SimpleNamespace(browser=sign_in(user_id), key=key,
                               program=TestClient(shell.app), tenant=tenant)

    def _refused(self, route, role, shell, people, session_factory, sign_in, **how) -> None:
        """The careful request, as that role: a 403, and every table as it was."""
        world = self.world(route, shell, people, session_factory, sign_in, role)
        values = self.careful(route, self.furnished(session_factory, world.tenant))
        before = everything(session_factory)
        answer = self.send(world, route, values, **how)
        assert answer.status_code == 403, (answer.status_code, answer.text[:300])
        assert everything(session_factory) == before

    # --- the tests --------------------------------------------------------- #

    def pages(self):
        """Every page, opened by everybody who might open it."""
        found = [route for route in self.routes() if method(route) == "GET"]
        assert found, "there is no page to open"

        @_each(found)
        def test(route, shell, people, session_factory, sign_in, visitor):
            values = self.careful(route, self.furnished(session_factory, people.tenant))
            for role in ("owner", "member", "viewer"):
                world = self.world(route, shell, people, session_factory, sign_in, role)
                answer = self.send(world, route, values)
                _printed_well(answer, route.path)
                drawn = max(map(int, re.findall(r'"colour": (\d)', answer.text)), default=0)
                assert drawn <= shell.chart_colours, (
                    f"{route.path}: a chart in colour {drawn}, and {shell.chart_colours} "
                    "offered under Theme colours: `Shell(chart_colours=…)`")
                if role == "owner" and route.path not in self.refuses:
                    assert answer.status_code < 400, answer.text[:400]
            path = re.sub(r"\{(\w+)(:\w+)?\}", lambda m: str(values[m[1]]), route.path)
            _printed_well(visitor.get(path), route.path)

        return test

    def viewers(self):
        """A viewer reads everything and changes nothing, on every route. A role
        check left out of one handler is otherwise found by a viewer."""
        found = self.refused_to_a_viewer()
        assert found, "there is no write to refuse"
        stale = set(self.viewer_may) - {route.path for route in self.writes()}
        assert not stale, f"viewer_may names routes that do not write: {sorted(stale)}"

        @_each(found)
        def test(route, shell, people, session_factory, sign_in):
            self._refused(route, "viewer", shell, people, session_factory, sign_in)

        return test

    def rights(self, owner: frozenset[str] | set[str] = frozenset(),
               admin: frozenset[str] | set[str] = frozenset()):
        """A viewer has no right at all, so `viewers` cannot tell an admin check
        from a write check. Here each owner's route is sent by a member who can
        write, and each site admin's by an owner who is not one.

        `owner` and `admin` are written out by the app ("POST /admin/invite"),
        not read off the handlers: a check swapped for a weaker one would take its
        route off a list that was."""
        just_below = {"require_owner": "member", "require_admin": "stranger"}
        found = {f"{method(route)} {route.path}": (route, just_below[gate])
                 for route in self.routes() for gate in just_below
                 if gate in calls(route.endpoint)}

        @pytest.mark.parametrize("key", sorted(owner | admin))
        def test(key, shell, people, session_factory, sign_in):
            gated = {name: role for name, (_, role) in found.items()}
            assert gated == {**dict.fromkeys(owner, "member"), **dict.fromkeys(admin, "stranger")}
            route, role = found[key]
            self._refused(route, role, shell, people, session_factory, sign_in)

        return test

    def offers(self):
        """The other half: no page shows a viewer a form they would be refused,
        or a link to a page that refuses them. The owner sees some of each, or
        the scan is looking in the wrong place."""
        pages = [route for route in self.routes()
                 if method(route) == "GET" and not route.path.startswith("/api/")
                 and not calls(route.endpoint) & RIGHTS]
        refused = [_address(route.path) for route in self.refused_to_a_viewer()]
        closed = [_address(route.path) for route in self.routes()
                  if method(route) == "GET" and calls(route.endpoint) & RIGHTS]

        def test(shell, people, session_factory, sign_in):
            seen = {}
            for role in ("viewer", "owner"):
                world = self.world(None, shell, people, session_factory, sign_in, role)
                seen[role] = [
                    f"{route.path}: {offer}" for route in pages
                    for offer in _offers(self.send(world, route, self.careful(
                        route, self.furnished(session_factory, world.tenant))).text,
                        refused, closed)]
            assert seen["viewer"] == []
            assert seen["owner"], "the owner is offered nothing either, so this proves nothing"

        return test

    def tokens(self):
        """Signed in with every right, and no token: refused, and nothing moved."""
        found = [route for route in self.writes()
                 if route.path not in self.tokenless and not route.path.startswith("/api/")]
        assert found, "there is no form to check"

        @_each(found)
        def test(route, shell, people, session_factory, sign_in):
            self._refused(route, "owner", shell, people, session_factory, sign_in, token=False)

        return test

    def published(self, where: dict[str, str], withheld: dict[str, str]):
        """Everything the app keeps is on its API, or says why not.

        `where` is the field that carries a column ("bed.name": "beds[].name"),
        checked against what the API answers: a rename on one side then fails here,
        and not in somebody's script. `withheld` is a column or a whole table, and
        the reason. A new column fails until somebody decides."""
        found = [route for route in self.routes()
                 if method(route) == "GET" and route.path.startswith("/api/")]
        assert found, "the app has no API to publish on"

        def test(shell, people, session_factory, sign_in):
            world, seen = self.world(None, shell, people, session_factory, sign_in), set()
            for route in found:
                values = self.careful(route, self.furnished(session_factory, world.tenant))
                seen |= fields_in(self.send(world, route, values).json())
            assert unpublished(kept_columns(), seen, where, withheld) == []

        return test

    def migrations(self):
        """Each migration after the first keeps the rows that are there already."""

        def test(shell, people, session_factory):
            self.furnished(session_factory, people.tenant)
            if not keeps_rows(session_factory.kw["bind"], shell.db.migrations):
                pytest.skip("there is only the first migration")

        return test

    def hostile(self):
        """Nothing a form cannot send breaks the app, or is stored where the
        other database would refuse it."""
        found = [route for route in self.routes()
                 if self.fields(route) or method(route) != "GET"]
        if self.shell.tenant_form and not self.shells_own:
            # The shell's route, and it hands the app its own fields to read.
            found += [route for route in all_routes(self.shell.app)
                      if route.path == "/admin" and method(route) == "POST"]
        assert found, "there is no field to abuse"

        @pytest.mark.hostile
        @_each(found)
        def test(route, shell, people, session_factory, sign_in):
            world, problems, count = None, [], 0
            seen: set[str] = set()

            def attempt(label: str, change: dict, upload: bytes | None = None):
                nonlocal world, seen, count
                count += 1
                if world is None or route.path in self.renew:
                    world = self.world(route, shell, people, session_factory, sign_in)
                    seen = misfits(session_factory)
                values = {**self.careful(route, self.furnished(session_factory, world.tenant),
                                         count), **change}
                answers: dict[str, Any] = {}
                # What a request saved would otherwise be blamed on the next one.
                with as_it_was(shell):
                    at = label
                    try:
                        answers[at] = self.send(world, route, values, upload=upload)
                        where = answers[at].headers.get("location", "")
                        if where.startswith("/"):
                            # What was saved has to show, on the page that comes next.
                            at = f"{label}: then {where}"
                            answers[at] = world.browser.get(where, headers=HTML)
                    except Exception as exc:       # noqa: BLE001 - whatever the app let out
                        problems.append(f"{at}: {type(exc).__name__}: {str(exc)[:160]}")
                for at, answer in answers.items():
                    if answer.status_code >= 500:
                        problems.append(f"{at}: {answer.status_code}")
                    if "text/html" in answer.headers.get("content-type", "") \
                            and HOSTILE["markup"] in answer.text:
                        problems.append(f"{at}: the markup came back unescaped")
                kept = misfits(session_factory)
                problems.extend(f"{label}: {new}" for new in kept - seen)
                seen |= kept
                return answers.get(label)

            def control(label: str) -> str | None:
                """A careful request has to get through, or the hostile ones only
                ever met the first check."""
                answer = attempt(label, {})
                if route.path in self.refuses or answer is None:
                    return None
                where = answer.headers.get("location", "")
                if accepted(answer) or where == self.lands.get(route.path, "no"):
                    return None
                return f"{label}: {answer.status_code} {where} {_said(answer.text)}"

            refused = [control("the careful request")]
            for one in self.fields(route):
                if one.where == "file" or one.name in ("_csrf", "submission"):
                    continue
                for label, value in (HOSTILE_JSON if one.where == "json" else HOSTILE).items():
                    attempt(f"{one.name}={label}", self.changed(one, value))
            if route.path in self.files:
                careful = self.files[route.path][1]
                for label, made_of in HOSTILE_FILES.items():
                    attempt(f"file={label}", {}, made_of(careful))
            # And again at the end: accepted first and refused now means the route
            # shut its own door, and most of the above met that. See `renew`.
            refused.append(control("the careful request, sent again"))
            assert problems == []
            assert [one for one in refused if one] == []

        return test

    def layout(self):
        """Nothing past the edge of the screen, on a desk or on a phone."""
        found = [route for route in self.routes()
                 if method(route) == "GET" and not route.path.startswith("/api/")]
        assert found, "there is no page to measure"

        @pytest.mark.visual
        @_each(found)
        def test(route, shell, people, session_factory, sign_in):
            # On another device as well, so that there is one to sign out.
            sign_in(people.owner)
            world = self.world(route, shell, people, session_factory, sign_in)
            answer = self.send(world, route,
                               self.careful(route, self.furnished(session_factory, world.tenant)))
            if "text/html" not in answer.headers.get("content-type", ""):
                pytest.skip("not a page")
            static = shell.app_dir / "static"
            if kept := os.environ.get("SHOTS"):
                name = re.sub(r"\W+", "-", route.path).strip("-") or "home"
                for size, width in browser.WIDTHS.items():
                    for theme in ("light", "dark"):
                        browser.picture(answer.text, Path(kept) / f"{name}-{size}-{theme}.png",
                                        static, width=width, theme=theme)
            wrong = {size: faults for size, report in browser.measured(answer.text, static).items()
                     if (faults := browser.faults(report))}
            assert wrong == {}

        return test


# Role checks, by the name a handler calls them.
RIGHTS = {"allow_write", "require_write", "require_owner", "require_admin"}


def method(route) -> str:
    return sorted(route.methods - {"HEAD"})[0]


def _each(routes):
    return pytest.mark.parametrize(
        "route", [pytest.param(one, id=f"{method(one)} {one.path}") for one in routes])


def _ordinary(one: Field, n: int):
    """Something that belongs in a field of that type."""
    kinds = {one.kind, *getattr(one.kind, "__args__", ())}
    if bool in kinds:
        return True if one.where == "json" else "1"
    if kinds & {int, Decimal, float}:
        return 1 if one.where == "json" else "1"
    if dt.date in kinds:
        return dt.date.today().isoformat()
    return f"Something {n}"


def _printed_well(answer, path: str) -> None:
    assert answer.status_code < 500, f"{path}: {answer.text[:400]}"
    if "text/html" in answer.headers.get("content-type", ""):
        assert "{{" not in answer.text and "{%" not in answer.text, path
        # A value nobody had, printed. "None yet" is words; this is not.
        assert not re.search(r">\s*None\s*<|=\"None\"", answer.text), path
        assert misprinted(answer.text) == [], path


class _Figures(HTMLParser):
    # `m` and `notecell` are what style.css blurs. The figures in a tip are
    # everybody's: a threshold, or what something usually costs.
    COVERS = {"m", "notecell", "tip"}

    def __init__(self) -> None:
        super().__init__()
        self.inside: list[tuple[str, bool]] = []
        self.wrong: list[str] = []
        self.in_money: set[int] = set()        # this table's columns
        self.column = self.next = 0
        self.cell = ""

    def handle_starttag(self, tag, attrs):
        given = dict(attrs)
        self.inside.append((tag, tag in ("script", "style") or bool(
            self.COVERS & set((given.get("class") or "").split()))))
        if tag == "table":
            self.in_money = set()
        elif tag == "tr":
            self.next = 0
        elif tag in ("th", "td"):
            self.column, self.next = self.next, self.next + int(given.get("colspan") or 1)
            self.cell = ""

    def handle_endtag(self, tag):
        # And whatever was never closed inside it: an <input>, a <br>.
        while any(tag == one for one, _ in self.inside) and self.inside.pop()[0] != tag:
            pass
        if tag == "td" and self.column in self.in_money \
                and re.fullmatch(r"\W*[$€£¥₹]\d[\d,.]*\s*", self.cell):
            self.wrong.append(f"{self.cell.strip()}: its heading says which money it is")

    def handle_data(self, text):
        tags = {tag for tag, _ in self.inside}
        self.cell += text
        if any(covers for _, covers in self.inside):
            return
        if "th" in tags and f"({money.REPORTING})" in text:
            self.in_money.add(self.column)
        elif re.search(r"[$€£¥₹]\s?\d", text) or (
                "td" in tags and self.column in self.in_money
                and re.fullmatch(r"\W*\d[\d,.]*\s*", text)):
            self.wrong.append(f"{' '.join(text.split())}: it would show on a page left idle")


def misprinted(page: str) -> list[str]:
    """What is wrong with how a page prints somebody's money: a figure in nothing that
    blurs, or a symbol that its column's heading has already."""
    figures = _Figures()
    figures.feed(page)
    return figures.wrong


def accepted(answer) -> bool:
    where = answer.headers.get("location", "")
    if answer.status_code >= 400 or "error=" in where or where.startswith("/login"):
        return False
    return not re.search(r'class="(?:panel )?error', answer.text)


def _said(page: str) -> str:
    found = re.search(r'class="(?:panel )?error[^"]*"[^>]*>(.*?)</', page, re.S)
    return re.sub(r"\s+", " ", found.group(1)).strip()[:200] if found else ""


def everything(session_factory) -> dict:
    """Every table's rows, but for the session's own activity, which any request
    moves."""
    out = {}
    with session_factory() as db:
        for table in Base.metadata.sorted_tables:
            if table.name not in ("user_session", "login_attempt", "api_key"):
                out[table.name] = sorted(map(repr, db.connection().execute(
                    text(f'SELECT * FROM "{table.name}"')).all()))
    return out


def _address(path: str) -> re.Pattern:
    """A route's path, as the addresses a page can write for it."""
    return re.compile("^" + re.sub(r"\\\{[^}]+\\\}", "[^/?#]+", re.escape(path)) + "(?:[?#].*)?$")


# --------------------------------------------------------------------------- #
# What is kept, and what the API says of it
# --------------------------------------------------------------------------- #

def kept_columns() -> set[str]:
    """Every column the app itself declared: its own tables', and what it added to
    the tenant and to the person. The shell's are the same in every app, and an
    owner's id on a row is whoever the key belongs to."""
    def ours(kind: type) -> bool:
        return not kind.__module__.startswith(("appcore.", "sqlalchemy.", "builtins"))

    found = {f"{mapper.local_table.name}.{column.name}"
             for mapper in Base.registry.mappers if ours(mapper.class_)
             for column in mapper.local_table.columns if column.name != f"{t.name}_id"}
    for model in (t.Tenant, t.User):
        found |= {f"{model.__tablename__}.{name}" for base in model.__mro__ if ours(base)
                  for name in getattr(base, "__annotations__", {})}
    return found


def fields_in(answer, at: str = "") -> set[str]:
    """The path of every field in a JSON answer, with a list's items as `[]`."""
    found: set[str] = set()
    if isinstance(answer, dict):
        for name, value in answer.items():
            path = f"{at}.{name}" if at else name
            found |= {path} | fields_in(value, path)
    elif isinstance(answer, list):
        for one in answer:
            found |= fields_in(one, f"{at}[]")
    return found


def unpublished(kept: set[str], seen: set[str], where: dict[str, str],
                withheld: dict[str, str]) -> list[str]:
    """What is wrong between a list of columns and what the API said."""
    tables = {one.split(".")[0] for one in kept}
    said = {one for one in kept if one in where or one in withheld
            or one.split(".")[0] in withheld}
    return [
        *(f"{one}: say where it is published, or why it is withheld"
          for one in sorted(kept - said)),
        *(f"{one}: published and withheld" for one in sorted(set(where) & set(withheld))),
        *(f"{one}: no such column any more"
          for one in sorted((set(where) | set(withheld)) - kept - tables)),
        *(f"{column}: the API has no {field}"
          for column, field in sorted(where.items()) if field not in seen),
        # "Internal" is how a list like this becomes a place to silence a test.
        *(f"{one}: say why, and not what" for one, why in sorted(withheld.items())
          if len(why) < 25)]


class _Offers(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.posts: list[str] = []
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        given = dict(attrs)
        if tag == "form" and (given.get("method") or "").lower() == "post":
            self.posts.append(given.get("action") or "")
        elif tag == "a" and given.get("href"):
            self.links.append(given["href"])


def _offers(page: str, refused, closed) -> list[str]:
    found = _Offers()
    found.feed(page)
    return ([f"a form posting to {one}" for one in found.posts
             if any(address.match(one) for address in refused)]
            + [f"a link to {one}" for one in found.links
               if any(address.match(one) for address in closed)])


# --------------------------------------------------------------------------- #
# What the stricter of the two databases would refuse
# --------------------------------------------------------------------------- #

def _misfit(kind, value) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        length = getattr(kind, "length", None)
        if "\x00" in value:
            return "a NUL character"
        if isinstance(kind, String) and length and len(value) > length:
            return f"{len(value)} characters in a column of {length}"
    elif isinstance(kind, Numeric) and isinstance(value, (Decimal, float)):
        figure = Decimal(str(value))
        if not figure.is_finite():
            return f"{figure} in a NUMERIC"
        if kind.precision is not None and kind.scale is not None \
                and abs(figure) >= Decimal(10) ** (kind.precision - kind.scale):
            return f"{figure} past Numeric({kind.precision}, {kind.scale})"
    elif isinstance(kind, Integer) and isinstance(value, int) and not isinstance(value, bool):
        top = 2**63 - 1 if isinstance(kind, BigInteger) else 2**31 - 1
        if abs(value) > top:
            return f"{value} past {top}"
    elif isinstance(kind, JSON):
        try:
            json.dumps(value, allow_nan=False)
        except ValueError:
            return "NaN or infinity in JSON"
    return None


def misfits(session_factory) -> set[str]:
    """Every stored value that does not fit its column. SQLite keeps anything, so
    this is how a test run on it sees what Postgres would have refused."""
    out: set[str] = set()
    with session_factory() as db:
        conn = db.connection()            # Core, under the tenancy filter: every row
        for table in Base.metadata.sorted_tables:
            try:
                rows = conn.execute(select(*table.columns)).all()
            except Exception as exc:      # noqa: BLE001 - it cannot even be read back
                out.add(f"{table.name}: unreadable ({type(exc).__name__}: {exc})")
                continue
            for row in rows:
                for column, value in zip(table.columns, row, strict=True):
                    kind = column.type
                    kind = kind.impl_instance if isinstance(kind, TypeDecorator) else kind
                    if why := _misfit(kind, value):
                        out.add(f"{table.name}.{column.name}: {why}")
    return out
