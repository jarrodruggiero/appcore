"""Every route the login middleware waves through has to guard itself.

`PUBLIC_PATHS` and `PUBLIC_PREFIXES` are the list of things reachable with no
session. Adding to that list is a two-word change with no obvious consequence,
and **the failure mode is silent publication of an endpoint** — nothing breaks,
nothing logs, and the route simply answers anybody.

The `/api/` half of this already has derived guards. The rest did not, and it
grew a new member: `/oidc/backchannel-logout` accepts a POST from a provider
with no cookie, no CSRF token and no API key, because the signature on the
`logout_token` is the whole authentication. That is correct, and it is exactly
the kind of correct thing that makes the next one easier to wave through.

So this reads the routing table and the handlers' own source. A public POST
must call something that authenticates it; a new one that calls none of them
fails here, naming itself.
"""

from __future__ import annotations

import ast
import asyncio
import inspect
import textwrap

from demo import main

from appcore import oidc
from appcore.shell import shell as shell_module
from appcore.shell.testing import all_routes

# What counts as a route authenticating itself. Each is a call that refuses the
# request unless something proves it is genuine:
#
#   verify_csrf           — the session's own CSRF token
#   verify_pre_auth_csrf  — the token the login pages mint before a session
#                           exists, which is what carries /login/recover, both
#                           halves of the passkey ceremony, and invite signup
#   verify_logout_token   — a provider's signature on a back-channel logout
#   api_session           — an API key
#   step                  — the first-run wizard, which owns its own gate
#
# Add to this list only alongside the thing that does the guarding, never to
# make a failure go away. A guard counts when the handler CALLS it: the sweep
# used to match the names as text, so a handler that only mentioned one, in a
# docstring say, passed.
SELF_GUARDING = {"verify_csrf", "verify_pre_auth_csrf", "verify_logout_token",
                 "api_session", "step"}


def _name(node) -> str:
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")


def _calls(handler) -> set[str]:
    """Every name the handler calls, read off its syntax tree. A function
    handed to `asyncio.to_thread` is called too, in a thread: the
    back-channel logout's verification runs there."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(handler)))
    called = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            called.add(_name(node.func))
            if _name(node.func) == "to_thread" and node.args:
                called.add(_name(node.args[0]))
    return called


def _public(path: str) -> bool:
    return path in shell_module.PUBLIC_PATHS or path.startswith(shell_module.PUBLIC_PREFIXES)


def _public_post_routes():
    """(path, handler) for every POST the middleware does not protect."""
    found = []
    for route in all_routes(main.app):
        methods = getattr(route, "methods", None) or set()
        path = getattr(route, "path", "")
        if "POST" not in methods:
            continue
        if _public(path):
            found.append((path, route.endpoint))
    return found


def test_there_are_public_posts_to_check():
    """An empty sweep proves nothing — the guard's own smoke test."""
    paths = [path for path, _ in _public_post_routes()]

    assert "/login" in paths
    assert "/oidc/backchannel-logout" in paths


def test_every_public_post_authenticates_itself():
    naked = [path for path, handler in _public_post_routes()
             if not _calls(handler) & SELF_GUARDING]

    assert not naked, (
        "these POST routes are public to the middleware and guard nothing: "
        f"{naked}. Either they are protected some other way — say which, here "
        "— or they answer anybody."
    )


def test_the_guard_notices_a_naked_public_post(monkeypatch):
    """Planted violation, so the sweep cannot pass by finding nothing.

    A path added to `PUBLIC_PATHS` whose handler guards nothing is the exact
    mistake this exists to catch, and it is a two-word change to make.
    """
    async def unguarded_handler():  # pragma: no cover - never called
        return {}

    class _Route:
        methods = {"POST"}
        path = "/a-new-public-thing"
        endpoint = unguarded_handler

    monkeypatch.setattr(shell_module, "PUBLIC_PATHS", shell_module.PUBLIC_PATHS | {_Route.path})
    # `app.routes` is a read-only property, so the list it returns is extended
    # in place and put back — a fake app object would test the fake instead.
    original = list(main.app.routes)
    main.app.router.routes.append(_Route())
    try:
        naked = [path for path, handler in _public_post_routes()
                 if not _calls(handler) & SELF_GUARDING]
    finally:
        main.app.router.routes[:] = original

    assert naked == ["/a-new-public-thing"]


def test_a_guard_run_in_a_thread_is_called():
    async def in_a_thread(token):  # pragma: no cover - never called
        return await asyncio.to_thread(oidc.verify_logout_token, None, token)

    assert "verify_logout_token" in _calls(in_a_thread)


def test_a_guard_named_but_never_called_is_no_guard():
    """The text match passed a handler that only mentioned a guard."""
    async def says_it_guards():  # pragma: no cover - never called
        """Checked with verify_csrf, like the others."""
        return {}

    assert not _calls(says_it_guards) & SELF_GUARDING


def _public_get_routes():
    """(path, handler) for every GET the middleware does not protect."""
    return [(route.path, route.endpoint) for route in all_routes(main.app)
            if "GET" in (getattr(route, "methods", None) or set()) and _public(route.path)]


def test_no_get_stops_the_app():
    """A GET is followed by links and prefetches; stopping the app belongs to
    a POST that checks its token."""
    gets = [route for route in all_routes(main.app)
            if "GET" in (getattr(route, "methods", None) or set())]

    assert len(gets) > 30, "the sweep is not empty"
    assert [route.path for route in gets if "request_stop" in _calls(route.endpoint)] == []


def test_every_public_get_under_setup_is_a_wizard_step():
    """`/setup/` is public so the wizard can run before any account exists, and
    each step guards itself (stocktake decisions.md #92)."""
    steps = [(path, handler) for path, handler in _public_get_routes()
             if path.startswith("/setup/")]

    assert len(steps) > 5, "the sweep is not empty"
    assert [path for path, handler in steps if "step" not in _calls(handler)] == []
