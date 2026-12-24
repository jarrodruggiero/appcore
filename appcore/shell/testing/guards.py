"""The checks every app in the suite runs on itself.

They read the repository and the running app and assert something about both. A
hand-written list cannot lose an entry; never gaining one is how it fails, and
nothing notices. So each of these derives its list from the source.

An app takes them all, and says once what is particular to it:

    # tests/test_guards.py
    from appcore.shell.testing.guards import *  # noqa: F403

    @pytest.fixture(scope="session")
    def guarded(app_shell):
        return Guarded(app_shell, root=Path(__file__).parents[1], …)

The planted violations that show each one can fail are in appcore's own tests,
once: a guard that has never been seen to refuse anything proves nothing.
"""

from __future__ import annotations

import ast
import inspect
import re
import runpy
import sys
import textwrap
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import pytest
import yaml
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from pydantic import BaseModel

from appcore import Base
from appcore.config import DatabaseSettings

from .. import configfile, recover
from ..settings import Block
from ..shell import PUBLIC_PATHS, PUBLIC_PREFIXES, Shell
from ..tables import t
from . import all_routes


@dataclass(frozen=True)
class Guarded:
    """One app, and the exceptions it makes, each with its reason."""

    shell: Shell
    root: Path
    # Settings the shipped config.yaml does not mention.
    undocumented: dict[str, str] = field(default_factory=dict)
    # Settings the Admin page does not offer, beyond the ones no app does.
    withheld: dict[str, str] = field(default_factory=dict)
    # Lines in config.yaml that show an example rather than the default.
    examples: dict[str, str] = field(default_factory=dict)
    # Routes that check no token, and what they check instead.
    tokenless: dict[str, str] = field(default_factory=dict)
    searched: tuple[str, ...] = ("app", "tests", "docs", "deploy", "tools", ".github",
                                 "README.md", "AGENTS.md", "config.yaml", "docker-compose.yml")

    @property
    def app_dir(self) -> Path:
        return self.shell.app_dir


# --------------------------------------------------------------------------- #
# The build
# --------------------------------------------------------------------------- #

# Not the short form, which is ambiguous in a repository large enough to collide.
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")
IMAGE = re.compile(r"^\s*(?:FROM\s+(\S+)(?:\s+AS\s+(\S+))?|COPY\s+--from=(\S+))",
                   re.MULTILINE | re.IGNORECASE)


def pin_problem(pyproject: str) -> str | None:
    """What is wrong with the appcore pin, or None."""
    sources = tomllib.loads(pyproject).get("tool", {}).get("uv", {}).get("sources", {})
    if "appcore" not in sources:
        return "appcore has no [tool.uv.sources] entry, so it would come from PyPI"
    pin = sources["appcore"]
    if "rev" not in pin:
        return f"appcore is pinned without a rev: {pin}"
    if not FULL_SHA.match(str(pin["rev"])):
        return f"appcore's rev {pin['rev']!r} is not a full 40-character SHA"
    return None


def unpinned_images(dockerfile: str) -> list[str]:
    """Images named by a tag. A tag is a different image next month, so the build
    cannot be repeated and what actually ran cannot be looked up."""
    found = IMAGE.findall(dockerfile)
    stages = {stage for _, stage, _ in found if stage}
    named = [image or source for image, _, source in found]
    return [one for one in named if one not in stages and "@sha256:" not in one]


def test_appcore_is_pinned_to_a_full_revision(guarded):
    problem = pin_problem((guarded.root / "pyproject.toml").read_text(encoding="utf-8"))
    assert problem is None, problem


def test_every_image_is_pinned_by_digest(guarded):
    text = (guarded.root / "Dockerfile").read_text(encoding="utf-8")
    assert IMAGE.search(text), "no image was found to check"
    assert unpinned_images(text) == []


# --------------------------------------------------------------------------- #
# What the coverage measurement leaves out
# --------------------------------------------------------------------------- #

PRAGMA = re.compile(r"#\s*pragma:\s*no cover")
JUSTIFICATION = "Justification:"


def unjustified_pragmas(sources: dict[str, str]) -> list[str]:
    """`# pragma: no cover` with no reason in the three lines above it."""
    problems = []
    for name, text in sources.items():
        lines = text.splitlines()
        for number, line in enumerate(lines):
            if PRAGMA.search(line) and not any(
                    JUSTIFICATION in above for above in lines[max(0, number - 3):number]):
                problems.append(f"{name}:{number + 1}")
    return problems


