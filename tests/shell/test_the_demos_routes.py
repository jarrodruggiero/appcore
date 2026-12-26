"""The demo, tested as an app tests itself: the shared walks over its routes."""

from __future__ import annotations

import datetime as dt
import shutil

import pytest
from alembic import command
from alembic.config import Config
from demo.main import shell
from demo.models import Bed, Harvest, Plant, Planting
from jinja2 import ChoiceLoader, DictLoader
from sqlalchemy import select, text

from appcore.shell import tenancy
from appcore.shell.tables import t
from appcore.shell.testing import all_routes
from appcore.shell.testing.walk import (
    Field,
    Walk,
    fields_in,
    kept_columns,
    method,
    unpublished,
)


def furnish(db, tenant_id):
    bed, picked = Bed(name="Beans"), Harvest(what="Beans", picked=dt.date(2026, 7, 1))
    db.add_all([bed, picked])
    db.flush()
    return {"bed_id": bed.id, "/harvests": picked.id}


NOTE = ("page.txt", b"Beans, 2.5")
WALK = Walk(shell, furnish=furnish,
            files={"/beds/import": ("beds.txt", b"east\nwest\n"),
                   "/harvests/fill": NOTE, "/harvests/{row_id}/fill": NOTE},
            values={"picked": "2026-07-02", "kilos": "1.5", "climate": "temperate"})

test_every_page_opens = WALK.pages()
test_a_viewer_changes_nothing = WALK.viewers()
test_a_viewer_is_offered_nothing_they_would_be_refused = WALK.offers()
test_nothing_is_written_without_the_token = WALK.tokens()
test_what_is_kept_is_published_or_says_why_not = WALK.published(
    {"bed.name": "beds"}, {
        "bed.id": "A surrogate key, and nothing here takes one back.",
        "garden.climate": "Shown on the admin page, and of no use to a program.",
        "harvest": "Kept to show a list that somebody edits by hand.",
        "plant": "The catalogue, which is the same for every garden.",
        "planting": "Which plant is in which garden: nothing asks for it yet.",
        "seedling": "Another app's figures, which are that app's to publish."})
test_hostile_input_breaks_nothing = WALK.hostile()
test_no_page_has_a_layout_fault = WALK.layout()


def route_to(name: str):
    [found] = [route for route in all_routes(shell.app) if f"{method(route)} {route.path}" == name]
    return found


def test_a_field_the_walk_cannot_see_has_to_be_listed(monkeypatch):
    """One nobody listed is one nobody abuses, and the walk would pass all the same."""
    settings, harvests = route_to("POST /admin/settings"), route_to("POST /harvests")
    with pytest.raises(AssertionError, match="/admin/settings: it reads its form itself"):
        WALK.fields(settings)
    listed = Walk(shell, by_hand={"/admin/settings": [Field("restart", "form")]})
    assert [one.name for one in listed.fields(settings)] == ["restart"]

    assert [one.name for one in WALK.fields(harvests)] == ["submission", "what", "picked", "kilos"]
    env = shell.templates.env
    monkeypatch.setattr(env, "loader", ChoiceLoader([DictLoader({
        "_harvest_form.html": '<input name="what"><input name="kilos_{{ bed }}">'}), env.loader]))
    with pytest.raises(AssertionError, match="_harvest_form.html makes up the names"):
        WALK.fields(harvests)


def test_a_list_is_sent_the_way_a_browser_sends_it(shell, people, session_factory, sign_in):
    """Its form can carry a file, so nothing at the edge looks through it. Sent the other
    way the walk would meet the check there, and find nothing wrong here."""
    typed, carries = "application/x-www-form-urlencoded", "multipart/form-data"
    for name, kind in (("/harvests", carries), ("/harvests/{row_id}", carries),
                       ("/harvests/{row_id}/remove", typed)):
        route = route_to(f"POST {name}")
        world = WALK.world(route, shell, people, session_factory, sign_in)
        answer = WALK.send(world, route, WALK.careful(
            route, WALK.furnished(session_factory, world.tenant)))
        assert (answer.status_code, answer.headers["location"]) == (303, "/?year=2026"), name
        assert answer.request.headers["content-type"].split(";")[0] == kind, name


