"""API keys on the profile page: yours, reaching gardens you choose.

A key belongs to the person who made it (stocktake decisions.md #128). It reaches the
gardens picked from their own when it was made, and never does more in one
than they can do there now — what the API does about that is test_api.py; this
is the page and the two routes behind it.
"""

from __future__ import annotations

import re

import factories as fac
from factories import PASSWORD, make_login, pre_auth_csrf, session_csrf
from sqlalchemy import select

from appcore.shell import auth as auth_mod
from appcore.shell.tables import t

HTML = {"accept": "text/html"}


def _mine(session_factory) -> tuple[int, int]:
    """The signed-in user's id and their garden's."""
    with session_factory() as s:
        user = s.scalars(select(t.User)).first()
        garden = s.scalars(select(t.Tenant)).first()
        return user.id, garden.id


def _issue(client, session_factory, gardens: list[int], *, scopes="read",
           name="Budget app"):
    return client.post("/keys/new", data={"name": name, "scopes": scopes,
                                          "tenants": [str(p) for p in gardens],
                                          "_csrf": session_csrf(session_factory)},
                       headers=HTML, follow_redirects=False)


def test_a_key_is_shown_once_in_the_page_and_only_its_hash_is_kept(client, session_factory):
    """In the response itself. It used to come back in a redirect's query
    string, which put a live key in browser history and the proxy's log."""
    make_login(client, session_factory)
    _user_id, tenant_id = _mine(session_factory)

    resp = _issue(client, session_factory, [tenant_id])

    assert resp.status_code == 200 and "location" not in resp.headers
    raw = re.search(r'<code class="reveal">(dmo_[^<]+)</code>', resp.text).group(1)
    with session_factory() as s:
        stored = s.scalars(select(t.ApiKey)).one()
        assert stored.key_hash == auth_mod.hash_token(raw)
        assert raw not in stored.key_hash          # the value itself is not kept
        assert stored.prefix in raw                # …but it stays identifiable
    assert raw not in client.get("/profile", headers=HTML).text, "shown twice"


def test_a_key_can_reach_several_of_your_gardens(client, session_factory):
    make_login(client, session_factory)
    user_id, first = _mine(session_factory)
    with session_factory() as s:
        second = fac.make_garden(s, "Second", owner=s.get(t.User, user_id)).id
        s.commit()

    _issue(client, session_factory, [first, second])

    with session_factory() as s:
        key = s.scalars(select(t.ApiKey)).one()
        assert sorted(p.id for p in key.tenants) == sorted([first, second])
        assert key.created_by == user_id


def test_a_key_cannot_reach_a_garden_you_do_not_belong_to(client, session_factory):
    make_login(client, session_factory)
    _user_id, mine = _mine(session_factory)
    with session_factory() as s:
        stranger = fac.make_user(s, "stranger@example.test")
        theirs = fac.make_garden(s, "Theirs", owner=stranger).id
        s.commit()

    resp = _issue(client, session_factory, [mine, theirs])

    assert resp.status_code == 400
    with session_factory() as s:
        assert s.scalars(select(t.ApiKey)).first() is None


def test_a_key_must_reach_something(client, session_factory):
    make_login(client, session_factory)

    resp = _issue(client, session_factory, [])

    assert "Choose at least one garden" in resp.text
    with session_factory() as s:
        assert s.scalars(select(t.ApiKey)).first() is None


def test_an_unknown_scope_is_refused(client, session_factory):
    make_login(client, session_factory)
    _user_id, tenant_id = _mine(session_factory)

    assert _issue(client, session_factory, [tenant_id], scopes="admin").status_code == 400


def test_a_viewer_can_issue_a_key_for_what_they_can_see(client, session_factory):
    """Not an owner's decision any more: the key is the viewer's, and it never
    does more than they can — read what they can already read and export."""
    with session_factory() as s:
        viewer = fac.make_user(s, "viewer@example.test",
                               password_hash=auth_mod.hash_password(PASSWORD))
        garden = fac.make_garden(s, "Shared")
        s.add(t.Member(tenant_id=garden.id, user_id=viewer.id, role="viewer"))
        s.commit()
        tenant_id = garden.id
    client.post("/login", data={"email": "viewer@example.test", "password": PASSWORD,
                                "_csrf": pre_auth_csrf(client)}, headers=HTML)

    assert _issue(client, session_factory, [tenant_id]).status_code == 200
    with session_factory() as s:
        assert s.scalars(select(t.ApiKey)).one().tenants[0].id == tenant_id


def test_your_key_can_be_revoked(client, session_factory):
    make_login(client, session_factory)
    _user_id, tenant_id = _mine(session_factory)
    _issue(client, session_factory, [tenant_id])
    with session_factory() as s:
        key_id = s.scalars(select(t.ApiKey)).one().id

    client.post(f"/keys/{key_id}/revoke", data={"_csrf": session_csrf(session_factory)},
                headers=HTML)

    with session_factory() as s:
        assert s.get(t.ApiKey, key_id).revoked_at is not None


def test_somebody_elses_key_cannot_be_revoked(client, session_factory):
    """Even in a garden you own: their key stops when their access does."""
    make_login(client, session_factory)
    _user_id, tenant_id = _mine(session_factory)
    with session_factory() as s:
        colleague = fac.make_user(s, "colleague@example.test")
        fac.add_member(s, s.get(t.Tenant, tenant_id), colleague, role="member")
        _raw, key_hash, prefix = auth_mod.new_api_key("dmo")
        key = t.ApiKey(name="theirs", key_hash=key_hash, prefix=prefix, scopes="read",
                     created_by=colleague.id, tenants=[s.get(t.Tenant, tenant_id)])
        s.add(key)
        s.commit()
        key_id = key.id

    assert client.post(f"/keys/{key_id}/revoke", data={"_csrf": session_csrf(session_factory)},
                       headers=HTML).status_code == 404
    with session_factory() as s:
        assert s.get(t.ApiKey, key_id).revoked_at is None


def test_the_list_says_where_a_key_no_longer_reaches(client, session_factory):
    """A key follows your access. Left a garden, or became a viewer in it,
    and the key's row says so — otherwise an integration would stop with
    nothing on this page to explain it."""
    make_login(client, session_factory)
    user_id, mine = _mine(session_factory)
    with session_factory() as s:
        me = s.get(t.User, user_id)
        other = fac.make_user(s, "other@example.test")
        left = fac.make_garden(s, "Left", owner=other)
        viewing = fac.make_garden(s, "Viewing", owner=other)
        fac.add_member(s, viewing, me, role="viewer")
        _raw, key_hash, prefix = auth_mod.new_api_key("dmo")
        s.add(t.ApiKey(name="sync", key_hash=key_hash, prefix=prefix, scopes="read,write",
                     created_by=user_id,
                     tenants=[s.get(t.Tenant, mine), left, viewing]))
        s.commit()

    page = client.get("/profile", headers=HTML).text
    row = page[page.index("<td>sync</td>"):].split("</tr>")[0]

    assert re.search(r"Left\s*<span class=\"sub\">— you no longer have access", row)
    assert re.search(r"Viewing\s*<span class=\"sub\">— read only here", row)


def test_the_members_page_no_longer_holds_keys(client, session_factory):
    make_login(client, session_factory)

    page = client.get("/admin", headers=HTML).text

    assert "<h2>API keys</h2>" not in page
    assert 'action="/keys/new"' not in page