def unjustified_exclusions(pyproject: str) -> list[str]:
    """Entries in coverage's `exclude_also` and `omit` with no reason above. Read
    as text on purpose: the reason is a comment, and a parser drops those."""
    problems, block, justified = [], None, False
    for line in pyproject.splitlines():
        stripped = line.strip()
        if re.match(r"^(exclude_also|omit)\s*=\s*\[", stripped):
            block, justified = stripped.split("=")[0].strip(), False
        elif block is None:
            continue
        elif stripped.startswith("]"):
            block = None
        elif stripped.startswith("#"):
            justified = justified or JUSTIFICATION in stripped
        elif stripped:
            if not justified:
                problems.append(f"{block}: {stripped}")
            justified = False
    return problems


def test_everything_left_out_of_coverage_says_why(guarded):
    """A pragma costs nothing to add, is invisible in a diff that is mostly other
    things, and takes a line out of the only automatic check on it for good."""
    sources = {str(path.relative_to(guarded.root)): path.read_text(encoding="utf-8")
               for path in sorted(guarded.app_dir.rglob("*.py"))}
    assert sources, "no source was found to check"
    assert unjustified_pragmas(sources) == []
    assert unjustified_exclusions(
        (guarded.root / "pyproject.toml").read_text(encoding="utf-8")) == []


# --------------------------------------------------------------------------- #
# Nobody's real figures
# --------------------------------------------------------------------------- #

BSB = re.compile(r"\b\d{3}-\d{3}\b")
DIGIT_RUN = re.compile(r"\b\d{13,19}\b")
SPACED_TFN = re.compile(r"\b\d{3} \d{3} \d{3}\b")
# In halves, because this file is one of those read: written whole, it would find
# itself.
UP_TOKEN = re.compile("up:" + "yeah:")


def _luhn(number: str) -> bool:
    total, parity = 0, len(number) % 2
    for index, digit in enumerate(int(d) for d in number):
        if index % 2 == parity:
            digit = digit * 2 - (9 if digit > 4 else 0)
        total += digit
    return total % 10 == 0


def _tax_file_number(number: str) -> bool:
    digits = [int(d) for d in number if d.isdigit()]
    return sum(d * w for d, w in zip(digits, (1, 4, 3, 7, 5, 8, 6, 9, 10), strict=True)) % 11 == 0


def identifying(text: str) -> list[str]:
    """Everything here that would name a person or their account: shapes that
    identify somebody, not merely ones that look financial."""
    return ([f"a BSB, {one}" for one in BSB.findall(text)]
            + [f"a card number, {run}" for run in DIGIT_RUN.findall(text) if _luhn(run)]
            + [f"a tax file number, {one}" for one in SPACED_TFN.findall(text)
               if _tax_file_number(one)]
            + ["a bank access token" for _ in UP_TOKEN.findall(text)])


def test_nothing_in_the_repository_identifies_anybody(guarded):
    """A real export used "just to check" gets committed, and then it is in the
    history whether or not the next commit takes it out."""
    problems, read = [], 0
    for name in guarded.searched:
        top = guarded.root / name
        for path in sorted(top.rglob("*")) if top.is_dir() else [top]:
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue                 # a picture cannot carry one as text
            read += 1
            problems += [f"{path.relative_to(guarded.root)}: {one}" for one in identifying(text)]
    assert read > 10, "the sweep found almost nothing to read"
    assert problems == []


# --------------------------------------------------------------------------- #
# Settings: in the file, on the page, or a reason why not
# --------------------------------------------------------------------------- #

KEY_LINE = re.compile(r"^(\s*)(#\s)?(\s*)([a-z_][a-z0-9_]*):(?:\s+(.*?))?(?:\s+#.*)?$")


def leaf_settings(model: type[BaseModel], prefix: str = "") -> list[str]:
    """Every setting, dotted: `database.type` rather than `database`."""
    out: list[str] = []
    for name, info in model.model_fields.items():
        kinds = [info.annotation, *getattr(info.annotation, "__args__", ())]
        nested = next((kind for kind in kinds
                       if isinstance(kind, type) and issubclass(kind, BaseModel)), None)
        out += leaf_settings(nested, f"{prefix}{name}.") if nested else [f"{prefix}{name}"]
    return out


