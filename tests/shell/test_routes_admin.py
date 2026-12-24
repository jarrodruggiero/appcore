"""Account, garden, member, key and instrument routes.

Most of these are ordinary forms, but several enforce rules that only exist
because getting them wrong loses something: a garden must keep an owner, an
API key is shown once and never again, and changing your password signs out
every other device. Those are the ones worth reading.
"""

from __future__ import annotations

import re

import factories as fac
import pytest
from demo.main import shell as demo
from demo.settings import DemoSettings
from factories import PASSWORD, make_login, session_csrf
from sqlalchemy import select

from appcore.shell import auth as auth_mod
from appcore.shell import tables
from appcore.shell.tables import t

HTML = {"accept": "text/html"}


def csrf(session_factory) -> str:
    return session_csrf(session_factory)


# --------------------------------------------------------------------------- #
# Password
# --------------------------------------------------------------------------- #

def test_changing_your_password_works_and_keeps_you_signed_in(client, session_factory):
    make_login(client, session_factory)

    resp = client.post("/profile/password",
                       data={"current_password": PASSWORD, "password": "a-longer-new-one",
                             "confirm": "a-longer-new-one", "_csrf": csrf(session_factory)},
                       headers=HTML, follow_redirects=False)

    assert resp.status_code == 303
    assert resp.headers["location"] == "/profile?saved=password"
    # Still signed in: the page you are on should not log you out.
    assert client.get("/", headers=HTML, follow_redirects=False).status_code == 200


def test_changing_your_password_signs_out_every_other_device(client, session_factory):
    """A password change is what you do when you think somebody else has it, so
    every other session has to die — while this one survives."""
    make_login(client, session_factory)
    token = csrf(session_factory)      # ours, before another session exists
    with session_factory() as s:
        user = s.scalars(select(t.User)).one()
        auth_mod.create_session(s, user, DemoSettings())
        s.commit()
    with session_factory() as s:
        assert len(s.scalars(select(t.UserSession)).all()) == 2

    client.post("/profile/password",
                data={"current_password": PASSWORD, "password": "a-longer-new-one",
                      "confirm": "a-longer-new-one", "_csrf": token},
                headers=HTML)

    with session_factory() as s:
        remaining = s.scalars(select(t.UserSession)).all()
    assert len(remaining) == 1          # only the one that made the change


@pytest.mark.parametrize("payload,message", [
    ({"current_password": "wrong-password", "password": "a-longer-new-one",
      "confirm": "a-longer-new-one"}, "Current password is incorrect"),
    ({"current_password": PASSWORD, "password": "a-longer-new-one",
      "confirm": "something-else-entirely"}, "new passwords"),
    ({"current_password": PASSWORD, "password": "short", "confirm": "short"},
     "at least 10"),
])
def test_a_bad_password_change_is_refused_with_a_reason(client, session_factory,
                                                        payload, message):
    make_login(client, session_factory)

    resp = client.post("/profile/password", data={**payload, "_csrf": csrf(session_factory)},
                       headers=HTML)

    assert message in resp.text


def test_a_temporary_password_is_cleared_once_it_is_changed(client, session_factory):
    make_login(client, session_factory, email="fresh@example.test", must_change=True)

    client.post("/profile/password",
                data={"current_password": PASSWORD, "password": "a-longer-new-one",
                      "confirm": "a-longer-new-one", "_csrf": csrf(session_factory)},
                headers=HTML)

    with session_factory() as s:
        assert s.scalars(select(t.User)).one().must_change_password is False
    # …and the forced redirect to /profile is gone.
    assert client.get("/", headers=HTML, follow_redirects=False).status_code == 200


# --------------------------------------------------------------------------- #
# Accounts (admin)
# --------------------------------------------------------------------------- #

def test_deactivating_an_account_signs_it_out_everywhere(client, session_factory):
    make_login(client, session_factory, admin=True)
    token = csrf(session_factory)   # before another session exists
    with session_factory() as s:
        other = fac.make_user(s, "other@example.test")
        settings = DemoSettings()
        auth_mod.create_session(s, other, settings)
        s.commit()
        other_id = other.id

    client.post(f"/admin/accounts/{other_id}/active", data={"_csrf": token},
                headers=HTML)

    with session_factory() as s:
        assert s.get(t.User, other_id).is_active is False
        # A disabled account must not keep a live session lying around.
        assert s.scalars(
            select(t.UserSession).where(t.UserSession.user_id == other_id)).all() == []


