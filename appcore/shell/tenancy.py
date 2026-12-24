"""Automatic per-tenant filtering of the tables holding personal data.

Every `select()` on a session carrying a tenant id gets a `WHERE` on that id,
for every table that subclasses `Scoped` (tables.py): top-level queries, eager
loads and lazy loads alike.

**It fails closed.** A select touching a scoped model with no tenant on the
session raises rather than returning everything. `unscoped_session()` is the
only opt-out, and it is greppable.

UPDATE and DELETE are filtered too, and a bulk INSERT is refused, because
nothing can filter one. `before_flush` stamps the session's tenant onto rows
added the ordinary way.

TRUST BOUNDARY. This separates users *within the application*. It is not a
defence against somebody holding the database file.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import event, select
from sqlalchemy.orm import Session, with_loader_criteria

from .tables import t

_TENANT_KEY = "tenant_id"
_BYPASS_KEY = "tenant_unscoped"

_INSERT_MESSAGE = (
    "bulk insert into tenant data cannot be confined to a tenant — use "
    "session.add(), which inherits the session's tenant"
)

_NOT_A_MEMBER = "not a member of that tenant"

_UNBOUND_MESSAGE = (
    "query touches tenant data with no tenant on the session — use "
    "tenancy.bind_for(session, user_id, tenant_id), or unscoped_session(...) "
    "for the paths that legitimately have no single tenant"
)


class TenancyError(RuntimeError):
    """Raised when personal data is queried with no tenant context."""


def install(session_factory) -> None:
    """Attach the filter to a sessionmaker. Call once, at startup."""

    @event.listens_for(session_factory, "before_flush")
    def _stamp_tenant(session, _ctx, _instances) -> None:
        tenant_id = session.info.get(_TENANT_KEY)
        if tenant_id is None:
            return
        for obj in session.new:
            if isinstance(obj, t.Scoped) and obj.tenant_id is None:
                obj.tenant_id = tenant_id

    @event.listens_for(session_factory, "do_orm_execute")
    def _apply_tenant_filter(state) -> None:
        if state.is_column_load:
            return
        # UPDATE and DELETE are filtered as well as SELECT, which is not the
        # obvious reading of "loader criteria". It is deliberate: an
        # `update(Entry).values(...)` on a bound session is not a select,
        # so without this it rewrote every tenant's matching rows — including
        # somebody else's — and reported success. INSERT is the
        # exception, because there is nothing to filter; new rows are stamped by
        # `_stamp_tenant` above instead.
        if state.is_insert:
            # A bulk `insert(Entry).values(...)` is not stamped by
            # `_stamp_tenant` (which only sees `session.new`), so it can write
            # into any tenant it names, from a session bound to another one.
            # There is no correct filter for an insert, so it is refused:
            # `session.add()` goes through the stamped path and is what the app
            # uses. An import that genuinely needs bulk speed should get a
            # stamped bulk path here rather than an exemption.
            if _touches_scoped(state):
                raise TenancyError(_INSERT_MESSAGE)
            return
        if not (state.is_select or state.is_update or state.is_delete):
            return
        session = state.session
        if session.info.get(_BYPASS_KEY):
            return
        tenant_id = session.info.get(_TENANT_KEY)
        # A relationship load inherits the criteria from the query that loaded
        # its parent, so re-applying them here would double up. An UNBOUND
        # session has nothing to inherit, though, and a lazy `tenant.entries`
        # would hand back every tenant's rows — so the refusal still runs.
        if state.is_relationship_load:
            if tenant_id is None and _touches_scoped(state):
                raise TenancyError(_UNBOUND_MESSAGE)
            return
        if tenant_id is None:
            if _touches_scoped(state):
                raise TenancyError(_UNBOUND_MESSAGE)
            return
        # Applied to EVERY statement, not only ones naming a scoped model:
        # `select(Tenant)` carries the criteria forward to a later
        # `tenant.entries` lazy load. Skipping it here because the statement
        # "doesn't touch items" is exactly how that load comes back unfiltered.
        for model in t.scoped_models:
            state.statement = state.statement.options(
                with_loader_criteria(model, model.tenant_id == tenant_id, include_aliases=True)
            )


def _touches_scoped(state) -> bool:
    """Whether the statement selects, joins or eager-loads a scoped model.

    A cheap over-approximation, on purpose: refusing a query that turns out not
    to need a tenant is a loud, fixable error, while missing one is a leak.
    """
    for desc in getattr(state.statement, "column_descriptions", ()) or ():
        if desc.get("entity") in t.scoped_models:
            return True
    # An ORM UPDATE or DELETE names its target here rather than in columns.
    entity = (getattr(state.statement, "entity_description", None) or {}).get("entity")
    if entity in t.scoped_models:
        return True
    # A scoped table reached through FROM or JOIN rather than named as the
    # selected entity: `select(func.count()).select_from(Entry)` selects a
    # number, and `select(Tenant).join(Entry)` selects a tenant — both read
    # personal rows and neither appears above. Compared by table, because that
    # is what a JOIN carries.
    scoped_tables = {model.__table__ for model in t.scoped_models}
    for element in getattr(state.statement, "get_final_froms", lambda: ())():
        if _mentions(element, scoped_tables):
            return True
    # Eager loads name their target in the statement's options; the ORM path
    # they walk is the most reliable signal.
    for opt in getattr(state.statement, "_with_options", ()):
        for attr in getattr(opt, "path", ()) or ():
            if getattr(getattr(attr, "entity", None), "class_", None) in t.scoped_models:
                return True
    return False


def _mentions(element, tables: set) -> bool:
    """Whether a FROM element is, or joins, one of these tables."""
    if element in tables:
        return True
    left, right = getattr(element, "left", None), getattr(element, "right", None)
    if left is not None and _mentions(left, tables):
        return True
    if right is not None and _mentions(right, tables):
        return True
    inner = getattr(getattr(element, "element", None), "get_final_froms", None)
    if inner is not None:
        return any(_mentions(f, tables) for f in inner())
    return False


def bind_unchecked(session: Session, tenant_id: int) -> Session:
    """Confine a session to one tenant, trusting the caller about access.

    The mechanical half. It asks no questions, so **nothing that takes a tenant
    id from a request may call it** — use `bind_for`. Named awkwardly and left
    greppable for that reason.
    """
    session.info[_TENANT_KEY] = tenant_id
    return session


def bind_for(session: Session, user_id: int, tenant_id: int) -> Session:
    """Confine a session to a tenant this person is actually a member of.

    `t.Member` cannot itself be scoped — it is the rule that decides what is
    visible, so reading it has to work before any tenant is bound. The
    consequence is that tenant ids are enumerable, and an id in a URL would
    otherwise be enough: bind somebody else's and every filter in
    this module faithfully returns its rows.

    So membership is checked here, once, on the way in. This is the only way a
    request should ever choose a tenant.
    """
    member = session.scalar(
        select(t.Member.id).where(
            t.Member.tenant_id == tenant_id, t.Member.user_id == user_id
        )
    )
    if member is None:
        # Deliberately the same refusal whether the tenant belongs to somebody
        # else or does not exist: telling them apart confirms which ids are real.
        raise TenancyError(_NOT_A_MEMBER)
    return bind_unchecked(session, tenant_id)


def tenants_for(session: Session, user_id: int) -> list[int]:
    """Every tenant this person may see. The only correct way to list them."""
    return list(
        session.scalars(select(t.Member.tenant_id).where(t.Member.user_id == user_id))
    )


@contextmanager
def unscoped_session(session_factory) -> Iterator[Session]:
    """A session that may read every tenant's rows.

    For the paths that legitimately have no single tenant — a migration,
    housekeeping. Deliberately awkward to say and easy to
    grep for, because every use of it is a place the guarantee above does not
    apply.
    """
    with session_factory() as session:
        session.info[_BYPASS_KEY] = True
        yield session