def fragile_blocks(model: type[BaseModel], prefix: str = "") -> list[str]:
    """Headings that stop the app starting once every line under them is
    commented out, because YAML reads that as null."""
    out: list[str] = []
    for name, info in model.model_fields.items():
        for kind in (info.annotation, *getattr(info.annotation, "__args__", ())):
            if isinstance(kind, type) and issubclass(kind, BaseModel):
                if not issubclass(kind, (Block, DatabaseSettings)):
                    out.append(f"{prefix}{name}")
                out += fragile_blocks(kind, f"{prefix}{name}.")
    return out


def written_settings(config: str) -> dict[str, tuple[bool, object]]:
    """Every `key: value` line in config.yaml, commented out or not, by its full
    path: (commented, value). A commented line's depth is where its key starts
    once the `# ` is taken off."""
    stack: list[tuple[int, str]] = []
    out: dict[str, tuple[bool, object]] = {}
    for raw in config.splitlines():
        found = KEY_LINE.match(raw)
        if not found:
            continue
        lead, hashed, extra, key, value = found.groups()
        depth = len(lead) + (len(extra) if hashed else 0)
        while stack and stack[-1][0] >= depth:
            stack.pop()
        path = ".".join([one for _, one in stack] + [key])
        if value:
            out[path] = (bool(hashed), yaml.safe_load(value))
        else:
            stack.append((depth, key))
            out.setdefault(path, (bool(hashed), None))
    return out


def _settings_model(guarded) -> type[BaseModel]:
    return type(guarded.shell.settings)


def _config(guarded) -> dict[str, tuple[bool, object]]:
    return written_settings((guarded.root / "config.yaml").read_text(encoding="utf-8"))


def test_a_heading_with_nothing_under_it_means_its_defaults(guarded):
    """A config file must not break by being tidied."""
    assert fragile_blocks(_settings_model(guarded)) == [], "make these a `settings.Block`"


# What no app's file has a line for, and what every app's shows an example of
# because the default is nothing and an empty line says nothing.
UNDOCUMENTED = {"database.password": "the environment's: the file says so instead"}
_YOURS = "nothing until somebody names their own"
EXAMPLES = {
    "database.host": "the default is a name inside one kind of cluster",
    **{f"database.{key}": _YOURS for key in ("name", "user")},
    "auth.cookie_name": "worked out from the app's own name",
    **{f"auth.webauthn.{key}": _YOURS for key in ("rp_id", "rp_name")},
    **{f"auth.oidc.{key}": _YOURS for key in (
        "issuer", "client_id", "client_secret", "redirect_uri")},
}


def test_every_setting_is_in_the_shipped_config_or_says_why_not(guarded):
    """It works without: it has a default. So the only way to find out it exists
    would be to read the source."""
    known, written = leaf_settings(_settings_model(guarded)), _config(guarded)
    excused = {**UNDOCUMENTED, **guarded.undocumented}
    missing = [one for one in known if one not in written and one not in excused]
    assert missing == [], "add these to config.yaml, commented out at their defaults"
    assert sorted(set(excused) - set(known)) == [], "no longer settings"


def test_every_default_the_shipped_config_writes_down_is_the_default(guarded):
    defaults = _settings_model(guarded).model_construct()
    examples = {**EXAMPLES, **guarded.examples,
                **{f"links.{key}": _YOURS for key in guarded.shell.siblings}}
    wrong, compared = {}, 0
    for path, (commented, value) in _config(guarded).items():
        if not commented or value is None or path in examples:
            continue
        actual = defaults
        for part in path.split("."):
            actual = getattr(actual, part, KeyError)
        if actual is not KeyError:
            compared += 1
            if actual != value:
                wrong[path] = (value, actual)
    assert compared > 15, "the sweep found too few documented defaults to mean anything"
    assert wrong == {}, "config.yaml says the first and the app does the second"
    assert sorted(set(guarded.examples) - set(_config(guarded))) == [], "no longer in the file"


# What no app offers. Changing the database from inside the app that is using it
# is a way to be locked out of both, and a box that renders its own value puts a
# live credential on a screen somebody may be sharing.
_DATABASE = "the wizard sets it, once, on an install with nothing to lose yet"
WITHHELD = {
    "app_name": "fixed at build time, and it names the SQLite file",
    **{f"database.{key}": _DATABASE for key in (
        "type", "path", "host", "port", "name", "user", "password", "sslmode")},
    "auth.cookie_name": "renaming it signs everybody out, and nothing is gained",
    "auth.oidc.client_secret": "a credential: the file or the environment, never a page",
}