def test_you_cannot_deactivate_yourself(client, session_factory):
    """Locking the only admin out of their own instance is not a thing the UI
    should let you do by mis-clicking."""
    make_login(client, session_factory, admin=True)
    with session_factory() as s:
        me = s.scalars(select(t.User)).one().id

    resp = client.post(f"/admin/accounts/{me}/active", data={"_csrf": csrf(session_factory)},
                       headers=HTML)

    assert resp.status_code == 400


def test_toggling_an_unknown_account_is_a_404(client, session_factory):
    make_login(client, session_factory, admin=True)

    assert client.post("/admin/accounts/9999/active", data={"_csrf": csrf(session_factory)},
                       headers=HTML).status_code == 404


def test_a_duplicate_email_is_refused(client, session_factory):
    make_login(client, session_factory, admin=True, email="taken@example.test")

    resp = client.post("/admin/accounts/add",
                       data={"name": "Someone", "email": "taken@example.test",
                             "password": "a-long-enough-one", "_csrf": csrf(session_factory)},
                       headers=HTML)

    assert "already has an account" in resp.text


def test_a_new_account_gets_a_garden_of_its_own(client, session_factory):
    """Everyone starts with somewhere to put their own holdings; sharing is
    opt-in from the other direction."""
    make_login(client, session_factory, admin=True)

    client.post("/admin/accounts/add",
                data={"name": "New Person", "email": "new@example.test",
                      "password": "a-long-enough-one", "_csrf": csrf(session_factory)},
                headers=HTML)

    with session_factory() as s:
        new_user = s.scalars(select(t.User).where(t.User.email == "new@example.test")).one()
        memberships = s.scalars(
            select(t.Member).where(t.Member.user_id == new_user.id)).all()
    assert [m.role for m in memberships] == ["owner"]
    assert new_user.must_change_password is True


def test_resetting_a_password_forces_a_change_and_signs_them_out(client, session_factory):
    make_login(client, session_factory, admin=True)
    token = csrf(session_factory)   # before another session exists
    with session_factory() as s:
        other = fac.make_user(s, "other@example.test")
        settings = DemoSettings()
        auth_mod.create_session(s, other, settings)
        s.commit()
        other_id = other.id

    client.post(f"/admin/accounts/{other_id}/reset",
                data={"password": "a-fresh-temporary-one", "_csrf": token},
                headers=HTML)

    with session_factory() as s:
        assert s.get(t.User, other_id).must_change_password is True
        assert s.scalars(
            select(t.UserSession).where(t.UserSession.user_id == other_id)).all() == []


def test_a_short_reset_password_is_refused(client, session_factory):
    make_login(client, session_factory, admin=True)
    with session_factory() as s:
        other = fac.make_user(s, "other@example.test")
        s.commit()
        other_id = other.id

    assert client.post(f"/admin/accounts/{other_id}/reset",
                       data={"password": "short", "_csrf": csrf(session_factory)},
                       headers=HTML).status_code == 400


# --------------------------------------------------------------------------- #
# Gardens
# --------------------------------------------------------------------------- #

def test_creating_a_garden_makes_you_its_owner_and_switches_to_it(client,
                                                                    session_factory):
    make_login(client, session_factory)

    resp = client.post("/admin/new", data={"name": "Family garden",
                                               "_csrf": csrf(session_factory)},
                       headers=HTML, follow_redirects=False)

    assert resp.status_code == 303
    with session_factory() as s:
        created = s.scalars(select(t.Tenant).where(t.Tenant.name == "Family garden")).one()
        member = s.scalars(select(t.Member).where(
            t.Member.tenant_id == created.id)).one()
        assert member.role == "owner"
        # The session moved to it, or you would create a garden and not be in it.
        assert s.scalars(select(t.UserSession).order_by(
            t.UserSession.id.desc())).first().active_tenant_id == created.id


