"""What an API key reaches. It is its creator's, and can do no more than they can
now: they saw the raw key when it was made, so one that outlived their access
would be their access, kept (stocktake decisions.md #128)."""

from __future__ import annotations

import pytest
from demo.models import Bed
from factories import add_member, make_garden, make_user, reading
from fastapi.testclient import TestClient
from sqlalchemy import select

from appcore.shell.tables import t
from appcore.shell.testing import make_key

BEDS = "/api/v1/beds"
NEW = {"name": "north", "metres": "2.5"}


@pytest.fixture
def key(shell, session_factory):
    """`key(user_id, tenant_id, …)` is a program holding that key."""
    def holding(user_id, *tenants, scopes="read,write", header="authorization") -> TestClient:
        with session_factory() as db:
            raw = make_key(db, db.get(t.User, user_id),
                           *(db.get(t.Tenant, one) for one in tenants), scopes=scopes)
            db.commit()
        value = f"Bearer {raw}" if header == "authorization" else raw
        return TestClient(shell.app, headers={header: value}, follow_redirects=False)
    return holding


@pytest.fixture
def two(session_factory, people):
    """The shared garden and a second, both the owner's."""
    with session_factory() as db:
        second = make_garden(db, "Second", owner=db.get(t.User, people.owner)).id
        db.commit()
    return people.tenant, second


@pytest.fixture
def change(session_factory):
    """Somebody's role in a garden, or None to remove them."""
    def role(tenant_id, user_id, to) -> None:
        with session_factory() as db:
            member = db.scalar(select(t.Member).where(
                t.Member.tenant_id == tenant_id, t.Member.user_id == user_id))
            if to is None:
                db.delete(member)
            else:
                member.role = to
            db.commit()
    return role


# --------------------------------------------------------------------------- #
# Whether there is a key at all
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("headers", [{}, {"authorization": "Bearer dmo_deadbeef_not-a-key"},
                                     {"authorization": "Basic x"}, {"x-api-key": "nope"}])
def test_no_key_is_401_and_not_a_sign_in_page(client, headers):
    """A redirect would hand a program a page of HTML."""
    answer = client.get(BEDS, headers=headers, follow_redirects=False)
    assert answer.status_code == 401
    assert answer.headers["content-type"] == "application/json"


def test_a_key_opens_what_it_was_made_for(key, people):
    for header in ("authorization", "x-api-key"):
        assert key(people.owner, people.tenant, header=header).get(BEDS).json() == {"beds": []}


def test_a_revoked_key_stops_working(key, people, session_factory, shell):
    program = key(people.owner, people.tenant)
    with session_factory() as db:
        one = db.scalar(select(t.ApiKey))
        one.revoked_at = one.created_at
        db.commit()
    assert program.get(BEDS).status_code == 401


def test_using_a_key_records_when(key, people, session_factory):
    key(people.owner, people.tenant).get(BEDS)
    with session_factory() as db:
        assert db.scalar(select(t.ApiKey)).last_used_at is not None


# --------------------------------------------------------------------------- #
# No more than its creator can do now
# --------------------------------------------------------------------------- #

def test_it_stops_with_its_creators_account_and_comes_back_with_it(key, people, session_factory):
    program = key(people.member, people.tenant)
    for active, expected in ((False, 401), (True, 200)):
        with session_factory() as db:
            db.get(t.User, people.member).is_active = active
            db.commit()
        answer = program.get(BEDS)
        assert answer.status_code == expected
    with session_factory() as db:
        db.get(t.User, people.member).is_active = False
        db.commit()
    assert "no longer has an active account" in program.get(BEDS).json()["detail"]
    assert program.get("/api/v1/gardens").status_code == 401


