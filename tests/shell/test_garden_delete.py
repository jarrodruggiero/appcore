"""Removing the last member, and the deletion it offers instead.

A garden is reachable only through membership — `load_auth` builds the list
from `garden_member`, and there is no admin override. So removing the only
member would leave a garden holding everything in it and visible to nobody.

The rules that matter are about what cannot happen by accident.
"""

from __future__ import annotations

import factories as fac
import pytest
from demo.models import Bed
from factories import make_login, session_csrf
from sqlalchemy import select

from appcore.shell import tenancy
from appcore.shell.tables import t

HTML = {"accept": "text/html"}


def _members(client, session_factory):
    with session_factory() as db:
        rows = db.scalars(select(t.Member)).all()
        return {r.id: r.role for r in rows}


@pytest.fixture
def owner(client, session_factory):
    make_login(client, session_factory)
    return client


# --------------------------------------------------------------------------- #
# What must not happen by accident
# --------------------------------------------------------------------------- #

def test_the_only_member_is_not_removed_without_saying_delete(owner, session_factory):
    """The garden would still exist, hold every bed, and be reachable by
    nobody — membership is the only route to one."""
    with session_factory() as db:
        member_id = db.scalar(select(t.Member)).id

    resp = owner.post(f"/admin/members/{member_id}/remove", follow_redirects=False,
                      data={"_csrf": session_csrf(session_factory)})

    assert "needs+an+owner" in resp.headers["location"]
    with session_factory() as db:
        assert db.scalar(select(t.Member)) is not None
        assert db.scalar(select(t.Tenant)) is not None


def test_the_last_owner_is_not_removed_while_others_remain(owner, session_factory):
    """Different case, same refusal: the garden would be left with members
    and nobody able to administer it. No deletion is offered — other people
    are still in it."""
    with session_factory() as db:
        second = fac.make_user(db, "second@example.test")
        garden = db.scalar(select(t.Tenant))
        db.add(t.Member(tenant_id=garden.id, user_id=second.id,
                               role="member"))
        db.commit()
        owner_row = db.scalar(select(t.Member).where(
            t.Member.role == "owner"))
        owner_id = owner_row.id

    resp = owner.post(f"/admin/members/{owner_id}/remove", follow_redirects=False,
                      data={"_csrf": session_csrf(session_factory),
                            "delete_tenant": "1"})

    # Even ticked: the offer is for an EMPTY garden, not a populated one.
    assert "needs+an+owner" in resp.headers["location"]
    with session_factory() as db:
        assert db.scalar(select(t.Tenant)) is not None


def test_a_member_who_is_not_the_last_is_removed_normally(owner, session_factory):
    with session_factory() as db:
        second = fac.make_user(db, "second@example.test")
        garden = db.scalar(select(t.Tenant))
        db.add(t.Member(tenant_id=garden.id, user_id=second.id,
                               role="member"))
        db.commit()
        their_id = db.scalar(select(t.Member).where(
            t.Member.role == "member")).id

    owner.post(f"/admin/members/{their_id}/remove", follow_redirects=False,
               data={"_csrf": session_csrf(session_factory)})

    assert len(_members(owner, session_factory)) == 1


# --------------------------------------------------------------------------- #
# The deletion it offers instead
# --------------------------------------------------------------------------- #

def test_saying_delete_removes_the_garden_and_everything_in_it(
    owner, session_factory
):
    with session_factory() as db:
        member_id = db.scalar(select(t.Member)).id
        tenancy.bind_unchecked(db, db.scalar(select(t.Tenant)).id)
        db.add(Bed(name="Tomatoes"))
        db.commit()
    with tenancy.unscoped_session(session_factory) as session:
        assert session.scalar(select(Bed)) is not None

    owner.post(f"/admin/members/{member_id}/remove", follow_redirects=False,
               data={"_csrf": session_csrf(session_factory),
                     "delete_tenant": "1"})

    with session_factory() as db:
        assert db.scalar(select(t.Tenant)) is None
        assert db.scalar(select(t.Member)) is None
    # Beds are garden-scoped, so reading them needs a session that says
    # so. The cascade is the whole reason this is one action: a garden row
    # left behind with its beds would be unreachable by anyone.
    with tenancy.unscoped_session(session_factory) as session:
        assert session.scalar(select(Bed)) is None


def test_the_account_survives_the_garden(owner, session_factory):
    """Deleting a garden is not deleting a person. They keep their account,
    their password and any other garden they are in."""
    with session_factory() as db:
        member_id = db.scalar(select(t.Member)).id

    owner.post(f"/admin/members/{member_id}/remove", follow_redirects=False,
               data={"_csrf": session_csrf(session_factory),
                     "delete_tenant": "1"})

    with session_factory() as db:
        assert db.scalar(select(t.User)) is not None


def test_they_are_not_left_pointing_at_a_garden_that_is_gone(
    owner, session_factory
):
    """Deleting the garden you are looking at must land you somewhere real.

    Nothing in the delete does that: `load_auth` falls back when the session's
    active garden is not one of your memberships — the same path as being
    removed from one. This is here because that is load-bearing and lives a
    long way from the button.
    """
    with session_factory() as db:
        keep = fac.make_garden(db, "Still here", owner=db.scalar(select(t.User)))
        db.commit()
        keep_id = keep.id
        gone = db.scalar(select(t.Member).where(
            t.Member.tenant_id != keep_id))

    owner.post(f"/admin/members/{gone.id}/remove", follow_redirects=False,
               data={"_csrf": session_csrf(session_factory),
                     "delete_tenant": "1"})

    assert owner.get("/", headers=HTML, follow_redirects=False).status_code == 200


def test_only_an_owner_can_delete(client, session_factory):
    make_login(client, session_factory, email="member@example.test", admin=False)
    with session_factory() as db:
        row = db.scalar(select(t.Member))
        row.role = "member"
        db.commit()
        member_id = row.id

    resp = client.post(f"/admin/members/{member_id}/remove", follow_redirects=False,
                       data={"_csrf": session_csrf(session_factory),
                             "delete_tenant": "1"})

    assert resp.status_code == 403
    with session_factory() as db:
        assert db.scalar(select(t.Tenant)) is not None


# --------------------------------------------------------------------------- #
# What the page offers
# --------------------------------------------------------------------------- #

def test_the_offer_appears_only_for_the_last_member(owner, session_factory):
    """A tickbox that deletes a garden must not be on the row of somebody
    who simply has colleagues."""
    page = owner.get("/admin", headers=HTML).text
    assert 'data-last="1"' in page

    with session_factory() as db:
        second = fac.make_user(db, "second@example.test")
        db.add(t.Member(tenant_id=db.scalar(select(t.Tenant)).id,
                               user_id=second.id, role="member"))
        db.commit()

    assert 'data-last="1"' not in owner.get("/admin", headers=HTML).text
