"""A refusal or a fault, as a person in a browser meets it. A page's own fetch()
calls and the API's clients keep their JSON."""

from __future__ import annotations

from factories import make_login, session_csrf
from fastapi.testclient import TestClient

from appcore.shell import refusals

HTML = {"accept": "text/html"}


def test_a_page_that_is_not_there_is_a_page(client, session_factory):
    make_login(client, session_factory)
    resp = client.get("/no-such-page", headers=HTML)

    assert resp.status_code == 404
    assert resp.headers["content-type"].startswith("text/html")
    assert "<h1>Not found</h1>" in resp.text
    assert "There&#39;s nothing at this address." in resp.text
    # Somewhere to go that says where it is.
    assert '<a class="backlink button secondary" href="/">' in resp.text


def test_a_refusal_is_a_page_giving_the_reason(client, session_factory):
    make_login(client, session_factory)
    resp = client.post("/beds", headers=HTML,
                       data={"_csrf": session_csrf(session_factory), "name": " "})

    assert resp.status_code == 400
    assert "<h1>That didn&#39;t work</h1>" in resp.text
    assert "A bed needs a name" in resp.text


def test_a_refusal_keeps_its_own_headers(client, session_factory):
    make_login(client, session_factory)
    resp = client.post("/compost", headers=HTML)

    assert resp.status_code == 405
    assert "GET" in resp.headers["allow"]
    assert "This address doesn&#39;t take that kind of request." in resp.text


def test_a_fetch_and_the_api_still_get_json(client, session_factory):
    make_login(client, session_factory)
    fetched = client.post("/beds", data={"_csrf": session_csrf(session_factory), "name": " "})
    api = client.get("/api/v1/beds", headers={**HTML, "Authorization": "Bearer nope"})

    assert fetched.json() == {"detail": "a bed needs a name"}
    assert api.status_code == 401
    assert api.headers["content-type"].startswith("application/json")


def test_a_form_missing_a_field_is_a_page_naming_it(client, session_factory):
    make_login(client, session_factory)
    resp = client.post("/admin/new", headers=HTML,
                       data={"_csrf": session_csrf(session_factory)})

    assert resp.status_code == 422
    assert resp.headers["content-type"].startswith("text/html")
    assert "Missing or unreadable: name." in resp.text


def test_a_fault_is_a_page_that_tells_nothing_of_the_code(client, shell, monkeypatch):
    def broken(db):
        raise RuntimeError("the inner workings")

    monkeypatch.setattr(shell, "users_exist", broken)
    quiet = TestClient(shell.app, raise_server_exceptions=False)
    page, plain = quiet.get("/login", headers=HTML), quiet.get("/login")

    assert page.status_code == 500
    assert "<h1>Something went wrong</h1>" in page.text
    assert "inner workings" not in page.text
    assert (plain.status_code, plain.text) == (500, "Internal Server Error")
    # It answers from outside the middleware that gives everything else its headers.
    assert all(refusals.HEADERS[name] == page.headers[name] == plain.headers[name]
               for name in refusals.HEADERS)