def test_it_stops_when_its_creator_leaves_and_nobody_elses_does(key, people, change):
    """403 rather than 401: the key is fine, and still opens whatever else its
    creator belongs to."""
    theirs, mine = key(people.member, people.tenant), key(people.owner, people.tenant)
    change(people.tenant, people.member, None)

    refused = theirs.get(BEDS)
    assert refused.status_code == 403
    assert "no longer has access" in refused.json()["detail"]
    assert mine.get(BEDS).status_code == 200


def test_it_only_reads_once_its_creator_cannot_write(key, people, change):
    program = key(people.owner, people.tenant)
    change(people.tenant, people.owner, "member")
    assert program.post(BEDS, json=NEW).status_code == 200, "a member still writes"

    change(people.tenant, people.owner, "viewer")
    refused = program.post(BEDS, json=NEW)
    assert refused.status_code == 403
    assert "can no longer write" in refused.json()["detail"]
    assert program.get(BEDS).json() == {"beds": ["north"]}


def test_a_key_nobody_vouches_for_is_refused(key, people, session_factory):
    """`created_by` is emptied when the account is deleted."""
    program = key(people.owner, people.tenant)
    with session_factory() as db:
        db.scalar(select(t.ApiKey)).created_by = None
        db.commit()
    assert program.get(BEDS).status_code == 401


def test_a_key_made_to_read_does_not_write(key, people, session_factory):
    assert key(people.owner, people.tenant, scopes="read").post(BEDS, json=NEW).status_code == 403
    with reading(session_factory) as db:
        assert db.scalars(select(Bed)).all() == []


# --------------------------------------------------------------------------- #
# Which garden
# --------------------------------------------------------------------------- #

def test_a_key_to_two_gardens_must_say_which(key, people, two, session_factory):
    first, second = two
    program = key(people.owner, first, second)

    unsaid = program.get(BEDS)
    assert unsaid.status_code == 400
    assert "?garden=" in unsaid.json()["detail"]
    assert program.post(BEDS, json=NEW).status_code == 400

    assert program.post(f"{BEDS}?garden={second}", json=NEW).status_code == 200
    assert program.get(f"{BEDS}?garden={first}").json() == {"beds": []}
    assert program.get(f"{BEDS}?garden={second}").json() == {"beds": ["north"]}


@pytest.mark.parametrize("asked", ["stranger's", "nope", "-1", "²", "9" * 5000],
                         ids=["a stranger's", "nope", "-1", "superscript two", "5000 digits"])
def test_a_garden_the_key_was_not_given_is_a_404(key, people, asked):
    """A real one belonging to somebody else answers as a made-up one does, so a
    key cannot be used to learn which exist. "²" is a digit to `isdigit()` and
    not to `int()`."""
    given = people.elsewhere if asked == "stranger's" else asked
    assert key(people.owner, people.tenant).get(f"{BEDS}?garden={given}").status_code == 404


def test_losing_one_garden_leaves_the_others(key, people, two, change):
    first, second = two
    program = key(people.owner, first, second)
    change(second, people.owner, None)
    assert program.get(f"{BEDS}?garden={second}").status_code == 403
    assert program.get(f"{BEDS}?garden={first}").status_code == 200


def test_the_list_says_what_the_key_reaches_now(key, people, two, change, session_factory):
    """How a program learns the ids: without the ones lost, and saying which can
    only be read."""
    first, second = two
    with session_factory() as db:
        viewing = make_garden(db, "Viewing", owner=make_user(db, "other@example.test"))
        add_member(db, viewing, db.get(t.User, people.owner), role="viewer")
        db.commit()
        viewing = viewing.id
    program = key(people.owner, first, second, viewing)
    change(second, people.owner, None)
    assert program.get("/api/v1/gardens").json() == {"gardens": [
        {"id": first, "name": "Shared", "access": "read,write"},
        {"id": viewing, "name": "Viewing", "access": "read"}]}
    only = key(people.owner, first, scopes="read").get("/api/v1/gardens").json()["gardens"]
    assert [one["access"] for one in only] == ["read"]
