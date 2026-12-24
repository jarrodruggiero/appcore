"""Reading from another app in the suite: connecting, choosing, fetching, and what
the page says when it goes wrong."""

from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from demo.models import Seedling
from factories import reading
from sqlalchemy import select

from appcore import sibling
from appcore.shell import links, tenancy
from appcore.shell.tables import t
from appcore.shell.testing import browser, said

ADDRESS = "http://nursery.example.test:8000"
APPS = "/admin/apps"


class Nursery:
    """The other app, as far as this one can tell: what it answers, and what it
    was asked."""

    def __init__(self):
        self.shops = [{"id": 7, "name": "Greenhouse", "access": "read"}]
        self.seedlings = [{"name": "tomato"}]
        self.asked: list[tuple[str, str]] = []
        self.answers: dict[str, tuple[int, bytes] | Exception] = {}

    def __call__(self, request):
        self.asked.append((request.full_url, request.get_header("Authorization")))
        for path, answer in self.answers.items():
            if path in request.full_url:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        what = "shops" if "/shops" in request.full_url else "seedlings"
        return 200, json.dumps({what: getattr(self, what)}).encode()


@pytest.fixture
def nursery(monkeypatch, shell):
    monkeypatch.setattr(shell.settings.links, "nursery", ADDRESS)
    other = Nursery()
    monkeypatch.setattr(sibling, "_send", other)
    return other


def connect(browser, key="nur_key"):
    return browser.submit(f"{APPS}/nursery/connect", api_key=key)


def the_link(session_factory):
    with reading(session_factory) as db:
        return links.find(db, "nursery")


def links_kept(session_factory) -> list[tuple]:
    """Every garden's, in the order they were made."""
    with tenancy.unscoped_session(session_factory) as db:
        return [(link.id, link.tenant_id, link.key, link.remote_id)
                for link in db.scalars(select(t.Link).order_by(t.Link.id))]


def grown(session_factory, tenant_id=None):
    with reading(session_factory, tenant_id) as db:
        return sorted(one.name for one in db.scalars(select(Seedling)))


# --------------------------------------------------------------------------- #
# Connecting
# --------------------------------------------------------------------------- #

def test_a_key_to_one_thing_connects_and_fetches_in_one_go(nursery, signed_in, session_factory):
    answer = connect(signed_in)

    assert answer.headers["location"] == f"{APPS}?saved=nursery"
    assert nursery.asked == [(f"{ADDRESS}/api/v1/shops", "Bearer nur_key"),
                             (f"{ADDRESS}/api/v1/seedlings?shop=7", "Bearer nur_key")]
    link = the_link(session_factory)
    assert (link.remote_id, link.remote_name, link.problem) == (7, "Greenhouse", None)
    assert link.synced_at is not None
    assert grown(session_factory) == ["tomato"]


def test_an_app_is_told_when_it_last_asked(nursery, signed_in, shell, monkeypatch):
    """So that it can ask for the past once, and not at every fetch."""
    since = []
    asking = replace(shell.siblings["nursery"],
                     fetch=lambda client: since.append(client.since) or [])
    monkeypatch.setitem(shell.siblings, "nursery", asking)
    nursery.shops.append({"id": 9, "name": "Potting shed"})
    connect(signed_in)
    for remote_id in ("7", "7", "9"):
        signed_in.submit(f"{APPS}/nursery/choose", remote_id=remote_id)

    first, again, another = since
    assert first is None and another is None, "nothing of either had been fetched"
    assert again.tzinfo is not None


def test_the_key_is_never_shown_again(nursery, signed_in):
    connect(signed_in, "nur_a-secret")
    page = signed_in.get(APPS).text
    assert "Greenhouse" in page and "Connected" in page
    assert "nur_a-secret" not in page