def test_every_setting_is_on_the_admin_page_or_says_why_not(guarded):
    offered = {option.name for option in guarded.shell.config.options}
    known, withheld = set(leaf_settings(_settings_model(guarded))), {**WITHHELD, **guarded.withheld}
    assert sorted(known - offered - set(withheld)) == [], "neither offered nor withheld"
    assert sorted(offered & set(withheld)) == [], "offered after all"
    assert sorted(offered - known) == [], "writes a key nothing reads"
    assert sorted(set(withheld) - known) == [], "no longer settings"


def test_every_optional_setting_may_be_left_empty(guarded):
    """Or it could be set once and never unset."""
    optional = [option for option in guarded.shell.config.options if option.optional]
    assert optional, "no setting is optional"
    assert [option.name for option in optional
            if configfile.coerce(option, "") not in (None, [])] == []


# --------------------------------------------------------------------------- #
# The database
# --------------------------------------------------------------------------- #

def unscoped_tables(tables, noun: str, scoped: set[str]) -> list[str]:
    """Tables with a column naming the tenant that the filter does not know."""
    # Who may open what, and which one is open: read before there is a tenant.
    access = {f"{noun}_member", f"{noun}_invite", "user", "user_session", f"api_key_{noun}"}
    names = {f"{noun}_id", "tenant_id"}
    return sorted(table.name for table in tables
                  if names & set(table.columns.keys())
                  and table.name not in access and table.name not in scoped)


def test_every_table_with_a_tenant_id_is_scoped(guarded):
    """One that is not is everybody's, however careful the query over it looks."""
    scoped = {model.__tablename__ for model in t.scoped_models}
    assert scoped, "nothing is scoped at all"
    assert unscoped_tables(Base.metadata.sorted_tables, t.name, scoped) == []


def test_the_migrations_build_what_the_models_describe(guarded, session_factory):
    """A column no migration adds is invisible until something selects it, which
    is a page nobody opened in the tests."""
    with session_factory() as db:
        context = MigrationContext.configure(db.connection(), opts={"compare_type": True})
        difference = compare_metadata(context, Base.metadata)
    assert difference == [], "generate a migration for the change, or correct the model"


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

# Each refuses the request unless something proves it genuine: a session's token,
# the one the sign-in pages carry before there is a session, a provider's
# signature, an API key, or the first-run wizard, which checks its own.
PROOFS = {"verify_csrf", "allow_write", "verify_pre_auth_csrf", "verify_logout_token",
          "api_session", "step"}


def calls(handler) -> set[str]:
    """Every name a handler calls, read off its syntax tree: matching the text
    would pass one that only mentions a check in its docstring. A function handed
    to `asyncio.to_thread` is called too."""
    def name(node) -> str:
        return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")

    found = set()
    for node in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(handler)))):
        if isinstance(node, ast.Call):
            found.add(name(node.func))
            if name(node.func) == "to_thread" and node.args:
                found.add(name(node.args[0]))
    return found


def _writing(shell):
    return [route for route in all_routes(shell.app)
            if (getattr(route, "methods", None) or set()) - {"GET", "HEAD", "OPTIONS"}]


def unproven_writes(shell) -> list[str]:
    return sorted(route.path for route in _writing(shell) if not calls(route.endpoint) & PROOFS)


def test_every_write_checks_where_it_came_from(guarded):
    assert len(_writing(guarded.shell)) > 40, "the sweep is almost empty"
    assert unproven_writes(guarded.shell) == sorted(guarded.tokenless), (
        "these answer a form on anybody's page: verify the token, or say in `tokenless` what "
        "is checked instead")


def unguarded_pages(shell) -> list[str]:
    """Routes only a signed-in person should reach that never load who that is."""
    asks = {"scoped", "anon", "load_auth", "api_session", "step"}
    return sorted({route.path for route in all_routes(shell.app)
                   if route.path not in PUBLIC_PATHS
                   and not route.path.startswith((*PUBLIC_PREFIXES, "/openapi", "/docs", "/redoc"))
                   and not calls(route.endpoint) & asks})


def test_every_page_asks_who_is_there(guarded):
    """Being behind the sign-in is not being entitled: a page that opens its own
    session has not asked whose figures it is reading."""
    assert unguarded_pages(guarded.shell) == []


