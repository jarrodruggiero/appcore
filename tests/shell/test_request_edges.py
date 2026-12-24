"""What any request can carry, refused once at the edge rather than per field.

`test_hostile_input.py` walks every route with these and more, but it is
deselected by default. These are the same guarantees in the default run, plus
the one the walker cannot see: an upload is bytes, and must still get through.
"""

from __future__ import annotations

import json

import pytest
from demo.models import Bed
from factories import make_login, session_csrf
from sqlalchemy import select

from appcore.shell import auth
from appcore.shell.tables import ROW_ID_MAX, t
from appcore.shell.tenancy import unscoped_session

HTML = {"accept": "text/html"}
NUL_REFUSED = "Text can't contain a NUL character."


@pytest.fixture
def signed_in(client, session_factory):
    make_login(client, session_factory)
    with session_factory() as s:
        return s.scalars(select(t.Tenant)).one().id


@pytest.mark.parametrize("how", ["form", "json", "query", "path"])
def test_a_nul_is_refused_wherever_it_arrives(client, session_factory, signed_in, how):
    """Postgres refuses text with a NUL even to look something up, so this was
    a 500 wherever one reached a query, and stored junk on SQLite."""
    csrf = {"x-csrf-token": session_csrf(session_factory)}
    if how == "form":
        resp = client.post("/admin/new", data={"name": "a\x00b", **csrf}, headers=HTML)
    elif how == "json":
        resp = client.post("/api/v1/beds", json={"name": "a\x00b"})
    elif how == "query":
        resp = client.get("/admin?error=AC%00ME", headers=HTML)
    else:
        resp = client.get("/beds/AC%00ME", headers=HTML)

    assert resp.status_code == 400
    assert resp.text == NUL_REFUSED


def test_an_upload_may_carry_nul_bytes(client, session_factory, signed_in):
    """A file is bytes, and a PDF is full of NULs: only a form or JSON body is
    read for one, so an upload reaches its route and is judged there."""
    resp = client.post("/beds/import", headers=HTML, follow_redirects=False,
                       data={"_csrf": session_csrf(session_factory)},
                       files={"file": ("beds.txt", b"Tomatoes\0\nBeans\n", "text/plain")})

    assert resp.status_code == 303
    with unscoped_session(session_factory) as s:
        assert sorted(s.scalars(select(Bed.name))) == ["Beans", "Tomatoes"]


def test_a_form_without_one_still_reaches_its_route(client, session_factory, signed_in):
    """The body is read for the check, and the route must still get all of it."""
    resp = client.post("/admin/new", headers=HTML, follow_redirects=False,
                       data={"name": "Second garden",
                             "_csrf": session_csrf(session_factory)})

    assert resp.status_code == 303


@pytest.mark.parametrize("bed_id", [ROW_ID_MAX + 1, 2**63])
def test_an_id_no_row_can_have_is_refused_not_looked_up(
        client, session_factory, signed_in, bed_id):
    """Past ROW_ID_MAX it names nothing, and from 2**63 the lookup itself was a
    500: an OverflowError on SQLite, "integer out of range" on Postgres."""
    resp = client.get(f"/beds/{bed_id}", headers=HTML)

    assert resp.status_code == 422


def test_the_largest_id_a_row_can_have_is_still_looked_up(client, session_factory, signed_in):
    resp = client.get(f"/beds/{ROW_ID_MAX}", headers=HTML)

    assert resp.status_code == 404


def test_a_bare_nan_in_api_json_is_a_422_not_a_500(client, session_factory, signed_in):
    """Python's JSON parser accepts NaN. FastAPI's 422 echoed it back and could
    not encode it, so a request rightly refused became a 500."""
    raw, key_hash, prefix = auth.new_api_key("dmo")
    with session_factory() as s:
        s.add(t.ApiKey(name="writer", key_hash=key_hash, prefix=prefix, scopes="read,write",
                       created_by=s.scalars(select(t.User.id)).one(),
                       tenants=[s.get(t.Tenant, signed_in)]))
        s.commit()

    resp = client.post("/api/v1/beds", content=json.dumps({"name": "Beans", "metres": float("nan")}),
                       headers={"authorization": f"Bearer {raw}",
                                "content-type": "application/json"})

    assert resp.status_code == 422, resp.text
    assert "nan" in resp.text.lower()
