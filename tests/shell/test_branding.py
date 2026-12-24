"""The marks are drawn from one place, so a redraw cannot reach the top bar and
miss the tab."""

from __future__ import annotations

import re
from pathlib import Path
from xml.etree import ElementTree

import pytest

from appcore.shell import Brand
from appcore.shell.branding import (
    ACCENT_DARK,
    ACCENT_LIGHT,
    GROUND_DARK,
    GROUND_LIGHT,
    write_files,
)
from appcore.shell.letters import LETTERS
from appcore.shell.testing.browser import find_chrome

BRAND = Brand(name="Demo", mark='<path class="top" d="M4 20h16"/><path d="M12 20V8"/>')


def test_the_favicon_is_a_picture_in_both_modes():
    icon = BRAND.icon_svg()
    ElementTree.fromstring(icon)
    assert BRAND.mark in icon
    assert ACCENT_LIGHT in icon and ACCENT_DARK in icon and "prefers-color-scheme: dark" in icon


def test_the_name_is_drawn_and_not_typed():
    """Letters as paths, so that no page needs the font."""
    word = BRAND.wordmark_svg()
    assert word.count("<path") == len("demo")
    assert "<text" not in word and "demo" not in re.sub(r'class="[^"]*"', "", word)


def test_a_wider_name_gets_a_wider_box_and_the_same_height():
    def box(name):
        return [float(n) for n in re.search(r'viewBox="([^"]+)"', Brand(
            name=name, mark="").wordmark_svg())[1].split()]
    short, long = box("dues"), box("stocktake")
    assert long[2] > short[2] and long[3] == short[3]


@pytest.mark.parametrize("name", ["stocktake", "sundries", "innings", "dues"])
def test_every_name_in_the_suite_can_be_drawn(name):
    assert set(name) <= set(LETTERS)


def test_a_banner_has_the_ground_of_its_mode():
    assert GROUND_LIGHT in BRAND.banner_html(dark=False)
    assert GROUND_DARK in BRAND.banner_html(dark=True)


def test_without_a_browser_only_the_icon_is_written(tmp_path):
    (tmp_path / "app/static").mkdir(parents=True)
    assert write_files(BRAND, tmp_path, None) == ["app/static/icon.svg"]
    assert (tmp_path / "app/static/icon.svg").read_text() == BRAND.icon_svg()


@pytest.mark.visual
def test_the_pictures_are_drawn_by_one(tmp_path):
    chrome = find_chrome()
    if chrome is None:
        pytest.skip("no headless Chrome on this machine")
    (tmp_path / "app/static").mkdir(parents=True)
    written = write_files(BRAND, tmp_path, chrome)
    assert len(written) == 4
    for one in written[1:]:
        assert (tmp_path / one).read_bytes().startswith(b"\x89PNG"), one


def test_the_demos_own_icon_is_the_one_its_brand_draws(app_shell):
    """What an app's own test says about its icon."""
    drawn = Path(app_shell.app_dir / "static" / "icon.svg").read_text(encoding="utf-8")
    assert drawn == app_shell.brand.icon_svg()