def test_a_garden_needs_a_name(client, session_factory):
    make_login(client, session_factory)

    assert client.post("/admin/new", data={"name": "   ", "_csrf": csrf(session_factory)},
                       headers=HTML).status_code == 400


def test_switching_to_a_garden_you_are_not_in_is_refused(client, session_factory):
    """The id comes from a form, so it is checked against your own memberships —
    a forged value must not move your session into somebody else's holdings."""
    make_login(client, session_factory)
    with session_factory() as s:
        stranger = fac.make_user(s, "stranger@example.test")
        theirs = fac.make_garden(s, "Not yours", owner=stranger)
        s.commit()
        theirs_id = theirs.id

    resp = client.post("/switch",
                       data={"tenant_id": str(theirs_id), "_csrf": csrf(session_factory)},
                       headers=HTML)

    assert resp.status_code == 403


def test_switching_to_one_of_your_own_works(client, session_factory):
    make_login(client, session_factory)
    client.post("/admin/new", data={"name": "Second", "_csrf": csrf(session_factory)},
                headers=HTML)
    with session_factory() as s:
        first = s.scalars(select(t.Tenant).order_by(t.Tenant.id)).first().id

    resp = client.post("/switch",
                       data={"tenant_id": str(first), "_csrf": csrf(session_factory)},
                       headers=HTML, follow_redirects=False)

    assert resp.status_code == 303
    with session_factory() as s:
        assert s.scalars(select(t.UserSession).order_by(
            t.UserSession.id.desc())).first().active_tenant_id == first


# --------------------------------------------------------------------------- #
# Members
# --------------------------------------------------------------------------- #

def add_stranger(session_factory, email="friend@example.test") -> int:
    with session_factory() as s:
        user = fac.make_user(s, email)
        s.commit()
        return user.id


def test_a_member_can_be_added_and_given_a_role(client, session_factory):
    make_login(client, session_factory)
    friend = add_stranger(session_factory)

    client.post("/admin/members/add", data={"user_id": str(friend), "role": "viewer",
                                      "_csrf": csrf(session_factory)}, headers=HTML)

    with session_factory() as s:
        member = s.scalars(select(t.Member).where(
            t.Member.user_id == friend)).one()
        assert member.role == "viewer"


def test_an_unknown_role_is_refused(client, session_factory):
    make_login(client, session_factory)
    friend = add_stranger(session_factory)

    assert client.post("/admin/members/add",
                       data={"user_id": str(friend), "role": "superuser",
                             "_csrf": csrf(session_factory)}, headers=HTML).status_code == 400


def test_adding_an_unknown_account_is_a_404(client, session_factory):
    make_login(client, session_factory)

    assert client.post("/admin/members/add", data={"user_id": "9999", "role": "member",
                                             "_csrf": csrf(session_factory)},
                       headers=HTML).status_code == 404


def test_adding_the_same_person_twice_says_so(client, session_factory):
    make_login(client, session_factory)
    friend = add_stranger(session_factory)
    data = {"user_id": str(friend), "role": "member", "_csrf": csrf(session_factory)}
    client.post("/admin/members/add", data=data, headers=HTML)

    resp = client.post("/admin/members/add", data=data, headers=HTML, follow_redirects=False)

    assert "Already+a+member" in resp.headers["location"]


def test_a_members_role_can_be_changed(client, session_factory):
    make_login(client, session_factory)
    friend = add_stranger(session_factory)
    client.post("/admin/members/add", data={"user_id": str(friend), "role": "viewer",
                                      "_csrf": csrf(session_factory)}, headers=HTML)
    with session_factory() as s:
        member_id = s.scalars(select(t.Member).where(
            t.Member.user_id == friend)).one().id

    client.post(f"/admin/members/{member_id}/role", data={"role": "member",
                                                    "_csrf": csrf(session_factory)},
                headers=HTML)

    with session_factory() as s:
        assert s.get(t.Member, member_id).role == "member"