def unlisted_endpoints(shell, listed: str) -> list[str]:
    """What a key can call that the profile page, where the key is made, does not
    say. An id in an address is listed as any one of them: `/fy/2026`."""
    found = []
    for route in all_routes(shell.app):
        if route.path.startswith("/api/"):
            address = re.sub(r"\\\{[^}]+\\\}", r"[^\\s/?]+", re.escape(route.path))
            found += [f"{method} {route.path}" for method in sorted(route.methods - {"HEAD"})
                      if not re.search(rf"^{method}\s+{address}(?=[\s?]|$)", listed, re.M)]
    return sorted(found)


def test_the_profile_page_lists_every_endpoint(guarded):
    listed = guarded.shell.templates.env.get_template("_endpoints.html").render()
    assert unlisted_endpoints(guarded.shell, listed) == []


# --------------------------------------------------------------------------- #
# Templates
# --------------------------------------------------------------------------- #

DESTROYS = re.compile(r"/(delete|remove|revoke|unlink|disconnect)\b")


def template_problems(name: str, text: str, elsewhere: str = "") -> list[str]:
    """What has gone wrong in a template before, wherever it is found again.
    `elsewhere` is the other templates, one of which may hold a form's button."""
    problems = []
    if re.search(r"<a\b[^>]*>\s*<button", text):
        problems.append("a button inside a link: two tab stops, and two styles to disagree")
    for handler in re.findall(r"\son[a-z]+=\"([^\"]*)\"", text):
        if "{{" in handler or "{%" in handler:
            problems.append(f"text from the page inside a script: {handler[:60]}")
    for title in re.findall(r"{%-?\s*block title\s*-?%}(.*?){%", text, re.S):
        if "<" in title:
            problems.append(f"markup in the title: {title[:60]}")
    if re.search(r"\w\(s\)", re.sub(r"{[{%].*?[}%]}", "", text, flags=re.S)):
        problems.append("a noun written with (s): use the `plural` filter")
    for form in re.findall(r"<form\b[^>]*method=\"post\"[^>]*>.*?</form>", text, re.S | re.I):
        if "_csrf" not in form:
            problems.append(f"a form with no token: {form[:80]}")
        # Signing a session out says "revoke" and loses nothing, so it is not red.
        where = re.search(r'action="([^"]*)"', form)
        if where and DESTROYS.search(where[1]) and "/sessions/" not in where[1]:
            named = re.search(r'\bid="([^"]+)"', form[:form.index(">")])
            pressed = re.findall(r"<button\b[^>]*>", form)
            if named:                    # a button elsewhere can submit it, by its name
                pressed += re.findall(rf'<button\b[^>]*\bform="{named[1]}"[^>]*>',
                                      text + elsewhere)
            pressed = [one for one in pressed if 'type="button"' not in one]
            if not pressed or any("danger" not in one for one in pressed):
                problems.append(f"it destroys something and its button is not red: {where[1]}")
    for button in re.findall(r'<(?:button|a)\b[^>]*class="([^"]*)"', text):
        if {"secondary", "danger"} <= set(button.split()):
            problems.append("a button that is quiet and destructive at once")
    return [f"{name}: {one}" for one in problems]


SHELL_TEMPLATES = Path(__file__).parents[1] / "templates"


def problems_in(*folders: Path) -> list[str]:
    """What is wrong in the first folder's templates, the others' being there to
    be included."""
    found = {path: path.read_text(encoding="utf-8")
             for folder in folders for path in sorted(folder.rglob("*.html"))}
    mine = [path for path in found if path.is_relative_to(folders[0])]
    assert mine, "no template was found to check"
    every = "\n".join(found.values())
    return [problem for path in mine
            for problem in template_problems(path.name, found[path], every)]


def test_no_template_has_what_went_wrong_before(guarded):
    assert problems_in(guarded.app_dir / "templates", SHELL_TEMPLATES) == []


# --------------------------------------------------------------------------- #
# The way back in
# --------------------------------------------------------------------------- #

def test_a_locked_out_administrator_has_a_way_back_in(guarded, session_factory, monkeypatch,
                                                      capsys):
    """`python -m app.recover`, which the docs name and nobody runs until the day it
    has to work. Refused here, because a refusal that exits 0 reads as done."""
    monkeypatch.setattr(recover, "make_session_factory", lambda _database: session_factory)
    monkeypatch.setattr(sys, "argv", ["recover", "--email", "nobody@example.com", "--clear-2fa"])
    with pytest.raises(SystemExit) as done:
        runpy.run_module(f"{guarded.app_dir.name}.recover", run_name="__main__")
    assert done.value.code == 1
    assert "No account with email 'nobody@example.com'" in capsys.readouterr().err
