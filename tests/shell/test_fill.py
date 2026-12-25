"""A form that a file fills in: choosing one sends it, in a real browser."""

from __future__ import annotations

import pytest

from appcore.shell.testing import browser

PAGE = """<!doctype html><html><body><form id="one" method="post" action="/people">
<input name="name" value="Kit">
<input name="born" required>
<input type="file" name="file" data-fills="/people/fill">
<button type="submit" id="save">Save</button></form>
<script src="/static/fill.js"></script></body></html>"""

SCRIPT = """
var sent = [], form = document.getElementById("one"), chooser = form.elements.file;
form.addEventListener("submit", function (event) {
  event.preventDefault();
  var by = event.submitter, data = new FormData(form, by);
  sent.push({to: new URL(by.formAction).pathname, as: by.formEnctype, name: data.get("name"),
             file: data.get("file").name, seen: by.offsetParent !== null});
});
var change = function (files) {
  var held = new DataTransfer();
  files.forEach(function (name) { held.items.add(new File(["x"], name)); });
  chooser.files = held.files;
  chooser.dispatchEvent(new Event("change", {bubbles: true}));
};
change(["pay.xlsx"]);
var left = {chosen: chooser.files.length, buttons: form.querySelectorAll("button").length};
change([]);
form.elements.name.dispatchEvent(new Event("change", {bubbles: true}));
var pre = document.createElement("pre");
pre.id = "result"; pre.textContent = JSON.stringify({sent: sent, left: left});
document.body.appendChild(pre);
"""


@pytest.mark.visual
def test_choosing_a_file_sends_the_form_to_what_reads_it():
    """Though a box that has to be filled in is still empty. Nothing is left behind:
    Enter presses the first submit button, which has to stay the one that saves."""
    assert browser.answer(browser.standalone(PAGE, script=SCRIPT)) == {
        "sent": [{"to": "/people/fill", "as": "multipart/form-data", "name": "Kit",
                  "file": "pay.xlsx", "seen": False}],
        "left": {"chosen": 0, "buttons": 1}}
