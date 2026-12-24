"""The top bar: the places, and the controls that are the same on every page."""

from __future__ import annotations

import re

import pytest
from factories import make_login, session_csrf
from sqlalchemy import select

from appcore.shell import navigation
from appcore.shell.tables import t

HTML = {"accept": "text/html"}


@pytest.fixture
def page(client, session_factory):
    make_login(client, session_factory)
    return lambda path="/": client.get(path, headers=HTML).text


def test_the_bar_carries_the_admin_cog_and_the_account_menu(page):
    text = page()
    assert re.search(r'<a class="iconbtn"[^>]*href="/admin"', text), "no admin cog"
    menu = re.search(r'<div class="panel usermenupanel">(.*?)</details>', text, re.S).group(1)
    for piece in ('action="/switch"', 'href="/profile"', 'action="/logout"'):
        assert piece in menu


def test_the_switcher_is_there_with_only_one_to_choose(page):
    """It says where you are, so it is shown even when there is nothing to switch
    to. The script puts it back when "+ New" is chosen, and needs the id."""
    select_tag = re.search(r'<select name="tenant_id"[^>]*>', page()).group(0)
    assert re.search(r'data-current="\d+"', select_tag)
    assert "onchange" not in select_tag


def test_somebody_who_is_not_an_admin_still_reaches_their_tenants_page(
        client, session_factory):
    make_login(client, session_factory, admin=False)
    assert 'href="/admin"' in client.get("/", headers=HTML).text


def _hide(client, session_factory, *shown):
    return client.post("/profile/appearance", headers=HTML, follow_redirects=False, data={
        "_csrf": session_csrf(session_factory), "theme": "auto", "accent": "blue",
        "nav_style": "both", "nav_show": list(shown)})


def test_an_entry_can_be_hidden_and_shown_again(client, session_factory, page):
    assert _hide(client, session_factory, "home").status_code == 303
    assert 'href="/compost"' not in page()
    # Hidden, not switched off: a bookmark still works.
    assert client.get("/compost", headers=HTML).status_code == 200
    _hide(client, session_factory, "home", "compost")
    assert 'href="/compost"' in page()


def test_the_cog_is_not_one_of_the_entries_on_offer(page):
    offered = re.findall(r'name="nav_show" value="([^"]+)"', page("/profile"))
    assert offered == ["home", "compost"]


def test_something_made_up_is_not_stored(client, session_factory):
    make_login(client, session_factory)
    _hide(client, session_factory, "home", "<script>")
    with session_factory() as db:
        assert db.scalars(select(t.User)).one().nav_hidden == ["compost"]


@pytest.mark.parametrize("where,safe", [
    ("/admin", True), ("/x?y=1", True), ("", False), (None, False),
    ("//evil.test", False), ("/\\evil.test", False), ("https://evil.test", False),
])
def test_a_way_back_never_leaves_this_site(where, safe):
    assert navigation.safe_path(where, "/home") == (where if safe else "/home")