def test_a_role_changes_only_when_its_button_is_pressed(client, session_factory):
    """The select submitted on change: an arrow key moving through it changed
    somebody's rights at the first press, and without scripting there was no
    way to submit it at all."""
    make_login(client, session_factory)
    friend = add_stranger(session_factory)
    client.post("/admin/members/add", data={"user_id": str(friend), "role": "viewer",
                                      "_csrf": csrf(session_factory)}, headers=HTML)

    page = client.get("/admin", headers=HTML).text

    forms = re.findall(r'<form method="post" action="/admin/members/\d+/role".*?</form>', page, re.S)
    assert forms
    for form in forms:
        assert "onchange" not in form
        assert re.search(r'<select name="role" aria-label="Role for [^"]+">', form)
        assert re.search(r'<button type="submit" class="secondary small">Change</button>', form)


def test_you_cannot_demote_yourself_out_of_ownership(client, session_factory):
    """Demoting the only owner would orphan the garden — nobody left who
    could add members or issue keys."""
    make_login(client, session_factory)
    with session_factory() as s:
        mine = s.scalars(select(t.Member)).one().id

    resp = client.post(f"/admin/members/{mine}/role", data={"role": "viewer",
                                                      "_csrf": csrf(session_factory)},
                       headers=HTML, follow_redirects=False)

    assert "Hand+ownership+over+first" in resp.headers["location"]


def test_the_last_owner_cannot_be_removed(client, session_factory):
    make_login(client, session_factory)
    with session_factory() as s:
        mine = s.scalars(select(t.Member)).one().id

    resp = client.post(f"/admin/members/{mine}/remove", data={"_csrf": csrf(session_factory)},
                       headers=HTML, follow_redirects=False)

    assert "needs+an+owner" in resp.headers["location"]


def test_a_member_can_be_removed(client, session_factory):
    make_login(client, session_factory)
    friend = add_stranger(session_factory)
    client.post("/admin/members/add", data={"user_id": str(friend), "role": "member",
                                      "_csrf": csrf(session_factory)}, headers=HTML)
    with session_factory() as s:
        member_id = s.scalars(select(t.Member).where(
            t.Member.user_id == friend)).one().id

    client.post(f"/admin/members/{member_id}/remove", data={"_csrf": csrf(session_factory)},
                headers=HTML)

    with session_factory() as s:
        assert s.get(t.Member, member_id) is None


def test_a_member_of_another_garden_cannot_be_touched(client, session_factory):
    make_login(client, session_factory)
    with session_factory() as s:
        stranger = fac.make_user(s, "stranger@example.test")
        theirs = fac.make_garden(s, "Theirs", owner=stranger)
        s.commit()
        their_membership = s.scalars(select(t.Member).where(
            t.Member.tenant_id == theirs.id)).one().id

    assert client.post(f"/admin/members/{their_membership}/remove",
                       data={"_csrf": csrf(session_factory)},
                       headers=HTML).status_code == 404


def test_the_log_consoles_first_look_starts_at_the_first_line(client, session_factory,
                                                              monkeypatch):
    """The page asks for "after" only once it has lines; its first request
    gets the recent window, not everything after line one."""
    import collections
    import logging

    from appcore.shell import logbuffer

    make_login(client, session_factory)
    monkeypatch.setattr(logbuffer, "_lines", collections.deque(maxlen=logbuffer.CAPACITY))
    monkeypatch.setattr(logbuffer, "_next_seq", 0)
    logging.getLogger("app.test").warning("the first line")

    lines = client.get("/admin/logs.json").json()["lines"]

    assert [(line["seq"], line["message"]) for line in lines][:1] == [(1, "the first line")]


# Role naming: `user.is_admin` and `member.role == "owner"` are different
# powers that both sound like "admin", so the label names the scope —
# stocktake decisions.md #34.

def test_the_garden_role_reads_as_garden_admin(client, session_factory):

    assert demo.words.role_labels["owner"] == "Garden admin"
    assert demo.words.role_labels["viewer"] == "Viewer"


def test_every_stored_role_has_a_label_and_a_blurb():
    """A role with no label renders as blank in the dropdown, which is a role
    nobody can knowingly pick."""

    for role in tables.MEMBER_ROLES:
        assert demo.words.role_labels.get(role), f"{role} has no label"
        assert demo.words.role_blurbs.get(role), f"{role} has no description"