def test_every_request_finds_the_same_rows(session_factory, people):
    """What the last one left is gone, or the hundredth reads a hundred of everything. Not
    another garden's, not the catalogue, which is everybody's, and not the shell's own."""
    with session_factory() as db:
        for garden in (people.tenant, people.elsewhere):
            tenancy.bind_unchecked(db, garden)
            db.add_all([Bed(name="Left over"), Planting(count=1, plant=Plant(name="Bean")),
                        t.Link(app="kitchen", key="k")])
            db.flush()
        db.commit()
    for _ in range(3):
        WALK.furnished(session_factory, people.tenant)

    def there(garden: int) -> tuple:
        with session_factory() as db:
            tenancy.bind_unchecked(db, garden)
            return tuple(db.scalars(select(column)).all() for column in (
                Bed.name, Harvest.what, Planting.count, Plant.name, t.Link.app))

    assert there(people.tenant) == (["Beans"], ["Beans"], [], ["Bean", "Bean"], ["kitchen"])
    assert there(people.elsewhere) == (["Left over"], [], [1], ["Bean", "Bean"], ["kitchen"])


SECOND = '''
import sqlalchemy as sa
from alembic import op

revision, down_revision = "0002", "0001"
branch_labels = depends_on = None


def upgrade():
    op.drop_table("shed")
    with op.batch_alter_table("bed") as bed:
        bed.drop_column("shade")
        bed.add_column(sa.Column("sun", sa.String(9)))
    {up}


def downgrade():
    {down}
    with op.batch_alter_table("bed") as bed:
        bed.drop_column("sun")
        bed.add_column(sa.Column("shade", sa.String(9)))
    op.create_table("shed", sa.Column("id", sa.Integer))
    op.execute("INSERT INTO shed VALUES (1)")
'''


@pytest.fixture
def second_version(shell, session_factory, tmp_path, monkeypatch):
    """The demo, a version later: a column more, and a column and a table fewer."""
    engine = session_factory.kw["bind"]
    with engine.begin() as conn:      # what the first had, and the second does without
        conn.execute(text("CREATE TABLE shed (id INTEGER)"))
        conn.execute(text("ALTER TABLE bed ADD COLUMN shade VARCHAR(9)"))
    config = Config()
    config.set_main_option("sqlalchemy.url", engine.url.render_as_string(
        hide_password=False).replace("%", "%%"))
    config.set_main_option("script_location", str(tmp_path / "scripts"))

    def made(up: str = "pass", down: str = "pass"):
        shutil.copytree(shell.db.migrations, tmp_path / "scripts",
                        ignore=shutil.ignore_patterns("__pycache__"))
        (tmp_path / "scripts/versions/0002.py").write_text(SECOND.format(up=up, down=down))
        monkeypatch.setattr(shell.db, "migrations", str(tmp_path / "scripts"))
        command.upgrade(config, "head")

        def there(what: str):
            with engine.connect() as conn:
                return conn.scalar(text(f"SELECT {what}"))

        return there

    yield made
    command.downgrade(config, "0001")
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE shed"))
        conn.execute(text("ALTER TABLE bed DROP COLUMN shade"))


def test_a_migration_that_keeps_every_row_is_let_through(shell, people, session_factory,
                                                         second_version):
    """One may add rows of its own, and leave out what the version before had."""
    there = second_version(up="op.execute(\"INSERT INTO plant (name) VALUES ('Fig')\")")
    WALK.migrations()(shell, people, session_factory)
    assert there("count(*) FROM bed") == 1
    assert there("version_num FROM alembic_version") == "0002"


