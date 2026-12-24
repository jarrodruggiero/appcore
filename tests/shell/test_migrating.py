"""A migration that fails part way leaves nothing behind (stocktake decisions.md
#136), and an app's `env.py` is two imports and a call."""

from __future__ import annotations

import os
import textwrap

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from appcore import upgrade_to_head
from appcore.config import DatabaseSettings

ENV = """
from demo.models import Base
from demo.settings import DemoSettings

from appcore.shell.migrating import run

run(Base.metadata, DemoSettings)
"""

REVISION = '''
"""One revision."""
import sqlalchemy as sa
from alembic import op

revision, down_revision = "0001", None
branch_labels = depends_on = None


def upgrade():
    op.create_table("shed", sa.Column("id", sa.Integer, primary_key=True))
    {then}


def downgrade():
    op.drop_table("shed")
'''


@pytest.fixture
def scripts(tmp_path):
    """An app's migrations folder, with one revision that ends with `then`."""
    def made(then: str = "pass") -> str:
        folder = tmp_path / "migrations"
        (folder / "versions").mkdir(parents=True, exist_ok=True)
        (folder / "env.py").write_text(ENV, encoding="utf-8")
        (folder / "script.py.mako").write_text("", encoding="utf-8")
        (folder / "versions" / "0001.py").write_text(
            textwrap.dedent(REVISION).format(then=then), encoding="utf-8")
        return str(folder)
    return made


def tables(db: DatabaseSettings) -> set[str]:
    engine = sa.create_engine(db.url)
    try:
        return set(sa.inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_a_revision_that_fails_leaves_nothing_behind(scripts, tmp_path):
    db = DatabaseSettings(type="sqlite", path=str(tmp_path / "a.db"))
    with pytest.raises(sa.exc.OperationalError):
        upgrade_to_head(db, scripts('op.execute("INSERT INTO nowhere VALUES (1)")'))
    assert "shed" not in tables(db), "half a migration was kept, and every restart fails on it"

    upgrade_to_head(db, scripts())
    assert tables(db) == {"shed", "alembic_version"}


def test_from_the_command_line_the_address_is_the_apps_own(scripts, tmp_path, monkeypatch, capsys):
    """`alembic revision --autogenerate` has no address but the settings'."""
    for name in [one for one in os.environ if one.startswith("APP_DATABASE__")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("APP_DATABASE__PATH", str(tmp_path / "100%.db"))
    config = Config()
    config.set_main_option("script_location", scripts())
    command.upgrade(config, "head")
    assert (tmp_path / "100%.db").exists()

    command.upgrade(config, "head", sql=True)
    assert "CREATE TABLE shed" in capsys.readouterr().out


def test_a_generated_script_runs_on_the_other_database_too(tmp_path, monkeypatch):
    """Made on SQLite, a boolean's default came out as its 0, which Postgres refuses."""
    for name in [one for one in os.environ if one.startswith("APP_DATABASE__")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("APP_DATABASE__PATH", str(tmp_path / "a.db"))
    folder = tmp_path / "made"
    (folder / "versions").mkdir(parents=True)
    (folder / "env.py").write_text("""
import sqlalchemy as sa
from demo.settings import DemoSettings
from appcore import JSONType
from appcore.shell.migrating import run

kept = sa.MetaData()
sa.Table("shed", kept, sa.Column("id", sa.Integer, primary_key=True),
         sa.Column("open", sa.Boolean, server_default=sa.false()),
         sa.Column("dry", sa.Boolean, server_default=sa.true()),
         sa.Column("roof", sa.String(9), server_default="tin"),
         sa.Column("tools", JSONType))
run(kept, DemoSettings)
""")
    (folder / "script.py.mako").write_text("""
import sqlalchemy as sa
from alembic import op
${imports}
revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}
def upgrade():
    ${upgrades}
""")
    config = Config()
    config.set_main_option("script_location", str(folder))
    command.revision(config, "shed", autogenerate=True, rev_id="0001")
    made = (folder / "versions" / "0001_shed.py").read_text()
    assert "from appcore import JSONType" in made and "'tools', JSONType" in made
    assert "'open', sa.Boolean(), server_default=sa.false()" in made
    assert "'dry', sa.Boolean(), server_default=sa.true()" in made
    assert "server_default='tin'" in made
    upgrade_to_head(DatabaseSettings(type="sqlite", path=str(tmp_path / "b.db")), str(folder))