def test_the_members_page_says_what_each_role_can_do(client, session_factory):
    """The labels alone don't say what a viewer can't do; the line under the
    people table does, for each role."""
    import html
    import re


    make_login(client, session_factory)
    page = html.unescape(client.get("/admin", headers=HTML).text)

    for role in tables.MEMBER_ROLES:
        said = rf"<strong>{re.escape(demo.words.role_labels[role])}</strong>\s*{re.escape(demo.words.role_blurbs[role])}"
        assert re.search(said, page), role


def test_the_two_admin_labels_are_not_the_same_words(client, session_factory):
    """The point of the exercise: if these ever collapse to the same string,
    the distinction is invisible again."""

    assert demo.words.role_labels["owner"] != "Site admin"
    assert "Garden" in demo.words.role_labels["owner"]


def test_the_stored_values_are_untouched():
    """Only the presentation changed. Renaming the values is a data migration
    and rides into the migration squash, where it is free."""

    assert tables.MEMBER_ROLES == ("owner", "member", "viewer")


# --------------------------------------------------------------------------- #
# What only an instance admin may do, and that what they do takes effect
# --------------------------------------------------------------------------- #
# A mutation run removed `_require_admin` from adding, deactivating and
# resetting accounts and from saving settings, and nothing failed: every test
# of those routes signed in as an admin. It also removed the line that stores
# a new password, from both the change and the reset: the tests checked the
# redirect and the sign-outs, never that the new password works.

def _accounts(session_factory) -> list:
    with session_factory() as s:
        return sorted((u.email, u.is_active, u.is_admin, u.password_hash, u.must_change_password)
                      for u in s.scalars(select(t.User)))


@pytest.mark.parametrize("method, path, data", [
    ("get", "/admin/accounts", None),
    ("get", "/admin/accounts", None),
    ("post", "/admin/accounts/add", {"name": "New", "email": "new@example.test",
                            "password": "a-long-enough-one"}),
    ("post", "/admin/accounts/{other}/active", {}),
    ("post", "/admin/accounts/{other}/reset", {"password": "a-long-enough-one"}),
    ("post", "/admin/settings", {"timezone": "UTC"}),
])
def test_a_non_admin_cannot_manage_accounts_or_settings(client, session_factory, tmp_path,
                                                        monkeypatch, method, path, data):
    from appcore.shell import configfile

    conf = tmp_path / "config.yaml"
    conf.write_text("timezone: Australia/Melbourne\n", encoding="utf-8")
    monkeypatch.setattr(configfile, "CONFIG_FILE", str(conf))
    make_login(client, session_factory, admin=False)
    token = csrf(session_factory)
    with session_factory() as s:
        other_id = fac.make_user(s, "other@example.test").id
        s.commit()
    before = _accounts(session_factory)
    url = path.format(other=other_id)

    resp = (client.get(url, headers=HTML) if method == "get" else
            client.post(url, data={"_csrf": token, **data}, headers=HTML,
                        follow_redirects=False))

    assert resp.status_code == 403
    assert _accounts(session_factory) == before
    assert conf.read_text(encoding="utf-8") == "timezone: Australia/Melbourne\n"


def _signs_in(client, email: str, password: str) -> bool:
    from factories import pre_auth_csrf

    resp = client.post("/login", data={"email": email, "password": password,
                                       "_csrf": pre_auth_csrf(client)},
                       headers=HTML, follow_redirects=False)
    return resp.status_code == 303 and "error" not in resp.headers.get("location", "")


def test_a_changed_password_is_the_one_that_works(client, session_factory):
    from fastapi.testclient import TestClient

    make_login(client, session_factory)
    client.post("/profile/password",
                data={"current_password": PASSWORD, "password": "a-longer-new-one",
                      "confirm": "a-longer-new-one", "_csrf": csrf(session_factory)},
                headers=HTML, follow_redirects=False)

    fresh = TestClient(client.app)
    assert not _signs_in(fresh, "user@example.test", PASSWORD)
    assert _signs_in(fresh, "user@example.test", "a-longer-new-one")


