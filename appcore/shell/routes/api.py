"""/api/v1: what every app answers to a key.

One endpoint, the one a client needs before any other: which of them this key
reaches. The rest are the app's own, each opening with `auth.api_session` —
/api/ is public to the login middleware, so one that does not is open to anybody.

Append-only throughout the suite: a client records and reads, and changes nothing
already there — stocktake decisions.md #88.
"""

from __future__ import annotations

from fastapi import Request

from .. import auth
from ..tables import WRITE_ROLES


def add(shell) -> None:
    words = shell.words

    @shell.app.get(f"/api/v1/{words.collection}", tags=["api"])
    def reached(request: Request) -> dict:
        """What this key reaches now, and what it may do in each: how a client
        learns the ids to pass. One it was given but whose creator has since lost
        access is left out, as it would refuse every call."""
        with auth.api_session(request, choose=False) as (access, db):
            key = access.key
            return {words.collection: [
                {"id": tenant.id, "name": tenant.name,
                 "access": "read,write" if key.can_write and role in WRITE_ROLES else "read"}
                for tenant, role in auth.key_reach(db, key) if role is not None
            ]}
