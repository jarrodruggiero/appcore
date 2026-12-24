"""A link that acts looks like a button, and is one element.

style.md used to say to wrap such a link around a `<button>`. That is invalid
HTML: each control took two tab stops, and the link and the button could be
named differently. The rule is `a.button` now, with the button's variants, and
it has to look like the button beside it: the browser test lays the two side by
side in every place a link drawn as a button sits, and compares what is drawn.
(No template putting a button inside a link is one of the guards.)
"""

from __future__ import annotations

import json

import pytest

from appcore.shell.testing import browser

STYLE = (browser.SHELL_STATIC / "style.css").read_text(encoding="utf-8")


# (name, around, classes, label). `around` has one {} where the control goes:
# every place a link drawn as a button sits, beside a <button> in the same
# place, so a rule written for one and not the other shows up here.
CASES = [
    *[(f"plain {classes}".strip(), "{}", classes, "Go")
      for classes in ("", "secondary", "secondary small", "primary", "danger", "danger small")],
    ("menu actions",
     '<div class="menuactions">{}<form><button class="secondary" type="submit">Log out'
     "</button></form></div>", "secondary", "Settings"),
    ("range bar", '<div class="calhead"><h1>Build a chart</h1><div class="rangebar">{}</div></div>',
     "", "&larr; Charts"),
    ("page actions",
     '<div class="pagehead"><div><h1>Charts</h1></div><div class="headside"><div class="headactions">'
     '<form><button type="submit" class="secondary">Refresh prices</button></form>{}'
     '<button type="button" class="primary">Record trade</button></div></div></div>',
     "secondary", "View charts"),
    ("page primary", '<div class="pagehead"><h1>Charts</h1><div class="headactions">{}</div></div>',
     "primary", "+ Add a chart"),
    ("commit bar", '<div class="commitbar"><button type="submit">Save trade</button>{}</div>',
     "secondary", "Cancel"),
    ("table tools",
     '<section><h2 class="tablehead">Holdings <span class="tabletools">{}</span></h2></section>',
     "secondary small", "Manage holdings"),
    ("section heading", '<h2 class="sectionhead">Ledger {}</h2>', "secondary", "Record a trade"),
    ("table row", '<table><tbody><tr><td>ACME</td><td class="num">{}</td></tr></tbody></table>',
     "secondary small", "Edit"),
    ("calendar",
     '<section class="calpanel"><header class="calbar"><h2>October 2026</h2>'
     '<div class="calnav">{}</div></header></section>', "", "&larr;"),
    ("upcoming", '<div class="upactions">{}<form><button type="submit">Skip</button></form></div>',
     "secondary", "Record buy"),
    ("empty garden",
     '<div class="firstrun"><div class="commitbar"><button type="button" class="primary">'
     "Record a trade</button>{}</div></div>", "secondary", "Import from your broker"),
]

DRAWN = ["background-color", "background-image", "color", "border-top-width",
         "border-top-style", "border-top-color", "border-radius", "padding-top",
         "padding-right", "padding-bottom", "padding-left", "font-size", "font-weight",
         "font-family", "line-height", "letter-spacing", "text-decoration-line", "text-align",
         "box-shadow", "cursor", "vertical-align", "filter"]

PROBE = """
<script>
window.addEventListener("load", function () {
  var drawn = DRAWN, out = {};
  document.querySelectorAll(".case").forEach(function (box) {
    var probe = box.querySelector("[data-probe]"), style = getComputedStyle(probe);
    var at = probe.getBoundingClientRect(), from = box.getBoundingClientRect();
    var seen = {};
    drawn.forEach(function (name) { seen[name] = style.getPropertyValue(name); });
    // Where it sits and how much room it takes, inside a box of its own: a
    // margin or a line height that differs moves these.
    seen.box = [Math.round(at.left - from.left), Math.round(at.top - from.top),
                Math.round(at.width), Math.round(at.height), Math.round(from.height)];
    out[box.id] = seen;
  });
  var pre = document.createElement("pre");
  pre.id = "result";
  pre.textContent = JSON.stringify(out);
  document.body.appendChild(pre);
});
</script>
"""


def _page() -> str:
    cases = []
    for i, (_name, around, classes, label) in enumerate(CASES):
        drawn = {"button": f'<button type="button" class="{classes}" data-probe>{label}</button>',
                 "link": f'<a class="button {classes}" href="#" data-probe>{label}</a>'}
        cases += [f'<div class="case" id="{kind}-{i}">{around.format(markup)}</div>'
                  for kind, markup in drawn.items()]
    return ("<!doctype html><html><head><meta charset='utf-8'><style>" + STYLE
            + "</style></head><body>" + "".join(cases)
            + PROBE.replace("DRAWN", json.dumps(DRAWN)) + "</body></html>")


@pytest.mark.visual
@pytest.mark.parametrize("width", [1400, 412])
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_a_link_drawn_as_a_button_looks_like_a_button(width, theme):
    drawn = browser.answer(_page().replace("<body>", f'<body data-theme="{theme}">', 1), width)

    differences = {
        name: {key: (drawn[f"button-{i}"][key], drawn[f"link-{i}"][key])
               for key in drawn[f"button-{i}"]
               if drawn[f"button-{i}"][key] != drawn[f"link-{i}"][key]}
        for i, (name, *_rest) in enumerate(CASES)}

    assert {name: diff for name, diff in differences.items() if diff} == {}


@pytest.mark.visual
@pytest.mark.parametrize("width", [1400, 412])
def test_the_account_menus_two_actions_are_one_width(width):
    """Settings is a link and Log out a form's button. In a flex row the link's
    padding grew along with it, and it came out wider."""
    page = ("<!doctype html><html><head><meta charset='utf-8'><style>" + STYLE
            + "</style></head><body><div class='menuactions'>"
            + '<a class="button secondary" href="#">Settings</a>'
            + '<form><button class="secondary" type="submit">Log out</button></form></div>'
            + "<script>window.addEventListener('load', function () {"
            + "var pre = document.createElement('pre'); pre.id = 'result';"
            + "pre.textContent = JSON.stringify(Array.from("
            + "document.querySelectorAll('.menuactions > *'), function (el) {"
            + "return Math.round(el.getBoundingClientRect().width); }));"
            + "document.body.appendChild(pre); });</script></body></html>")

    settings, log_out = browser.answer(page, width)

    assert settings == log_out
