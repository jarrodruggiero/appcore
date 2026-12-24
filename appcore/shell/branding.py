"""An app's name and mark, drawn from one place.

One system for the suite, so four unrelated drawings look like one hand: a 24
grid stroked at 2 with round joins, exactly ONE element carrying `class="top"`
for the accent, and the name in lowercase IBM Plex Sans Condensed SemiBold.

`Brand` is what a page draws from. `write_files` makes the few that cannot be
drawn by a page — the favicon and the README's banners — so that a redraw cannot
reach the top bar and miss the tab. An app's own test calls `icon_svg` and
compares it with the file, which is how a forgotten run is noticed.

The accent came from simulating deuteranopia rather than from taste: green and
red are spent on gain and loss, and most of what is left reads as one of them.
Simulate before changing it.
"""

from __future__ import annotations

import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from markupsafe import Markup

from .letters import KERNING, LETTERS

# Standalone files (the favicon, a banner) render outside a page and cannot read
# its custom properties, so they carry their own colours.
INK_LIGHT, INK_DARK = "#1a1d29", "#e7eaf4"
ACCENT_LIGHT, ACCENT_DARK = "#4338ca", "#8b83f0"
GROUND_LIGHT, GROUND_DARK = "#eef0f7", "#0d1018"

# Room around the letters, and how far down the box goes: the baseline is at 140.
_MARGIN, _DEPTH = 12, 146


@dataclass(frozen=True)
class Brand:
    name: str           # "Innings"
    mark: str           # what is inside the 24 grid
    tagline: str = ""   # one line, for the README and the repository

    def mark_svg(self, css_class: str = "brandmark") -> Markup:
        """The mark, taking its colours from the page."""
        return Markup(f'<svg viewBox="0 0 24 24" class="{css_class}" aria-hidden="true">'
                      f"{self.mark}</svg>")

    def wordmark_svg(self, css_class: str = "brandword") -> Markup:
        """The name, as paths. The box is the same depth for every name and a
        descender hangs out of it, so two apps' letters are the same size and sit
        on the same line."""
        letters, x = [], 0.0
        word = self.name.lower()
        for at, letter in enumerate(word):
            advance, path = LETTERS[letter]
            letters.append(f'<g transform="translate({x:g} 0)"><path d="{path}"/></g>')
            x = round(x + advance + KERNING.get(word[at:at + 2], 0), 2)
        box = f"{-_MARGIN} {-_MARGIN} {round(x) + 2 * _MARGIN} {_DEPTH + 2 * _MARGIN}"
        return Markup(f'<svg viewBox="{box}" class="{css_class}" style="overflow:visible" '
                      f'aria-hidden="true">{"".join(letters)}</svg>')

    def icon_svg(self) -> str:
        """The favicon. It follows the browser's theme, not the app's."""
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" role="img" '
            f'aria-label="{self.name}">\n'
            "  <style>\n"
            f"    svg {{ fill: none; stroke: {INK_LIGHT}; stroke-width: 2;\n"
            "          stroke-linecap: round; stroke-linejoin: round; }\n"
            f"    .top {{ stroke: {ACCENT_LIGHT}; }}\n"
            "    @media (prefers-color-scheme: dark) {\n"
            f"      svg {{ stroke: {INK_DARK}; }}\n"
            f"      .top {{ stroke: {ACCENT_DARK}; }}\n"
            "    }\n"
            "  </style>\n"
            f"  {self.mark}\n</svg>\n")

    def tile_html(self) -> str:
        """The mark on its ground, 512 square: a phone's home screen, a listing."""
        return _document(512, 512, GROUND_LIGHT, "", (
            '<svg viewBox="-2 -2 28 28" style="width:512px;height:512px;fill:none;'
            f"stroke:{INK_LIGHT};stroke-width:2;stroke-linecap:round;"
            f'stroke-linejoin:round"><style>.top{{stroke:{ACCENT_LIGHT}}}</style>'
            f"{self.mark}</svg>"))

    def banner_html(self, *, dark: bool) -> str:
        """A README banner: mark and name side by side, on a flat ground."""
        ink, accent, ground = ((INK_DARK, ACCENT_DARK, GROUND_DARK) if dark
                               else (INK_LIGHT, ACCENT_LIGHT, GROUND_LIGHT))
        return _document(1200, 260, ground, f"""
            .brandmark {{ width: 104px; height: 104px; fill: none; stroke: {ink};
                          stroke-width: 2; stroke-linecap: round; stroke-linejoin: round }}
            .brandmark .top {{ stroke: {accent} }}
            .brandword {{ height: 80px; width: auto; fill: {ink} }}""",
            self.mark_svg() + self.wordmark_svg())


def _document(width: int, height: int, ground: str, css: str, body: str) -> str:
    return (f'<!doctype html><html><head><meta charset="utf-8"><style>'
            f"html,body{{margin:0;width:{width}px;height:{height}px;background:{ground};"
            f"display:flex;align-items:center;justify-content:center;gap:28px}}"
            f"svg{{display:block}}{css}</style></head><body>{body}</body></html>")


def write_files(brand: Brand, root: Path, chrome: str | None) -> list[str]:
    """Everything drawn to disk, under an app's repository. `chrome` is a
    headless Chrome to draw the PNGs with; without one only the SVG is written."""
    static, assets = root / "app/static", root / "docs/assets"
    (static / "icon.svg").write_text(brand.icon_svg(), encoding="utf-8")
    written = ["app/static/icon.svg"]
    if chrome is None:
        return written
    assets.mkdir(parents=True, exist_ok=True)
    for html, out, width, height in (
        (brand.tile_html(), static / "icon.png", 512, 512),
        (brand.banner_html(dark=False), assets / "wordmark-light.png", 1200, 260),
        (brand.banner_html(dark=True), assets / "wordmark-dark.png", 1200, 260),
    ):
        with tempfile.TemporaryDirectory() as folder:
            page = Path(folder) / "page.html"
            page.write_text(html, encoding="utf-8")
            subprocess.run(
                [chrome, "--headless", "--disable-gpu", "--hide-scrollbars",
                 f"--window-size={width},{height}", "--virtual-time-budget=2000",
                 f"--screenshot={out}", page.as_uri()],
                check=True, capture_output=True)
        written.append(str(out.relative_to(root)))
    return written