def test_each_app_says_where_its_own_keys_are_made(nursery, signed_in, shell, monkeypatch):
    """They are not all in the same place, and it is the other app somebody is about
    to go looking in."""
    assert ("In Nursery: the menu under your name → Settings → API keys → Create key, read only."
            in said(signed_in.get(APPS)))
    moved = replace(shell.siblings["nursery"], keys="Admin → This shop")
    monkeypatch.setitem(shell.siblings, "nursery", moved)
    assert ("In Nursery: Admin → This shop → Create key, read only."
            in said(signed_in.get(APPS)))


def test_a_key_to_two_things_asks_which(nursery, signed_in, session_factory):
    nursery.shops.append({"id": 9, "name": "Market stall", "access": "read"})
    page = connect(signed_in)
    assert page.status_code == 200
    assert "Market stall" in page.text and "nur_key" not in page.text
    assert grown(session_factory) == [], "nothing is fetched before somebody chooses"
    assert links.sync(signed_in.app.state.shell, 1, "nursery") == "Nursery isn't connected."

    signed_in.submit(f"{APPS}/nursery/choose", remote_id="9")
    assert the_link(session_factory).remote_name == "Market stall"
    assert nursery.asked[-1][0] == f"{ADDRESS}/api/v1/seedlings?shop=9"


def test_something_the_key_does_not_reach_cannot_be_chosen(nursery, signed_in, session_factory):
    connect(signed_in)
    page = signed_in.submit(f"{APPS}/nursery/choose", remote_id="8")
    assert page.status_code == 200, "asked again, rather than taken at its word"
    assert the_link(session_factory).remote_id == 7


def test_connecting_again_replaces_the_key(nursery, signed_in, session_factory):
    connect(signed_in)
    connect(signed_in, "nur_newer")
    assert the_link(session_factory).key == "nur_newer"


@pytest.mark.parametrize("key", [" ", "x" * 5000])
def test_what_cannot_be_a_key_is_refused_before_anything_is_asked(nursery, signed_in, key):
    answer = connect(signed_in, key)
    assert answer.status_code == 400
    assert "look like an API key" in answer.text
    assert nursery.asked == []


def test_a_key_that_reaches_nothing_is_not_kept(nursery, signed_in, session_factory):
    nursery.shops = []
    answer = connect(signed_in)
    assert "reach+any+shop" in answer.headers["location"]
    assert the_link(session_factory) is None


def test_before_there_is_an_address_there_is_nothing_to_paste_a_key_into(
        people, sign_in, session_factory):
    page = sign_in(people.owner).get(APPS).text
    assert "/admin/settings#f-links.nursery" in page
    assert 'name="api_key"' not in page
    with session_factory() as db:
        db.get(t.User, people.owner).is_admin = False
        db.commit()
    page = sign_in(people.owner).get(APPS).text
    assert "An administrator sets its address first" in page
    assert "/admin/settings" not in page


def test_an_app_nobody_declared_is_a_404(nursery, signed_in):
    assert signed_in.submit(f"{APPS}/greenhouse/connect", api_key="x").status_code == 404


# --------------------------------------------------------------------------- #
# When the other app does not answer as it should: every way is in test_sibling.py
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("answer, says", [
    (OSError("no route to host"), f"Could not reach Nursery at {ADDRESS}."),
    ((401, b'{"detail":"no"}'), "Nursery doesn't accept that key."),
    ((200, b'{"plants": []}'), "Nursery sent something this app couldn't read."),
])
def test_what_went_wrong_is_said_and_the_last_figures_stay(
        nursery, signed_in, session_factory, shell, people, answer, says):
    connect(signed_in)
    fetched = the_link(session_factory).synced_at
    nursery.answers["/seedlings"] = answer

    assert links.sync(shell, people.tenant, "nursery") == says

    link = the_link(session_factory)
    assert (link.problem, link.synced_at) == (says, fetched)
    assert link.tried_at > fetched
    assert grown(session_factory) == ["tomato"]
    page = signed_in.get(APPS).text
    assert "Can&#39;t fetch" in page or "Can't fetch" in page

    nursery.answers.clear()
    assert links.sync(shell, people.tenant, "nursery") is None
    assert the_link(session_factory).problem is None


