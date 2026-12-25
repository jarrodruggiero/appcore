"""Boxes side by side: whatever kind they are, their labels line up."""

from __future__ import annotations

import pytest

from appcore.shell.testing import browser

STYLE = (browser.SHELL_STATIC / "style.css").read_text(encoding="utf-8")
KINDS = ["<input value='Kit'>", "<input type='date'>", "<input type='number'>",
         "<input type='password'>", "<input type='file'>",
         "<select><option>Weekly</select>", "<output>1,234</output>"]
TOPS = """document.addEventListener("DOMContentLoaded", function () {
  document.title = "VC" + JSON.stringify(Array.from(document.querySelectorAll(".panel label > *"),
    function (box) { return Math.round(box.getBoundingClientRect().height * 10) / 10; }));
});"""


@pytest.mark.visual
def test_every_kind_of_box_is_as_tall_as_the_others(monkeypatch):
    monkeypatch.setattr(browser, "PROBE", TOPS)
    boxes = "".join(f"<label>One {kind}</label>" for kind in KINDS)
    page = (f"<!doctype html><html><head><style>{STYLE}</style></head>"
            f"<body><div class='panel'><div class='row'>{boxes}</div></div></body></html>")
    for width, heights in browser.measured(page).items():
        assert len(heights) == len(KINDS)
        assert max(heights) - min(heights) < 0.5, (width, heights)
