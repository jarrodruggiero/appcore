"""What the shared fixtures promise every application's tests."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, func, inspect, select, table, text
from sqlalchemy.exc import OperationalError

from appcore.shell.testing import add_member, backend, make_tenant, make_user
from appcore.testing import empty

pytestmark = pytest.mark.skipif(backend() != "postgres", reason="SQLite's is a file for each test")


def rows(db) -> dict[str, int]:
    return {name: db.scalar(select(func.count()).select_from(table(name)))
            for name in inspect(db.connection()).get_table_names()}


def test_a_test_starts_with_no_rows_and_the_first_id(template_db, session_factory):
    with session_factory() as db:
        garden = make_tenant(db, "Backyard", owner=make_user(db, "sam@example.test"))
        add_member(db, garden, make_user(db, "kit@example.test"))
        db.commit()
        assert sum(rows(db).values()) == 6
    empty(template_db)
    with session_factory() as db:
        left = rows(db)
        assert left.pop("alembic_version") == 1, "the next start would run every migration again"
        assert len(left) > 10 and not any(left.values()), left
        assert make_user(db, "robin@example.test").id == 1


def test_it_waits_for_what_the_last_test_left_running(app_shell, session_factory):
    """A row on its way in would be there for the next one."""
    hurried = create_engine(app_shell.settings.database.url,
                            connect_args={"options": "-c lock_timeout=100"})
    with session_factory() as db:
        make_user(db, "sam@example.test")
        with pytest.raises(OperationalError, match="lock timeout"):
            empty(hurried)
    hurried.dispose()


def test_rows_come_back_in_the_order_they_went_in(template_db):
    """Which a vacuum would change, for any that are read in no order."""
    with template_db.connect() as conn:
        may_be = conn.scalars(text(
            "SELECT relname FROM pg_class WHERE relkind = 'r' AND "
            "relnamespace = 'public'::regnamespace AND reloptions IS NULL")).all()
    assert may_be == ["alembic_version"]