def test_a_list_of_the_wrong_shape_is_not_a_crash(nursery, signed_in):
    nursery.shops = [{"id": "seven"}]
    assert "not+the+way+Nursery+does" in connect(signed_in).headers["location"]


def test_no_address_is_said_before_anything_is_sent(shell):
    with pytest.raises(links.LinkError, match="has no address yet. It is set in Admin"):
        links.client(shell, shell.siblings["nursery"], "k")


# --------------------------------------------------------------------------- #
# Fetching, for everybody
# --------------------------------------------------------------------------- #

def test_each_garden_gets_its_own(nursery, signed_in, sign_in, people, shell, session_factory):
    connect(signed_in)
    nursery.seedlings = [{"name": "basil"}]
    connect(sign_in(people.stranger))
    assert grown(session_factory, people.tenant) == ["tomato"]
    assert grown(session_factory, people.elsewhere) == ["basil"]

    nursery.seedlings = [{"name": "leek"}]
    assert links.sync_all(shell) == {"worked": 2, "failed": 0}
    assert grown(session_factory, people.tenant) == grown(session_factory, people.elsewhere) \
        == ["leek"]


def test_one_that_fails_does_not_stop_the_rest(nursery, signed_in, sign_in, people, shell,
                                               monkeypatch):
    connect(signed_in)
    connect(sign_in(people.stranger), "nur_other")
    monkeypatch.setattr(sibling, "_send", lambda request: (
        (401, b"") if request.get_header("Authorization") == "Bearer nur_key"
        else nursery(request)))
    assert links.sync_all(shell) == {"worked": 1, "failed": 1}


def test_two_answers_at_once_are_kept_one_after_the_other(nursery, signed_in, shell, monkeypatch):
    """A double press, or a press while the hourly fetch runs. Both would add what is
    new, and an app that replaces what it holds would end up with it twice."""
    connect(signed_in)
    arrived, inside, most = threading.Barrier(2, timeout=10), [], []

    def fetch(client):
        arrived.wait()                      # both have their answer now
        return []

    def store(db, link, sent):
        inside.append(link.id)
        most.append(len(inside))
        time.sleep(0.05)
        inside.pop()

    monkeypatch.setitem(shell.siblings, "nursery",
                        replace(shell.siblings["nursery"], fetch=fetch, store=store))
    with ThreadPoolExecutor(2) as pool:
        both = [pool.submit(links.sync, shell, 1, "nursery") for _ in range(2)]

    assert [one.result() for one in both] == [None, None]
    assert most == [1, 1]


def test_disconnecting_keeps_what_was_sent(nursery, signed_in, session_factory):
    connect(signed_in)
    signed_in.submit(f"{APPS}/nursery/disconnect")
    assert the_link(session_factory) is None
    assert grown(session_factory) == ["tomato"]


def test_a_link_cut_while_waiting_stores_nothing(nursery, signed_in, session_factory, shell,
                                                 people, monkeypatch):
    connect(signed_in)

    def cut(client):
        with reading(session_factory) as db:
            db.delete(links.find(db, "nursery"))
            db.commit()
        return [{"name": "too late"}]

    monkeypatch.setitem(shell.siblings, "nursery",
                        replace(shell.siblings["nursery"], fetch=cut))
    assert links.sync(shell, people.tenant, "nursery") == "Nursery isn't connected."
    assert grown(session_factory) == ["tomato"]


@pytest.mark.parametrize("answers", [[{"name": "of the other shop"}], links.LinkError("down")],
                         ids=["an answer", "a problem"])
@pytest.mark.parametrize("change", [{"remote_id": 9, "remote_name": "Market stall"},
                                    {"key": "nur_newer"}], ids=["another choice", "another key"])
