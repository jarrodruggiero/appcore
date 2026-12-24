"""The fail-closed filter keeping one tenant's rows out of another's.

A security boundary, so two guarantees are covered separately: a session with NO
tenant must refuse rather than return everybody's rows, and a bound one must
return only its own down every load path. Top-level select, eager load and lazy
load each get a test, because a miss in any one serves somebody else's figures.

The neighbour's rows carry an unmistakable value (999 plants), so a leak reads
as a leak rather than as an off-by-one.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from demo.models import Base, Bed, Plant, Planting, Seedling
from factories import make_garden, make_user
from sqlalchemy import Column, Integer, MetaData, Table, delete, func, insert, select, update
from sqlalchemy.orm import aliased, joinedload, selectinload

from appcore.shell import tenancy
from appcore.shell.tables import t

# Written out rather than read off the registry: dropping a model from that has
# to make a test fail, and a test that imports its own expectation cannot notice.
PERSONAL = [Bed, Planting, Seedling]


@pytest.fixture
def two(bound, owner):
    """Two gardens growing the SAME plant, the session bound to the first, so
    that isolation has to come from the filter. Expunged at the end: a row
    remembered by the session would pass with the filter switched off."""
    user, garden = owner
    fern = Plant(name="fern")
    bound.add(fern)
    bound.flush()
    neighbour = make_garden(bound, "Next door", owner=make_user(bound, "n@example.test"))
    bound.add_all([Planting(plant_id=fern.id, count=10),
                   Planting(plant_id=fern.id, count=999, tenant_id=neighbour.id)])
    bound.commit()
    bound.expunge_all()
    return SimpleNamespace(db=bound, garden=garden.id, neighbour=neighbour.id, fern=fern.id)


def counts(db):
    return sorted(db.scalars(select(Planting.count)))


# --------------------------------------------------------------------------- #
# No tenant on the session
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("model", [*PERSONAL, "link"], ids=str)
def test_personal_data_with_no_tenant_is_refused(db, model):
    with pytest.raises(tenancy.TenancyError):
        db.scalars(select(t.Link if model == "link" else model)).all()


@pytest.mark.parametrize("shape", ["count", "join", "eager", "joined eager", "nested eager",
                                   "from the left", "subquery", "update", "delete"])
def test_every_way_of_reaching_it_is_refused(db, two, session_factory, shape):
    inner = select(Planting.plant_id).subquery()
    statement = {
        "count": select(func.count()).select_from(Planting),
        "join": select(Plant).join(Planting),
        "eager": select(Plant).options(selectinload(Plant.plantings)),
        "joined eager": select(Plant).options(joinedload(Plant.plantings)),
        "nested eager": select(Plant).options(
            joinedload(Plant.plantings).joinedload(Planting.plant)),
        "from the left": select(Plant).select_from(Planting).join(
            Plant, Planting.plant_id == Plant.id),
        "subquery": select(Plant).join(inner, inner.c.plant_id == Plant.id),
        "update": update(Planting).values(count=0),
        "delete": delete(Planting),
    }[shape]
    with session_factory() as unbound, pytest.raises(tenancy.TenancyError):
        unbound.execute(statement).unique().all()


def test_a_lazy_load_from_an_unbound_session_is_refused(two, session_factory):
    """The plant itself is everybody's, so loading it is legal. Touching its
    plantings afterwards is a select with no tenant."""
    with session_factory() as unbound:
        fern = unbound.scalars(select(Plant)).one()
        with pytest.raises(tenancy.TenancyError):
            _ = fern.plantings


def test_what_is_nobodys_needs_no_tenant(two, session_factory):
    with session_factory() as unbound:
        assert [one.name for one in unbound.scalars(select(Plant))] == ["fern"]


# --------------------------------------------------------------------------- #
# Bound to one
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("statement", [
    select(Planting), select(aliased(Planting)),
    select(Plant).options(selectinload(Plant.plantings)),
    select(Plant).options(joinedload(Plant.plantings)),
    select(Plant),
], ids=["select", "alias", "eager", "joined", "lazy"])
def test_only_its_own_rows_come_back(two, statement):
    rows = two.db.scalars(statement).unique().all()
    found = [row.count for row in rows] if not isinstance(rows[0], Plant) else [
        one.count for one in rows[0].plantings]
    assert found == [10]


def test_columns_and_counts_are_filtered_too(two):
    assert counts(two.db) == [10]
    assert two.db.scalar(select(func.count()).select_from(Planting)) == 1


def test_a_join_does_not_reveal_what_only_the_neighbour_has(two):
    rose = Plant(name="rose")
    two.db.add(rose)
    two.db.flush()
    two.db.add(Planting(plant_id=rose.id, count=5, tenant_id=two.neighbour))
    two.db.commit()
    two.db.expunge_all()

    assert two.db.scalars(select(Plant.name).join(Planting)).all() == ["fern"]


def test_the_other_one_sees_the_mirror_image(two, session_factory):
    with session_factory() as other:
        tenancy.bind_unchecked(other, two.neighbour)
        assert counts(other) == [999]


def test_an_update_and_a_delete_reach_only_their_own_rows(two, session_factory):
    """Loader criteria say "select" on the tin. Unfiltered, both of these reported
    success on every tenant's rows."""
    two.db.execute(update(Planting).values(count=11))
    two.db.commit()
    with tenancy.unscoped_session(session_factory) as every:
        assert counts(every) == [11, 999]

    two.db.execute(delete(Planting))
    two.db.commit()
    with tenancy.unscoped_session(session_factory) as every:
        assert counts(every) == [999]


