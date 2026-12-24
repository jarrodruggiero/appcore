"""Asking another application for its figures: what is sent, and what each way of
going wrong says."""

from __future__ import annotations

import http.server
import io
import json
import threading
import urllib.error
from decimal import Decimal

import pytest

from appcore import sibling
from appcore.sibling import App, Client, LinkError
from appcore.testing import OtherApps

LIBRARY = App(name="Library", noun="shelf", nouns="shelves")
ADDRESS = "http://library.example.test:8000"


@pytest.fixture
def others(monkeypatch):
    return OtherApps().install(monkeypatch)


def answering(monkeypatch, answer):
    def send(request):
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(sibling, "_send", send)


# --------------------------------------------------------------------------- #
# What is sent
# --------------------------------------------------------------------------- #

def test_one_question_and_who_is_asking(monkeypatch):
    sent = []
    monkeypatch.setattr(sibling, "_send", lambda request: sent.append(request) or (200, b"{}"))

    # An address typed with a slash at the end is the same address.
    Client(LIBRARY, ADDRESS + "/", "lib_key", 7).get("books", year=2026, author=None)

    assert [one.full_url for one in sent] == [f"{ADDRESS}/api/v1/books?year=2026&shelf=7"]
    assert sent[0].get_method() == "GET"
    assert sent[0].headers == {"Accept": "application/json", "User-agent": "appcore",
                               "Authorization": "Bearer lib_key"}


def test_a_key_to_one_thing_need_not_say_which(others):
    others.answers["library/books"] = {"books": []}
    Client(LIBRARY, ADDRESS, "k").get("books")
    assert others.asked == ["library/books"]


def test_what_a_key_reaches(others):
    others.answers["library/shelves"] = {"shelves": [
        {"id": 7, "name": "Travel", "access": "read"}, {"id": 9, "name": "Maps"}]}
    assert Client(LIBRARY, ADDRESS, "k").tenants() == [
        {"id": 7, "name": "Travel"}, {"id": 9, "name": "Maps"}]


def test_a_noun_makes_its_own_plural():
    assert (App(name="Nursery", noun="shop").collection, LIBRARY.collection) \
        == ("shops", "shelves")


def test_figures_arrive_as_decimals(monkeypatch):
    answering(monkeypatch, (200, b'{"fines": 0.1, "count": 3}'))
    assert Client(LIBRARY, ADDRESS, "k").get("till") == {"fines": Decimal("0.1"), "count": 3}


# --------------------------------------------------------------------------- #
# When the other app does not answer as it should
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("answer, says", [
    (OSError("no route to host"), f"Could not reach Library at {ADDRESS}."),
    ((401, b'{"detail":"no"}'), "Library doesn't accept that key."),
    ((302, b""), f"{ADDRESS} answered with a redirect. Is it the right address for Library?"),
    ((200, b"x" * (sibling.LIMIT_BYTES + 1)), "Library sent more than this app will read."),
    ((200, b"<html>a page"), f"{ADDRESS} answered, but not the way Library does."),
    ((200, b"[1, 2]"), f"{ADDRESS} answered, but not the way Library does."),
    ((404, b'{"detail":"Not Found"}'), "Library doesn't offer /books. It may need updating."),
    ((404, b"<html>nothing here"), "Library doesn't offer /books. It may need updating."),
    ((404, b'{"detail":"this key does not reach that shelf."}'),
     "Library refused: this key does not reach that shelf."),
    ((422, b'{"detail":[{"msg":"year is not a number"}]}'), "Library refused: error 422."),
    ((500, b"oops"), "Library refused: error 500."),
    ((400, json.dumps({"detail": "x" * 5000}).encode()), f"Library refused: {'x' * 200}."),
])
def test_what_went_wrong_is_said_in_words(monkeypatch, answer, says):
    answering(monkeypatch, answer)
    with pytest.raises(LinkError) as raised:
        Client(LIBRARY, ADDRESS, "lib_secret", 7).get("books")
    assert str(raised.value) == says


@pytest.mark.parametrize("shelves", [
    None, 7, [7], [{"name": "Travel"}], [{"id": "seven", "name": "Travel"}], [{"id": 7}],
])
def test_a_list_of_the_wrong_shape_is_said_rather_than_a_crash(others, shelves):
    others.answers["library/shelves"] = {"shelves": shelves}
    with pytest.raises(LinkError, match="not the way Library does"):
        Client(LIBRARY, ADDRESS, "k").tenants()


# --------------------------------------------------------------------------- #
# Over a real connection
# --------------------------------------------------------------------------- #