def test_an_answer_about_what_it_used_to_read_is_not_kept(
        nursery, signed_in, session_factory, shell, people, monkeypatch, change, answers):
    """Kept as the new one's, what the last one was worth would stay in its history."""
    connect(signed_in)

    def changed(client):
        with reading(session_factory) as db:
            for column, value in change.items():
                setattr(links.find(db, "nursery"), column, value)
            links.find(db, "nursery").synced_at = None
            db.commit()
        if isinstance(answers, Exception):
            raise answers
        return answers

    monkeypatch.setitem(shell.siblings, "nursery",
                        replace(shell.siblings["nursery"], fetch=changed))
    links.sync(shell, people.tenant, "nursery")

    link = the_link(session_factory)
    assert (link.synced_at, link.problem) == (None, None)
    assert grown(session_factory) == ["tomato"]


@pytest.fixture
def visitor(nursery, signed_in, sign_in, people, session_factory):
    """The owner of one garden, who may only look at the other. Both are connected."""
    connect(signed_in)
    with session_factory() as db:
        db.add(t.Member(tenant_id=people.tenant, user_id=people.stranger, role="viewer"))
        db.commit()
    browser = sign_in(people.stranger, tenant=people.elsewhere)
    connect(browser, "nur_theirs")
    nursery.shops.append({"id": 9, "name": "Market stall", "access": "read"})
    return browser


def while_it_waits(monkeypatch, nursery, session_factory, happens) -> None:
    """Something else, from another tab, before the other app has answered."""
    def slow(request):
        with session_factory() as db:
            happens(db)
            db.commit()
        return nursery(request)

    monkeypatch.setattr(sibling, "_send", slow)


@pytest.mark.parametrize("path, fields", [("connect", {"api_key": "nur_newer"}),
                                          ("choose", {"remote_id": "9"})])
def test_switching_garden_while_it_waits_changes_neither(
        nursery, visitor, people, session_factory, monkeypatch, path, fields):
    """What somebody started in their own garden must not land in the one they moved
    to while the other app was slow."""
    with tenancy.unscoped_session(session_factory) as db:
        if path == "connect":           # nothing of their own in the way of it
            db.delete(db.scalar(select(t.Link).where(t.Link.tenant_id == people.elsewhere)))
    kept = links_kept(session_factory)
    while_it_waits(monkeypatch, nursery, session_factory, lambda db: setattr(
        db.scalar(select(t.UserSession).where(t.UserSession.user_id == people.stranger)),
        "active_tenant_id", people.tenant))

    answer = visitor.submit(f"{APPS}/nursery/{path}", **fields)

    assert answer.status_code == 409
    assert "switched garden" in answer.text
    assert links_kept(session_factory) == kept


@pytest.mark.parametrize("path, fields", [("connect", {"api_key": "nur_newer"}),
                                          ("choose", {"remote_id": "9"})])
def test_somebody_who_stops_being_an_owner_while_it_waits_changes_nothing(
        nursery, visitor, people, session_factory, monkeypatch, path, fields):
    kept = links_kept(session_factory)
    while_it_waits(monkeypatch, nursery, session_factory, lambda db: setattr(
        db.scalar(select(t.Member).where(t.Member.tenant_id == people.elsewhere)),
        "role", "member"))

    assert visitor.submit(f"{APPS}/nursery/{path}", **fields).status_code == 403
    assert links_kept(session_factory) == kept


def test_choosing_from_a_link_cut_meanwhile_says_so(nursery, visitor, people, session_factory,
                                                    monkeypatch):
    while_it_waits(monkeypatch, nursery, session_factory, lambda db: tenancy.bind_unchecked(
        db, people.elsewhere).delete(links.find(db, "nursery")))

    answer = visitor.submit(f"{APPS}/nursery/choose", remote_id="9")

    assert answer.status_code == 404 and "Nursery isn" in answer.text


def test_a_member_may_fetch_and_only_an_owner_connects(nursery, signed_in, sign_in, people):
    connect(signed_in)
    member, viewer = sign_in(people.member), sign_in(people.viewer)
    assert member.submit(f"{APPS}/nursery/sync").status_code == 303
    assert connect(member).status_code == 403
    assert viewer.submit(f"{APPS}/nursery/sync").status_code == 403
    assert "Fetch now" in member.get(APPS).text and "Fetch now" not in viewer.get(APPS).text


