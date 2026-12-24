"""The shell's pages, one module for each place they live.

Every module has one `add(shell)`, which registers its routes on `shell.app`.
Registered there rather than on a router that is then included, so that a test
walking `app.routes` sees each of them.
"""

from __future__ import annotations

from . import admin, api, linked, members, profile, session, setup


def add(shell) -> None:
    for module in (setup, session, profile, members, admin, linked, api):
        module.add(shell)