def test_a_reset_password_is_the_one_that_works(client, session_factory):
    from fastapi.testclient import TestClient

    make_login(client, session_factory, admin=True)
    token = csrf(session_factory)
    with session_factory() as s:
        other_id = fac.make_user(s, "other@example.test",
                                 password_hash=auth_mod.hash_password(PASSWORD)).id
        s.commit()

    client.post(f"/admin/accounts/{other_id}/reset",
                data={"password": "a-fresh-temporary-one", "_csrf": token}, headers=HTML)

    fresh = TestClient(client.app)
    assert not _signs_in(fresh, "other@example.test", PASSWORD)
    assert _signs_in(fresh, "other@example.test", "a-fresh-temporary-one")


def test_a_new_account_has_recovery_codes_waiting(client, session_factory):
    from appcore.shell import twofactor

    make_login(client, session_factory, admin=True)
    client.post("/admin/accounts/add", data={"name": "New", "email": "new@example.test",
                                    "password": "a-long-enough-one",
                                    "_csrf": csrf(session_factory)}, headers=HTML)

    with session_factory() as s:
        new = s.scalar(select(t.User).where(t.User.email == "new@example.test"))
        assert twofactor.has_recovery_codes(s, new)


# --------------------------------------------------------------------------- #
# What only an owner may do in a garden, and what each page reaches
# --------------------------------------------------------------------------- #
# Removing the owner check from adding members, changing a role and
# withdrawing an invitation failed nothing, nor did removing the admin check
# from the server log and from garden settings: no test signed in as a
# plain member. Nor did dropping the garden filter from the members list,
# from the last-owner count, or from a new API key's gardens: no test had a
# second garden for them to reach.

def _as_plain_member(client, session_factory) -> dict:
    """Signed in as a member (not an owner, not an admin) of a garden owned
    by someone else, with another member and a live invitation in it."""
    from appcore.shell import invites

    make_login(client, session_factory, admin=False)
    with session_factory() as s:
        me = s.scalar(select(t.User).where(t.User.email == "user@example.test"))
        boss = fac.make_user(s, "boss@example.test")
        shared = fac.make_garden(s, "Shared", owner=boss)
        mine = fac.add_member(s, shared, me, role="member")
        other = fac.add_member(s, shared, fac.make_user(s, "other@example.test"), role="viewer")
        outsider = fac.make_user(s, "outsider@example.test")
        invite_raw = invites.create(s, tenant_id=shared.id, role="member",
                                    created_by=boss.id)
        invite_id = s.scalar(select(t.Invite.id))
        s.commit()
        ids = {"shared": shared.id, "mine": mine.id, "other": other.id,
               "outsider": outsider.id, "invite": invite_id, "raw": invite_raw}
    client.post("/switch", data={"tenant_id": str(ids["shared"]),
                                           "_csrf": csrf(session_factory)}, headers=HTML)
    return ids


def _memberships(session_factory) -> list:
    with session_factory() as s:
        return sorted((m.tenant_id, m.user_id, m.role) for m in s.scalars(select(t.Member)))


@pytest.mark.parametrize("path, data", [
    ("/admin/members/add", {"user_id": "{outsider}", "role": "owner"}),
    ("/admin/members/{mine}/role", {"role": "owner"}),
    ("/admin/members/{other}/role", {"role": "owner"}),
    ("/admin/members/{other}/remove", {}),
    ("/admin/invite/{invite}/revoke", {}),
])
def test_a_plain_member_cannot_manage_the_members(client, session_factory, path, data):
    ids = _as_plain_member(client, session_factory)
    before = _memberships(session_factory)

    resp = client.post(path.format(**ids), headers=HTML, follow_redirects=False,
                       data={"_csrf": csrf(session_factory),
                             **{k: v.format(**ids) for k, v in data.items()}})

    assert resp.status_code == 403
    assert _memberships(session_factory) == before
    with session_factory() as s:
        assert s.get(t.Invite, ids["invite"]).revoked_at is None


def test_the_server_log_is_for_admins_and_garden_settings_for_owners(
        client, session_factory):
    ids = _as_plain_member(client, session_factory)

    assert client.get("/admin/logs.json").status_code == 403
    resp = client.post("/admin", headers=HTML, follow_redirects=False,
                       data={"name": "Renamed", "_csrf": csrf(session_factory)})
    assert resp.status_code == 403
    with session_factory() as s:
        assert s.get(t.Tenant, ids["shared"]).name == "Shared"