def test_an_app_is_offered_until_it_is_connected(nursery, signed_in, sign_in, people, shell,
                                                 monkeypatch):
    monkeypatch.setitem(shell.siblings, "orchard",
                        replace(shell.siblings["nursery"], key="orchard", name="Orchard"))
    monkeypatch.setattr(type(shell.settings.links), "orchard", ADDRESS, raising=False)

    def offered(browser) -> list[str]:
        return re.findall(r"Connect [^<]+", browser.get("/").text)

    assert offered(signed_in) == ["Connect Nursery or Orchard"]
    # A member would be refused, so nothing is offered to one.
    assert offered(sign_in(people.member)) == []

    # A key was taken, and what to read with it hasn't been chosen.
    nursery.shops.append({"id": 8, "name": "Market stall", "access": "read"})
    connect(signed_in)
    assert offered(signed_in) == ["Connect Nursery or Orchard"]
    signed_in.submit(f"{APPS}/nursery/choose", remote_id=7)
    assert offered(signed_in) == ["Connect Orchard"]

    nursery.shops.pop()
    signed_in.submit(f"{APPS}/orchard/connect", api_key="nur_key")
    assert offered(signed_in) == []


@pytest.mark.visual
@pytest.mark.parametrize("answers", [{}, {"seedlings": (500, b"")}], ids=["fetched", "failing"])
def test_two_connected_apps_sit_one_under_the_other(answers, nursery, signed_in, shell, monkeypatch):
    """The page walk measures this page with nothing connected, and one app to connect."""
    monkeypatch.setitem(shell.siblings, "orchard",
                        replace(shell.siblings["nursery"], key="orchard", name="Orchard"))
    monkeypatch.setattr(type(shell.settings.links), "orchard", ADDRESS, raising=False)
    for key in ("nursery", "orchard"):
        signed_in.submit(f"{APPS}/{key}/connect", api_key="nur_key")
    nursery.answers = answers
    for key in ("nursery", "orchard"):
        signed_in.submit(f"{APPS}/{key}/sync")

    page = signed_in.get(APPS).text
    assert page.count("Fetch now") == 2 and page.count("Can't fetch") == 2 * len(answers)
    assert [browser.faults(one) for one in browser.measured(page).values()] == [[], [], []]


# --------------------------------------------------------------------------- #
# Somebody in no garden at all
# --------------------------------------------------------------------------- #

def test_somebody_in_no_garden_can_start_one(sign_in, people, session_factory):
    with session_factory() as db:
        db.delete(db.scalar(select(t.Member).where(t.Member.user_id == people.stranger)))
        db.commit()
    browser = sign_in(people.stranger, tenant=people.elsewhere)
    page = browser.get("/")
    assert page.status_code == 403
    assert "Start a garden" in page.text

    browser.submit("/admin/new", name="A new one")
    assert browser.get("/").status_code == 200
    with session_factory() as db:
        made = db.scalar(select(t.Tenant).where(t.Tenant.name == "A new one"))
        assert tenancy.tenants_for(db, people.stranger) == [made.id]


def test_a_program_in_no_garden_is_told_so_in_json(sign_in, people, session_factory):
    with session_factory() as db:
        db.delete(db.scalar(select(t.Member).where(t.Member.user_id == people.stranger)))
        db.commit()
    browser = sign_in(people.stranger, tenant=people.elsewhere)
    answer = browser.get("/", headers={"accept": "application/json"})
    assert answer.status_code == 403
    assert "Start a garden" not in answer.text


def test_the_stand_in_an_app_tests_with(others, people, session_factory):
    others.answers["nursery/seedlings"] = {"seedlings": [{"name": "leek"}]}
    others.connect("nursery", people.tenant, to=7)
    assert others.sync("nursery", people.tenant) is None
    assert others.asked == ["nursery/seedlings?shop=7"]
    assert grown(session_factory) == ["leek"]

    del others.answers["nursery/seedlings"]
    assert "doesn't offer /seedlings" in others.sync("nursery", people.tenant)
