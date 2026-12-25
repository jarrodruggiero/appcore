"""The shell's rules for a request and a refusal, on an app that isn't built on it."""

from __future__ import annotations

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from appcore.shell import refusals


@pytest.fixture
def plain():
    app = FastAPI()

    def page(request, status, message, headers=None):
        said = refusals.words(status, message)
        return HTMLResponse(f"{said['heading']} | {said['message']}", status, headers)

    app.middleware("http")(refusals.refuse_nul)
    app.middleware("http")(refusals.headers)
    refusals.pages(app, page)

    @app.get("/broken")
    def broken():
        raise RuntimeError("the inner workings")

    @app.get("/compost")
    def compost():
        raise HTTPException(410, "composting is off")

    @app.get("/beds/{number}")
    def bed(number: int):
        return {"number": number}

    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("address, status, page, otherwise", [
    ("/beds/7", 200, '{"number":7}', '{"number":7}'),
    ("/broken", 500, "Something went wrong | This could not be finished. The application's log "
                     "has the details.", "Internal Server Error"),
    ("/nowhere", 404, "Not found | There's nothing at this address.", '{"detail":"Not Found"}'),
    ("/compost", 410, "Switched off | Composting is off", '{"detail":"composting is off"}'),
    ("/beds/x", 422, "That didn't work | Missing or unreadable: number.", '"int_parsing"'),
    ("/beds/7%00", 400, "Text can't contain a NUL character.",
     "Text can't contain a NUL character."),
    ("/beds/7?q=%00", 400, "Text can't contain a NUL character.",
     "Text can't contain a NUL character."),
])
def test_a_page_for_a_person_and_as_it_was_for_a_script(plain, address, status, page, otherwise):
    for accept, says in (("text/html", page), ("*/*", otherwise)):
        got = plain.get(address, headers={"accept": accept})
        assert got.status_code == status
        assert says in got.text
        assert {name: got.headers[name] for name in refusals.HEADERS} == refusals.HEADERS