def test_an_owner_who_is_no_site_admin_runs_their_own_garden(client, session_factory):
    """Garden settings are the owner's, as its people are (decisions.md
    #34): somebody running their own garden needed a site admin to rename
    it."""
    make_login(client, session_factory, admin=False)

    assert 'action="/admin"' in client.get("/admin", headers=HTML).text
    resp = client.post("/admin", headers=HTML, follow_redirects=False,
                       data={"name": "Mine now", "_csrf": csrf(session_factory)})

    assert resp.status_code == 303
    with session_factory() as s:
        assert s.scalar(select(t.Tenant.name).where(t.Tenant.name != "Shared")) == "Mine now"


def test_a_site_admin_who_only_views_a_garden_cannot_change_it(client, session_factory):
    """The other side: being a site admin is about accounts, and gives nothing
    in somebody else's garden beyond the role there."""
    make_login(client, session_factory, admin=True)
    with session_factory() as s:
        me = s.scalar(select(t.User).where(t.User.email == "user@example.test"))
        theirs = fac.make_garden(s, "Theirs", owner=fac.make_user(s, "boss@example.test"))
        fac.add_member(s, theirs, me, role="viewer")
        s.commit()
        theirs_id = theirs.id
    client.post("/switch", data={"tenant_id": str(theirs_id),
                                           "_csrf": csrf(session_factory)}, headers=HTML)

    assert 'action="/admin"' not in client.get("/admin", headers=HTML).text
    resp = client.post("/admin", headers=HTML, follow_redirects=False,
                       data={"name": "Renamed", "_csrf": csrf(session_factory)})

    assert resp.status_code == 403
    with session_factory() as s:
        assert s.get(t.Tenant, theirs_id).name == "Theirs"


def test_the_members_page_lists_this_gardens_people(client, session_factory):
    make_login(client, session_factory)
    with session_factory() as s:
        stranger = fac.make_user(s, "stranger@example.test", name="Stranger Danger")
        fac.make_garden(s, "Theirs", owner=stranger)
        s.commit()

    page = client.get("/admin", headers=HTML).text
    # The People table, not the first table on the page (the brokerage fees),
    # nor the add-someone picker, which lists every account on purpose.
    people = page.split("<h2>People</h2>", 1)[1].split("</table>", 1)[0]

    assert "user@example.test" in people, "the premise: this is the members table"
    assert "stranger@example.test" not in people


def test_the_last_owner_is_counted_in_this_garden_only(client, session_factory):
    """My garden has one owner, me, and a second member; another garden
    has its own owner. I cannot leave mine ownerless."""
    make_login(client, session_factory)
    with session_factory() as s:
        mine = s.scalar(select(t.Member).where(t.Member.role == "owner"))
        friend = fac.make_user(s, "friend@example.test")
        fac.add_member(s, s.get(t.Tenant, mine.tenant_id), friend, role="member")
        fac.make_garden(s, "Theirs", owner=fac.make_user(s, "stranger@example.test"))
        s.commit()
        my_membership = mine.id

    resp = client.post(f"/admin/members/{my_membership}/remove", headers=HTML,
                       follow_redirects=False, data={"_csrf": csrf(session_factory)})

    assert "error=A+garden+needs+an+owner" in resp.headers["location"]
    with session_factory() as s:
        assert s.get(t.Member, my_membership) is not None


def test_a_new_key_reaches_only_the_gardens_chosen(client, session_factory):

    make_login(client, session_factory)
    with session_factory() as s:
        me = s.scalar(select(t.User))
        mine = s.scalar(select(t.Tenant))
        second = fac.make_garden(s, "Second", owner=me)
        fac.make_garden(s, "Theirs", owner=fac.make_user(s, "stranger@example.test"))
        s.commit()
        chosen = mine.id

    client.post("/keys/new", headers=HTML, data={
        "name": "one garden", "scopes": "read", "tenants": [str(chosen)],
        "_csrf": csrf(session_factory)})

    with session_factory() as s:
        key = s.scalar(select(t.ApiKey))
        assert [p.id for p in key.tenants] == [chosen]
        assert second.id != chosen
