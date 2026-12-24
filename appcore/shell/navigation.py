"""Navigation: the places in the bar, and getting back to where you came from.

The bar is a list of small declarations rather than markup scattered through
the templates, so the order lives in one place.

Icons are inline SVG paths (24x24, stroked): no icon font, no external request,
and they inherit the accent colour. Adding a nav entry means adding a `path`,
and that is the whole job.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class NavItem:
    """One place in the bar.

    Two or three of these, and only for what is genuinely a destination:
    everything else goes beside what it acts on — stocktake decisions.md #27.
    """

    key: str
    label: str
    href: str
    path: str  # SVG path data, drawn in a 24x24 viewBox
    admin_only: bool = False


# The admin cog. Not in an app's list: it renders in the top bar's right-hand
# group with the profile menu, because it is app-level and must sit in the same
# place on every page rather than move with the page list.
ADMIN_ITEM = NavItem(
    "admin", "Admin", "/admin",
    "M12 2l8 4v6c0 5-3.5 8.5-8 10-4.5-1.5-8-5-8-10V6zM9 12l2 2 4-4")


def visible(items, ctx, hidden: set[str]) -> list[NavItem]:
    """The links this person can use, less what a switched-off feature owns
    (`hidden`) and less what they chose to hide themselves."""
    if ctx is not None and getattr(ctx.user, "nav_hidden", None):
        hidden = hidden | set(ctx.user.nav_hidden)
    return [item for item in items
            if item.key not in hidden
            and (not item.admin_only or (ctx and ctx.is_admin))]


def safe_path(where: str | None, fallback: str) -> str:
    """A path on this site, or the fallback. The open-redirect guard.

    "Starts with a slash" is not enough: `//evil.test` is a protocol-relative
    URL a browser follows straight off this site, and `/\\evil.test` is treated
    the same way by some. Both look like paths and neither is one.
    """
    if not where or not where.startswith("/"):
        return fallback
    if where.startswith("//") or where.startswith("/\\"):
        return fallback
    return where