@pytest.mark.parametrize("does, says", [
    ({"up": 'op.execute("DELETE FROM harvest")'}, "0002 loses or changes rows of harvest"),
    ({"up": "op.execute(\"UPDATE bed SET name = 'Peas'\")"}, "0002 loses or changes rows of bed"),
    ({"down": 'op.execute("DELETE FROM harvest")'}, "the way down from 0002 empties harvest"),
])
def test_one_that_loses_a_row_is_found(shell, people, session_factory, second_version, does, says):
    """And the next test still finds the latest version."""
    there = second_version(**does)
    with pytest.raises(AssertionError, match=says):
        WALK.migrations()(shell, people, session_factory)
    assert there("version_num FROM alembic_version") == "0002"


def test_an_app_with_one_migration_has_none_to_try(shell, people, session_factory):
    with pytest.raises(pytest.skip.Exception, match="only the first"):
        WALK.migrations()(shell, people, session_factory)


@pytest.mark.parametrize("shows, found", [
    ("{{ one.what | safe }}", "the markup came back unescaped"),
    ("{{ 1 // ('<' not in one.what) }}", "ZeroDivisionError")])
def test_the_page_a_form_comes_back_to_is_looked_at(
        shell, people, session_factory, sign_in, monkeypatch, shows, found):
    """A form can take what the page it leads to cannot show."""
    env = shell.templates.env
    monkeypatch.setattr(env, "loader", ChoiceLoader([DictLoader({
        "home.html": "{% for one in picked %}" + shows + "{% endfor %}"}), env.loader]))
    with pytest.raises(AssertionError) as wrong:
        test_hostile_input_breaks_nothing(
            route_to("POST /harvests"), shell, people, session_factory, sign_in)
    assert f"what=markup: then /?year=2026: {found}" in str(wrong.value)


def test_an_apps_own_settings_are_abused_on_the_shells_page(monkeypatch):
    """The walk leaves the shell's routes out, and that one hands the app a form."""
    def abused() -> set[str]:
        [each] = [mark for mark in WALK.hostile().pytestmark if mark.name == "parametrize"]
        return {route.id for route in each.args[1]}

    assert [one.name for one in WALK.fields(route_to("POST /admin"))] == ["name", "climate"]
    assert "POST /admin" in abused()
    monkeypatch.setattr(shell, "tenant_form", None)
    assert "POST /admin" not in abused()


def test_a_chart_in_a_colour_nobody_is_offered_is_found(
        shell, people, session_factory, sign_in, visitor, monkeypatch):
    """The compost page draws in two, so one that says it uses one is refused."""
    monkeypatch.setattr(shell, "chart_colours", 1)
    with pytest.raises(AssertionError, match="/compost: a chart in colour 2, and 1 offered"):
        test_every_page_opens(
            route_to("GET /compost"), shell, people, session_factory, sign_in, visitor)


def test_what_an_app_keeps_is_its_own_and_not_the_shells():
    kept = kept_columns()
    assert {"bed.name", "plant.name", "garden.climate"} <= kept
    assert not {"garden.name", "user.email", "link.key", "bed.garden_id"} & kept


def test_every_way_the_two_can_disagree_is_found():
    seen = fields_in({"beds": [{"name": "north", "size": {"m": 1}}]})
    assert seen == {"beds", "beds[].name", "beds[].size", "beds[].size.m"}
    kept, why = {"bed.name", "bed.size", "plant.id"}, "The same for every garden there is."
    right = {"bed.name": "beds[].name", "bed.size": "beds[].size.m"}
    assert unpublished(kept, seen, right, {"plant": why}) == []
    assert unpublished(kept | {"bed.soil"}, seen, right, {"plant": why}) == [
        "bed.soil: say where it is published, or why it is withheld"]
    assert unpublished(kept, seen, {**right, "bed.name": "beds[].title"}, {"plant": why}) == [
        "bed.name: the API has no beds[].title"]
    assert unpublished(kept, seen, right, {"plant": why, "bed.name": why}) == [
        "bed.name: published and withheld"]
    assert unpublished(kept, seen, {**right, "bed.colour": "beds"}, {"plant": why}) == [
        "bed.colour: no such column any more"]
    assert unpublished(kept, seen, right, {"plant": "internal"}) == [
        "plant: say why, and not what"]
