"""What every request is held to, and what every refusal looks like.

Apart from `shell.py` so that an app which isn't built on the shell can have the
same rules, by calling what the shell does:

    app.middleware("http")(refusals.refuse_nul)
    app.middleware("http")(refusals.headers)    # last, which is outermost
    refusals.pages(app, page)                   # page(request, status, message, headers)
    form = await refusals.read_form(request)    # in a route whose form can carry a file
"""

from __future__ import annotations

import math
from collections.abc import Callable
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from starlette.datastructures import FormData
from starlette.exceptions import HTTPException

# On every response. Nothing loads from a CDN, so every CSP source is `'self'`.
# **`'unsafe-inline'` is present and is the weak part**: the templates still carry
# inline blocks, so the real XSS defence is the escaping — stocktake decisions.md #97.
HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Content-Security-Policy":
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; "
        "connect-src 'self'; form-action 'self'; base-uri 'self'; frame-ancestors 'none'",
}

NUL = "Text can't contain a NUL character."
_HEADINGS = {403: "Not allowed", 404: "Not found", 410: "Switched off"}
# A refusal that says no more than its status line gets a sentence instead.
_SAID_PLAINLY = {404: "There's nothing at this address.",
                 405: "This address doesn't take that kind of request."}


def wants_page(request: Request) -> bool:
    """A person in a browser, who gets a page rather than JSON. The API's
    clients, and a page's own fetch() calls, ask for anything else."""
    return (not request.url.path.startswith("/api/")
            and "text/html" in request.headers.get("accept", ""))


def words(status: int, message: str) -> dict[str, str]:
    """What the page for one says."""
    heading = ("Something went wrong" if status >= 500
               else _HEADINGS.get(status, "That didn't work"))
    return {"heading": heading, "message": message[:1].upper() + message[1:]}


# --------------------------------------------------------------------------- #
# Middleware
# --------------------------------------------------------------------------- #

async def refuse_nul(request: Request, call_next) -> Response:
    """A NUL character anywhere a request carries text is refused.

    Nobody types one, and Postgres refuses text containing one even to look
    something up, so wherever one reached a query it was a 500. One check here
    rather than one per field — stocktake decisions.md #133.

    A form that can carry a file is let through, because a file is bytes: `read_form`
    looks at the rest of it. Only the other kind and JSON are read here, and Starlette
    hands the route the same body afterwards.
    """
    kind = request.headers.get("content-type", "")
    typed = kind.startswith(("application/x-www-form-urlencoded", "application/json"))
    body = await request.body() if typed else b""
    # Encoded as %00 in an address or a form, \u0000 in JSON, or sent raw.
    if ("\x00" in request.url.path or b"%00" in request.scope.get("query_string", b"")
            or any(nul in body for nul in (b"\x00", b"%00", b"\\u0000"))):
        return PlainTextResponse(NUL, status_code=400)
    return await call_next(request)


async def read_form(request: Request) -> FormData:
    """A form that can carry a file, with what was typed beside one, and what the file
    is called, held to the same rule."""
    form = await request.form()
    if any("\x00" in (sent if isinstance(sent, str) else sent.filename or "")
           for _name, sent in form.multi_items()):
        raise HTTPException(400, NUL)
    return form


async def headers(request: Request, call_next) -> Response:
    """Add it last. Outermost, a refusal and a redirect have them too."""
    response = await call_next(request)
    for name, value in HEADERS.items():
        response.headers.setdefault(name, value)
    return response


# --------------------------------------------------------------------------- #
# Refusals and faults, as pages
# --------------------------------------------------------------------------- #

def pages(app: FastAPI, page: Callable[..., Response]) -> None:
    """Every refusal and fault, as `page` for somebody in a browser and as it was for
    anything else. `page` reads no session: a fault may be the database itself."""

    @app.exception_handler(HTTPException)
    async def refused(request: Request, exc: HTTPException):
        if exc.status_code < 400 or not wants_page(request):
            return await http_exception_handler(request, exc)
        phrase = HTTPStatus(exc.status_code).phrase
        message = exc.detail if isinstance(exc.detail, str) and exc.detail != phrase else ""
        return page(request, exc.status_code,
                    message or _SAID_PLAINLY.get(exc.status_code, f"{phrase}."), exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_failed(request: Request, exc: RequestValidationError):
        """FastAPI's own 422, able to say what it refused.

        The default echoes each bad value back as `input`, and a bare NaN in a JSON
        body cannot be written back out as JSON, so a request rightly refused ended
        in a 500. A browser gets a page naming the fields.
        """
        if wants_page(request):
            fields = sorted({str(error["loc"][-1]).replace("_", " ") for error in exc.errors()})
            return page(request, 422, f"Missing or unreadable: {', '.join(fields)}.", None)
        return JSONResponse({"detail": jsonable_encoder(_finite(exc.errors()))}, status_code=422)

    @app.exception_handler(Exception)
    async def fault(request: Request, exc: Exception):
        """Saying nothing of the code. The server still logs the traceback: Starlette
        raises it again after this. It answers from outside the middleware, so it
        gives the headers itself."""
        if wants_page(request):
            return page(request, 500, "This could not be finished. The application's log has "
                                      "the details.", HEADERS)
        return PlainTextResponse("Internal Server Error", status_code=500, headers=HEADERS)


def _finite(value):
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {k: _finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(v) for v in value]
    return value
