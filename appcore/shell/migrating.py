"""What an app's `migrations/env.py` does, which is the same in every app:

    from app.models import Base
    from app.settings import InningsSettings
    from appcore.shell.migrating import run

    run(Base.metadata, InningsSettings)

The scripts themselves are the app's, since the tables are.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import JSON, engine_from_config, event, pool
from sqlalchemy.sql.elements import False_, True_

from appcore import load_config


def run(metadata, settings_class) -> None:
    config = context.config
    # From the command line no address is set, so it comes from the app's own
    # settings. `upgrade_to_head()` sets it.
    if not config.get_main_option("sqlalchemy.url"):
        url = load_config(settings_class).database.url
        config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    if context.is_offline_mode():
        _offline(config, metadata)
    else:
        _online(config, metadata)


def _as_written(kind: str, one, autogenerate):
    """How `alembic revision --autogenerate` writes two things, so that a script it
    makes on one database runs on the other.

    Left alone it writes what it compiled for the database it is on: a boolean's
    default as SQLite's 0, which Postgres refuses, and `JSONType` as its parts.
    """
    if kind == "server_default" and isinstance(getattr(one, "arg", None), (True_, False_)):
        return "sa.true()" if isinstance(one.arg, True_) else "sa.false()"
    if kind == "type" and isinstance(one, JSON):
        autogenerate.imports.add("from appcore import JSONType")
        return "JSONType"
    return False


def _offline(config, metadata) -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"), target_metadata=metadata,
        render_as_batch=True,  # SQLite: ALTERs become table rebuilds
        literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def _transactional_sqlite(engine) -> None:
    """Make SQLite's DDL roll back with everything else.

    pysqlite opens a transaction itself only before INSERT, UPDATE and DELETE,
    so Alembic, knowing that, runs SQLite's DDL outside one. A revision that
    failed part way then left its first steps applied, and every restart failed
    on them (stocktake decisions.md #136). SQLite itself can roll DDL back, so
    the transaction is handed to it: the driver's own handling off, BEGIN emitted
    here, and Alembic told the DDL is transactional.

    Nothing in a migration may then need to run outside a transaction:
    `PRAGMA foreign_keys` is ignored inside one, and VACUUM refuses to run.
    """

    @event.listens_for(engine, "connect")
    def _driver_hands_off(dbapi_connection, _record):
        dbapi_connection.isolation_level = None

    @event.listens_for(engine, "begin")
    def _begin(connection):
        connection.exec_driver_sql("BEGIN")


def _online(config, metadata) -> None:
    engine = engine_from_config(config.get_section(config.config_ini_section, {}),
                                prefix="sqlalchemy.", poolclass=pool.NullPool)
    sqlite = engine.dialect.name == "sqlite"
    if sqlite:
        _transactional_sqlite(engine)
    with engine.connect() as connection:
        context.configure(
            connection=connection, target_metadata=metadata,
            render_as_batch=True, render_item=_as_written,
            # Postgres already is; SQLite is once the driver lets it be.
            **({"transactional_ddl": True} if sqlite else {}))
        with context.begin_transaction():
            context.run_migrations()