# What is listening there says, by the last part of the path: whole, because half of
# these are not something a well-behaved server can be made to send.
SAYS = {
    "books": b'HTTP/1.1 200 OK\r\n\r\n{"books": []}',
    "shut": b'HTTP/1.1 403 Forbidden\r\n\r\n{"detail": "shut on Sundays"}',
    "moved": b"HTTP/1.1 302 Found\r\nLocation: /api/v1/books\r\n\r\n",
    "not-http": b"SSH-2.0-something\r\n",
    "cut-short": b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n99\r\n{",
    "nothing": b"",
}


@pytest.fixture
def listening():
    """A server of our own on this machine, and what it was sent."""
    asked = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append((self.path, self.headers["Authorization"]))
            self.wfile.write(SAYS[self.path.rsplit("/", 1)[1]])

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", asked
    server.shutdown()
    server.server_close()


def test_an_answer_comes_back(listening):
    address, asked = listening
    assert Client(LIBRARY, address, "lib_key").get("books") == {"books": []}
    assert asked == [("/api/v1/books", "Bearer lib_key")]


def test_a_redirect_is_never_followed(listening):
    """It would carry the key to an address nobody configured."""
    address, asked = listening
    with pytest.raises(LinkError, match="answered with a redirect"):
        Client(LIBRARY, address, "lib_key").get("moved")
    assert asked == [("/api/v1/moved", "Bearer lib_key")]


@pytest.mark.parametrize("path, says", [
    ("shut", "Library refused: shut on Sundays."),
    # The wrong port, usually.
    ("not-http", "{address} answered, but not the way Library does."),
    ("cut-short", "{address} answered, but not the way Library does."),
    ("nothing", "Could not reach Library at {address}."),
])
def test_whatever_is_listening_there_is_said_in_words(listening, path, says):
    address, _ = listening
    with pytest.raises(LinkError) as raised:
        Client(LIBRARY, address, "k").get(path)
    assert str(raised.value) == says.format(address=address)


@pytest.mark.parametrize("status", [200, 500])
def test_nobody_is_waited_on_or_read_for_ever(monkeypatch, status):
    """An address is typed by hand, and what is at it may never stop talking."""
    waits, reads = [], []

    class Endless(io.BytesIO):
        def read(self, size=-1):
            reads.append(size)
            return b"x" * max(size, 0)

    def opened(request, timeout=None):
        waits.append(timeout)
        answer = Endless()
        answer.status = status
        if status != 200:
            raise urllib.error.HTTPError(request.full_url, status, "", {}, answer)
        return answer

    monkeypatch.setattr(sibling._opener, "open", opened)
    with pytest.raises(LinkError):
        Client(LIBRARY, ADDRESS, "k").get("books")
    assert (waits, reads) == ([sibling.TIMEOUT_SECONDS], [sibling.LIMIT_BYTES + 1])


@pytest.mark.parametrize("address", [
    "http://127.0.0.1:1", "library:8000", "library", "http://a library:8000",
    "http://127.0.0.1:eighty", "http://[::1", "http://library.example.test\n",
])
def test_an_address_nothing_can_be_at_is_said_in_words(address):
    with pytest.raises(LinkError) as raised:
        Client(LIBRARY, address, "k").get("books")
    assert str(raised.value) == f"Could not reach Library at {address}."


@pytest.mark.parametrize("key", ["lib_first\nhalf", "lib_\u2019quoted"])
def test_what_cannot_be_a_key_is_not_sent_or_logged(listening, caplog, key):
    """urllib refuses it too, in a message that quotes all of it."""
    address, asked = listening
    with pytest.raises(LinkError, match="^Library doesn't accept that key.$"):
        Client(LIBRARY, address, key).get("books")
    assert asked == [] and "lib_" not in caplog.text


# --------------------------------------------------------------------------- #
# Making something of the answer
# --------------------------------------------------------------------------- #

def test_a_refusal_is_repeated_as_it_was_said(caplog):
    assert sibling.explain(LIBRARY, LinkError("Library refused: closed.")) \
        == "Library refused: closed."
    assert caplog.text == ""


def test_an_answer_nobody_can_read_is_said_and_the_log_has_why(caplog):
    """A version of the other app that no longer sends a field, or this one's mistake."""
    try:
        {"books": []}["value"]
    except KeyError as exc:
        said = sibling.explain(LIBRARY, exc)
    assert said == "Library sent something this app couldn't read."
    assert "Library" in caplog.text and "KeyError: 'value'" in caplog.text


# --------------------------------------------------------------------------- #
# The stand-in
# --------------------------------------------------------------------------- #

def test_the_stand_in_answers_for_every_app_by_its_host(others):
    others.answers["library/books"] = {"value": Decimal("1.50")}
    nursery = App(name="Nursery", noun="shop")
    assert Client(LIBRARY, ADDRESS, "k", 1).get("books", year=2026) == {"value": "1.50"}
    with pytest.raises(LinkError, match="Nursery doesn't offer /books"):
        Client(nursery, "http://nursery.example.test", "k", 2).get("books")
    assert others.asked == ["library/books?year=2026&shelf=1", "nursery/books?shop=2"]