def test_a_bulk_insert_is_refused(two):
    """Nothing can filter one, so it could write into any tenant it names."""
    with pytest.raises(tenancy.TenancyError, match="bulk insert"):
        two.db.execute(insert(Planting).values(plant_id=two.fern, count=1,
                                               garden_id=two.neighbour))


# --------------------------------------------------------------------------- #
# New rows
# --------------------------------------------------------------------------- #

def test_a_new_row_gets_the_sessions_tenant(two):
    bed = Bed(name="north")
    two.db.add(bed)
    two.db.flush()
    assert bed.tenant_id == two.garden


def test_a_row_that_names_its_tenant_keeps_it(two):
    bed = Bed(name="north", tenant_id=two.neighbour)
    two.db.add(bed)
    two.db.flush()
    assert bed.tenant_id == two.neighbour


# --------------------------------------------------------------------------- #
# Which one a request may bind
# --------------------------------------------------------------------------- #

def test_only_a_member_may_bind_one(two, session_factory, owner):
    user, _garden = owner
    with session_factory() as db:
        tenancy.bind_for(db, user.id, two.garden)
        assert counts(db) == [10]
    for refused in (two.neighbour, 12345):
        with session_factory() as db, pytest.raises(tenancy.TenancyError, match="not a member"):
            tenancy.bind_for(db, user.id, refused)


def test_the_list_of_them_is_the_members_own(two, session_factory, owner):
    with session_factory() as db:
        assert tenancy.tenants_for(db, owner[0].id) == [two.garden]


def test_unscoped_reads_every_tenants_rows(two, session_factory):
    with tenancy.unscoped_session(session_factory) as every:
        assert counts(every) == [10, 999]


# --------------------------------------------------------------------------- #
# Nothing left out
# --------------------------------------------------------------------------- #

# Every table with a tenant's id holds something of one tenant's, so the filter
# covers it unless it is here, saying why not. A new table fails until somebody
# decides.
UNSCOPED = {
    "garden_member": "who may open which: read to build that list, before one is chosen",
    "garden_invite": "opened by somebody who is not a member yet",
    "api_key_garden": "which gardens a key reaches, read before one is bound",
}


def _unaccounted(tables, scoped: set[str], exempt) -> set[str]:
    return {table.name for table in tables if "garden_id" in table.c} - scoped - set(exempt)


def test_the_sweep_finds_a_table_nobody_registered():
    planted = Table("planted", MetaData(), Column("id", Integer, primary_key=True),
                    Column("garden_id", Integer))
    assert _unaccounted([planted], set(), UNSCOPED) == {"planted"}


def test_every_table_with_a_tenants_id_is_scoped_or_says_why_not():
    tables = list(Base.metadata.tables.values())
    scoped = {model.__table__.name for model in t.scoped_models}
    assert scoped == {"bed", "harvest", "planting", "seedling", "link"}
    assert _unaccounted(tables, scoped, UNSCOPED) == set()
    stale = set(UNSCOPED) - {table.name for table in tables if "garden_id" in table.c}
    assert not stale, f"listed as unscoped, with no garden_id: {stale}"
