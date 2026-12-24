"""A headline figure and the line under it, for a page whose tiles depend on what
there is to say. `_tiles.html` draws them.

    Tile("Money lasts", "Past 95", "In a poor run, to 84")
    Tile("Against the plan", whole_html(4200), "About 3 months ahead", way=4200)
"""

from __future__ import annotations

from dataclasses import dataclass

from markupsafe import Markup


@dataclass(frozen=True)
class Tile:
    label: str
    big: str | Markup
    sub: str | Markup = ""
    # Which way it went: above nothing is an up arrow, below nothing a down one.
    way: float = 0.0
