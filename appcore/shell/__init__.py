"""The shell every app in the suite wears: accounts, sign-in, sharing, settings,
setup and the chrome around them.

Opt-in, as `appcore[shell]`. An app names what it shares out, declares its own
settings and pages, and gets the rest:

    tables = declare("plan", tenant=PlanColumns)              # models.py
    shell = Shell(key="innings", name="Innings", ...)         # main.py

Nothing here knows what an app is FOR. A screen, setting or table goes in here
when every app needs it and none would want it different; anything else belongs
to the app — docs/what-belongs-here.md.
"""

from __future__ import annotations

from .branding import Brand
from .configfile import Option
from .features import Feature
from .links import LinkError, Sibling
from .navigation import NavItem
from .shell import Shell, allow_write, require_admin, require_owner, require_write
from .wording import Words, plural

__all__ = [
    "Brand", "Feature", "LinkError", "NavItem", "Option", "Shell", "Sibling", "Words",
    "allow_write", "plural", "require_admin", "require_owner", "require_write",
]
