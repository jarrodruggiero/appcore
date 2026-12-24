"""Buttons that destroy something look like it.

`button.danger` only coloured the label, so a destructive button was the
default purple with red text on it: the look of a primary action. Test users
read it as one. It is solid red with white text now. (That every button that
deletes something carries the class is one of the guards.)
"""

from __future__ import annotations

import re

import pytest

from appcore.shell.testing import browser

CSS = (browser.SHELL_STATIC / "style.css").read_text(encoding="utf-8")
def _luminance(hex_colour: str) -> float:
    channels = [int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
              for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(a: str, b: str) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _theme_blocks() -> dict[str, str]:
    """The light tokens, and the two ways of asking for dark."""
    light = CSS[CSS.index(":root {"):]
    dark_auto = CSS[CSS.index('body[data-theme="auto"] {'):]
    dark = CSS[CSS.index('body[data-theme="dark"] {'):]
    return {name: block[:block.index("}")]
            for name, block in (("light", light), ("auto dark", dark_auto),
                                ("dark", dark))}


@pytest.mark.parametrize("theme", ["light", "auto dark", "dark"])
def test_white_reads_on_the_danger_red_in_every_theme(theme):
    """WCAG AA for body text, 4.5:1. The dark theme's `--down` (#ef4444) is
    only 3.8:1 behind white, which is why the button has its own token."""
    found = re.search(r"--danger:\s*(#[0-9a-fA-F]{6})", _theme_blocks()[theme])
    assert found, f"no --danger colour in the {theme} theme"
    assert _contrast(found.group(1), "#ffffff") >= 4.5, found.group(1)


def test_the_danger_button_is_solid_red_with_white_text():
    rule = re.search(r"\nbutton\.danger, a\.button\.danger\s*\{([^}]*)\}", CSS)
    assert rule, "no button.danger rule"
    assert re.search(r"background:\s*var\(--danger\)", rule.group(1)), rule.group(1)
    assert re.search(r"color:\s*#fff(fff)?\b", rule.group(1)), rule.group(1)


