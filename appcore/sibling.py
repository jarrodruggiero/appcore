"""Asking another application in the suite for its figures: an address, and a key
somebody made there.

    LIBRARY = App(name="Library", noun="shelf")
    asking = Client(LIBRARY, "http://library:8000", key)
    asking.tenants()                       # what the key reaches: [{"id": 1, "name": "…"}]
    Client(LIBRARY, address, key, 1).get("books", year=2026)

All of them answer in one shape: `/api/v1`, a key in the `Authorization` header, a
list of what the key reaches under the plural of the application's own noun, and
`?shelf=1` to say which. That is all this knows. What to ask for, what the answer
means and where it is kept are the caller's.

What goes wrong in the asking is a `LinkError`, and its message is for the person
reading the page. `explain` gives one for whatever goes wrong in the reading too.
"""

from __future__ import annotations

import datetime as dt
import http.client
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from decimal import Decimal

from .oidc import USER_AGENT

log = logging.getLogger(__name__)

# Another app that has gone away must not hold a worker open.
TIMEOUT_SECONDS = 10
# Far more than any answer here. A cap because the address is typed by hand, and
# whatever is at it could answer with anything.
LIMIT_BYTES = 5 * 1024 * 1024


class LinkError(Exception):
    """A request that did not work. The message is for the person reading the page."""


def explain(app: App, exc: Exception) -> str:
    """What to say about a reading that failed, whichever half of it did.

    Anything but a `LinkError` is an answer without what was looked for in it: the
    other app is a different version, or this one is wrong. The page says so, and
    the log has the traceback.
    """
    if isinstance(exc, LinkError):
        return str(exc)
    log.error("could not read what %s sent", app.name, exc_info=exc)
    return f"{app.name} sent something this app couldn't read."


@dataclass(frozen=True, kw_only=True)
class App:
    """One application, as somebody asking it sees it."""

    name: str                     # "Library"
    noun: str                     # what its keys reach, "shelf": also its API's word
    nouns: str = ""               # when it isn't the noun and an s

    @property
    def collection(self) -> str:
        return self.nouns or f"{self.noun}s"


class Client:
    """One app's API, reached with one key."""

    def __init__(self, app: App, address: str, key: str, remote_id: int | None = None,
                 since: dt.datetime | None = None) -> None:
        self.app = app
        self._address = address.rstrip("/")
        self._key = key
        self._remote_id = remote_id
        # When the caller last kept an answer. None is never, which is when to ask
        # for what came before today as well.
        self.since = since

    def tenants(self) -> list[dict]:
        """What this key reaches there: `[{id, name}]`."""
        listed = self._ask(self.app.collection, {}).get(self.app.collection)
        try:
            return [{"id": int(one["id"]), "name": str(one["name"])} for one in listed]
        except (TypeError, KeyError, ValueError):
            raise self._unreadable() from None

    def get(self, path: str, **query) -> dict:
        """One endpoint under /api/v1, about the one thing this client was given.
        Numbers arrive as Decimal: a float is not money."""
        return self._ask(path, {**query, self.app.noun: self._remote_id})

    def _ask(self, path: str, query: dict) -> dict:
        query = {name: value for name, value in query.items() if value is not None}
        url = f"{self._address}/api/v1/{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        name = self.app.name
        # urllib would refuse it as well, in a message that quotes the whole header.
        if not (self._key.isascii() and self._key.isprintable()):
            raise LinkError(f"{name} doesn't accept that key.")
        try:
            status, body = _send(urllib.request.Request(url, headers={
                "Accept": "application/json", "User-Agent": USER_AGENT,
                "Authorization": f"Bearer {self._key}"}))
        except (OSError, ValueError, http.client.InvalidURL) as exc:
            log.warning("could not reach %s: %s", name, exc)
            raise LinkError(f"Could not reach {name} at {self._address}.") from exc
        except http.client.HTTPException as exc:
            # Something is there. It doesn't speak HTTP, or stopped half way.
            log.warning("could not read what %s sent: %r", name, exc)
            raise self._unreadable() from exc
        if status == 401:
            raise LinkError(f"{name} doesn't accept that key.")
        if 300 <= status < 400:
            raise LinkError(f"{self._address} answered with a redirect. Is it the right "
                            f"address for {name}?")
        if len(body) > LIMIT_BYTES:
            raise LinkError(f"{name} sent more than this app will read.")
        try:
            answer = json.loads(body, parse_float=Decimal)
        except ValueError:
            answer = None
        if status == 404 and not _detail(answer):
            raise LinkError(f"{name} doesn't offer /{path}. It may need updating.")
        if status >= 400:
            raise LinkError(f"{name} refused: {_detail(answer) or f'error {status}'}.")
        if not isinstance(answer, dict):
            raise self._unreadable()
        return answer

    def _unreadable(self) -> LinkError:
        return LinkError(f"{self._address} answered, but not the way {self.app.name} does.")


def _detail(answer) -> str:
    """FastAPI's own reason, when there is one worth repeating."""
    said = answer.get("detail") if isinstance(answer, dict) else None
    return said[:200].rstrip(".") if isinstance(said, str) and said != "Not Found" else ""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the key to an address nobody configured."""

    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirects)


def _send(request: urllib.request.Request) -> tuple[int, bytes]:
    """One request, and whatever came back. Separate so that tests can stand in
    for the other app at exactly this point: `testing.OtherApps`."""
    try:
        with _opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status, response.read(LIMIT_BYTES + 1)
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, exc.read(LIMIT_BYTES + 1)
