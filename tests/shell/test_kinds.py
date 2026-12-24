"""A form that shows only the chosen kind's fields, in a real browser."""

from __future__ import annotations

import pytest

from appcore.shell.testing import browser

PAGE = """<!doctype html><html><body><form>
<select name="kind" data-shows-kinds>
  <option value="split" selected>Split</option><option value="merger">Merger</option></select>
<label id="ratio" data-kinds="split"><input name="ratio" value="2"></label>
<label id="cash" data-kinds="merger sale"><input name="cash" value="9"></label>
<label id="both" data-kinds="split merger"><select name="who"><option value="a">a</option></select></label>
<input name="note" value="n"></form>
<script src="/static/kinds.js"></script></body></html>"""

SCRIPT = """
var seen = [], pick = document.querySelector("[name=kind]");
var look = function () {
  seen.push({hidden: ["ratio", "cash", "both"].filter(function (id) {
               return document.getElementById(id).hidden; }),
             sent: Array.from(new FormData(document.forms[0]).keys())});
};
look();
pick.value = "merger"; pick.dispatchEvent(new Event("change", {bubbles: true})); look();
pick.value = "split"; pick.dispatchEvent(new Event("change", {bubbles: true})); look();
var pre = document.createElement("pre");
pre.id = "result"; pre.textContent = JSON.stringify(seen); document.body.appendChild(pre);
"""


@pytest.mark.visual
def test_only_the_chosen_kinds_fields_show_and_are_sent():
    split = {"hidden": ["cash"], "sent": ["kind", "ratio", "who", "note"]}
    merger = {"hidden": ["ratio"], "sent": ["kind", "cash", "who", "note"]}
    assert browser.answer(browser.standalone(PAGE, script=SCRIPT)) == [split, merger, split]
