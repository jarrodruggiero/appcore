"""The shell's rules for a request and a refusal, on an app that isn't built on it."""

from __future__ import annotations

import pytest
from fastapi import FastAPI, HTTPException, Request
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

    @app.post("/photos")
    async def photo(request: Request):
        form = await refusals.read_form(request)
        return {"of": form.getlist("of"), "name": form["file"].filename,
                "size": form["file"].size}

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


@pytest.mark.parametrize("first, second, name, status", [
    ("Beans", "Peas", "bed.jpg", 200),
    # The first of two with one name is the one a lookup by that name doesn't give.
    ("Be\x00ans", "Peas", "bed.jpg", 400),
    ("Beans", "Pe\x00as", "bed.jpg", 400),
    ("Beans", "Peas", "be\x00d.jpg", 400),
])
def test_what_was_typed_beside_a_file_has_no_nul_in_it(plain, first, second, name, status):
    """Written out, because a client that makes one of these puts a file's name right."""
    parts = [f'name="of"\r\n\r\n{first}', f'name="of"\r\n\r\n{second}',
             f'name="file"; filename="{name}"\r\n\r\nb\x00ytes']
    body = "".join(f"--x\r\nContent-Disposition: form-data; {part}\r\n" for part in parts)
    got = plain.post("/photos", content=f"{body}--x--\r\n",
                     headers={"content-type": "multipart/form-data; boundary=x"})
    assert got.status_code == status
    assert got.json() == ({"of": ["Beans", "Peas"], "name": "bed.jpg", "size": 6}
                          if status == 200 else {"detail": refusals.NUL})
