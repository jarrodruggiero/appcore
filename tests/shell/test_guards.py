"""The guards every app runs on itself: here they run on the demo, and each is
shown the thing it refuses. One that has never refused anything proves nothing."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from pydantic import BaseModel
from sqlalchemy import Column, ForeignKey, Integer, MetaData, Table

from appcore.shell import auth
from appcore.shell.testing.guards import (  # noqa: F401 - the ones a demo can pass
    SHELL_TEMPLATES,
    Guarded,
    fragile_blocks,
    identifying,
    leaf_settings,
    pin_problem,
    problems_in,
    template_problems,
    test_a_heading_with_nothing_under_it_means_its_defaults,
    test_a_locked_out_administrator_has_a_way_back_in,
    test_every_optional_setting_may_be_left_empty,
    test_every_page_asks_who_is_there,
    test_every_setting_is_on_the_admin_page_or_says_why_not,
    test_every_table_with_a_tenant_id_is_scoped,
    test_every_write_checks_where_it_came_from,
    test_no_template_has_what_went_wrong_before,
    test_the_migrations_build_what_the_models_describe,
    test_the_profile_page_lists_every_endpoint,
    unguarded_pages,
    unjustified_exclusions,
    unjustified_pragmas,
    unlisted_endpoints,
    unpinned_images,
    unproven_writes,
    unscoped_tables,
    written_settings,
)

SHA = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture(scope="session")
def guarded(app_shell):
    return Guarded(app_shell, root=Path(__file__).parent)


def test_the_shells_own_templates_have_nothing_that_went_wrong_before():
    assert len(list(SHELL_TEMPLATES.glob("*.html"))) > 30
    assert problems_in(SHELL_TEMPLATES) == []


# --------------------------------------------------------------------------- #
# Each one, shown what it refuses
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("sources, says", [
    ("", "no [tool.uv.sources] entry"),
    ('[tool.uv.sources]\nappcore = { git = "https://x.example", branch = "main" }', "without a rev"),
    ('[tool.uv.sources]\nappcore = { git = "https://x.example", rev = "3638b61" }', "not a full"),
])
def test_a_loose_pin_is_refused(sources, says):
    assert says in pin_problem(sources)


def test_a_full_revision_is_a_pin():
    assert pin_problem(f'[tool.uv.sources]\nappcore = {{ git = "x", rev = "{SHA}" }}') is None


def test_an_image_named_by_its_tag_is_found():
    digest = "@sha256:" + "0" * 64
    assert unpinned_images("FROM python:3.15-slim AS build\nCOPY --from=ghcr.io/x/uv:1 /uv /uv") \
        == ["python:3.15-slim", "ghcr.io/x/uv:1"]
    assert unpinned_images(f"FROM python:3.15-slim{digest} AS build\nFROM build\n"
                           "COPY --from=build /x /x") == []


def test_a_line_left_out_of_coverage_has_to_say_why():
    bare = "def f():  # pragma: no cover\n    pass\n"
    assert unjustified_pragmas({"a.py": bare}) == ["a.py:1"]
    assert unjustified_pragmas({"a.py": "# Justification: needs a real signal.\n" + bare}) == []
    listed = '[tool.coverage.report]\nexclude_also = [\n    "if TYPE_CHECKING:",\n]\n'
    assert unjustified_exclusions(listed) == ['exclude_also: "if TYPE_CHECKING:",']
    assert unjustified_exclusions(listed.replace(
        '    "if', '    # Justification: never runs.\n    "if')) == []


@pytest.mark.parametrize("text, what", [
    ("BSB 123" + "-456", "a BSB"),
    ("card 4111" + "111111111111", "a card number"),
    ("TFN 123 456" + " 782", "a tax file number"),
    ("token up:" + "yeah:abc", "a bank access token"),
])
def test_somebodys_number_is_found(text, what):
    assert what in identifying(text)[0]


def test_an_ordinary_number_is_not_somebodys():
    assert identifying("4111111111111112, 123 456 789, 12-345, 2026-07-01") == []


class Taps(BaseModel):
    count: int = 2


class Nested(BaseModel):
    name: str = "x"
    taps: Taps = Taps()


def test_settings_are_read_however_deep_they_are():
    assert leaf_settings(Nested) == ["name", "taps.count"]
    assert written_settings("name: y\ntaps:\n  # count: 2\n  # hours:\n  #   from: 6\n") == {
        "name": (False, "y"), "taps": (False, None), "taps.count": (True, 2),
        "taps.hours": (True, None), "taps.hours.from": (True, 6)}


def test_a_heading_that_would_stop_the_app_is_found():
    assert fragile_blocks(Nested) == ["taps"]


def test_a_table_nobody_registered_is_found():
    metadata = MetaData()
    Table("garden", metadata, Column("id", Integer, primary_key=True))
    for name in ("bed", "hose", "garden_member"):
        Table(name, metadata, Column("id", Integer, primary_key=True),
              Column("garden_id", ForeignKey("garden.id")))
    assert unscoped_tables(metadata.tables.values(), "garden", {"bed"}) == ["hose"]


class _Shell:
    """As much of an app as a guard over its routes looks at."""

    def __init__(self):
        self.app = FastAPI()

        @self.app.post("/careless")
        def careless(request: Request):
            """Never calls verify_csrf, and says so."""

        @self.app.post("/careful")
        async def careful(request: Request):
            await auth.verify_csrf(request, None)

        @self.app.get("/open")
        def open_to_all(request: Request):
            return auth.key_reach

        @self.app.get("/asked")
        def asked(request: Request):
            with self.scoped(request):
                pass


def test_a_write_that_checks_nothing_is_found():
    assert unproven_writes(_Shell()) == ["/careless"]


def test_a_page_that_never_asks_who_is_there_is_found():
    assert "/open" in unguarded_pages(_Shell()) and "/asked" not in unguarded_pages(_Shell())


@pytest.mark.parametrize("template, says", [
    ('<a href="/x"><button>Go</button></a>', "button inside a link"),
    ("""<b onclick="return confirm('{{ name }}?')">x</b>""", "inside a script"),
    ("{% block title %}<b>Beds</b>{% endblock %}", "markup in the title"),
    ("{{ n }} bed(s)", "(s)"),
    ('<form method="post" action="/x"><button>Go</button></form>', "no token"),
    ('<form method="post" action="/beds/1/delete">_csrf<button>Go</button></form>', "not red"),
    ('<form method="post" action="/beds/1/delete" id="f">_csrf</form><button form="f">x</button>',
     "not red"),
    ('<form method="post" action="/profile/2fa/off">_csrf<button>Go</button></form>', "not red"),
    ('<button class="secondary danger">Go</button>', "at once"),
    ('<div class="commitbar"><button>Go</button> <a class="wide" href="/x">Cancel</a></div>',
     "among the buttons"),
    ('<form action="/x" class="commitbar">_csrf<button>Go</button> <a href="/y">Cancel</a></form>',
     "among the buttons"),
    ("<td>{{ key.last_used_at.strftime('%d %b %H:%M') if key.last_used_at }}</td>", "in UTC"),
])
def test_what_went_wrong_in_a_template_before_is_found(template, says):
    assert says in template_problems("t.html", template)[0]


def test_an_ordinary_template_is_left_alone():
    assert template_problems("t.html", """{% block title %}{{ name }}{% endblock %}
        <a class="button" href="/x">Go</a> {{ cash(s) }} <p>Or <a href="/y">sign in</a>.</p>
        <div class="commitbar"><a class="wide button secondary" href="/x">Cancel</a></div>
        <form method="post" action="/x"><input name="_csrf" value="{{ t }}"></form>
        <td>{{ row.last_used.strftime('%d %b %H:%M') }} {{ held.as_at.strftime('%d %b') }}</td>
        """) == []


def test_an_endpoint_nobody_was_told_of_is_found(app_shell):
    listed = "GET  /api/v1/gardens   those a key reaches\nGET /api/v1/beds?since=2026-07-01\n"
    assert unlisted_endpoints(app_shell, listed) == ["POST /api/v1/beds"]
    # One that only starts the same is another one.
    assert "GET /api/v1/beds" in unlisted_endpoints(app_shell, listed.replace("beds", "bedsteads"))


def test_a_red_button_in_an_included_template_is_seen():
    form = '<form id="gone" method="post" action="/x/remove">_csrf</form>'
    red = '<button type="submit" form="gone" class="danger">Remove</button>'
    assert "not red" in template_problems("t.html", form)[0]
    assert template_problems("t.html", form, red) == []
    assert "not red" in template_problems("t.html", form, red.replace("danger", "small"))[0]
