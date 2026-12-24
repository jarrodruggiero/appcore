"""The shared builders, with the demo's own word for a tenant."""

from __future__ import annotations

from appcore.shell.testing import (  # noqa: F401
    PASSWORD,
    PASSWORD_HASH,
    add_member,
    do_setup,
    make_login,
    make_tenant,
    make_user,
    pre_auth_csrf,
    reading,
    session_csrf,
)

make_garden = make_tenant
