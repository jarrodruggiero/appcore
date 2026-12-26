"""What stands side by side lines up, and what is one thing is on one line."""

from __future__ import annotations

import pytest

from appcore.shell import twofactor
from appcore.shell.shell import whole_html
from appcore.shell.testing import browser
from appcore.shell.tiles import Tile

STYLE = (browser.SHELL_STATIC / "style.css").read_text(encoding="utf-8")
KINDS = ["<input value='Kit'>", "<input type='date'>", "<input type='number'>",
         "<input type='password'>", "<input type='file'>",
         "<select><option>Weekly</select>", "<output>1,234</output>"]
TALL = """document.addEventListener("DOMContentLoaded", function () {
  document.title = "VC" + JSON.stringify(Array.from(document.querySelectorAll(".tall"),
    function (box) { return Math.round(box.getBoundingClientRect().height * 10) / 10; }));
});"""


MIDDLES = """document.addEventListener("DOMContentLoaded", function () {
  function middle(box) { var at = box.getBoundingClientRect(); return at.top + at.height / 2; }
  document.title = "VC" + JSON.stringify(Array.from(document.querySelectorAll(".wizrail li"),
    function (step) { return Math.round(10 * (middle(step.querySelector(".wiznum"))
                                              - middle(step.querySelector(".wizlabel")))) / 10; }));
});"""


def seen(monkeypatch, script: str, body: str):
    monkeypatch.setattr(browser, "PROBE", script)
    page = f"<!doctype html><html><head><style>{STYLE}</style></head><body>{body}</body></html>"
    return browser.measured(page).items()


def as_tall_as_each_other(monkeypatch, body: str, count: int) -> None:
    for width, heights in seen(monkeypatch, TALL, body):
        assert len(heights) == count
        assert max(heights) - min(heights) < 0.5, (width, heights)


@pytest.mark.visual
def test_every_kind_of_box_is_as_tall_as_the_others(monkeypatch):
    boxes = "".join(f"<label>One {kind.replace('>', ' class=tall>', 1)}</label>" for kind in KINDS)
    as_tall_as_each_other(
        monkeypatch, f"<div class='panel'><div class='row'>{boxes}</div></div>", len(KINDS))


@pytest.mark.visual
def test_a_list_in_a_row_shows_what_is_chosen():
    """Four across a card, as on the profile of somebody with two gardens. The last goes
    under the rest before any of them is cut, however wide the card is."""
    lists = "".join(f"<label>One<select><option>{chosen}</option></select></label>" for chosen in (
        "Match my device", "Exchange time", "Icon + label", "Last opened"))
    cards = "".join(f"<div class='panel' style='max-width: {wide}rem; margin-bottom: 1rem'>"
                    f"<div class='row'>{lists}</div></div>" for wide in (34, 37, 40, 43))
    page = f"<!doctype html><html><head><style>{STYLE}</style></head><body>{cards}</body></html>"
    found = {width: browser.faults(report) for width, report in browser.measured(page).items()}
    assert found == {width: [] for width in browser.WIDTHS}


@pytest.mark.visual
def test_a_row_of_tiles_has_figures_of_one_size(shell):
    """An age and a sum of money, where there is room for neither at its full size."""
    tiles = shell.templates.env.from_string(
        '{% from "_tiles.html" import tiles %}{{ tiles(them) }}').render(them=[
            Tile("Lasts", "Past 95"), Tile("Worth", whole_html(1_234_567)),
            Tile("Ahead", whole_html(4_200), way=4_200), Tile("From", "67"), Tile("Owed", "—")])
    page = f"<!doctype html><html><head><style>{STYLE}</style></head><body>{tiles}</body></html>"
    assert "1,234,567" in page
    found = {width: browser.faults(report) for width, report in browser.measured(page).items()}
    assert found == {width: [] for width in browser.WIDTHS}


@pytest.mark.visual
def test_a_rows_button_is_on_one_line_link_or_not(monkeypatch):
    """Where the row is too narrow for its words, they wrap and the button does not."""
    as_tall_as_each_other(monkeypatch, """
      <div class="tablewrap" style="width: 9rem"><table><tr>
        <td class="words">The bed by the back fence</td>
        <td class="rowactions"><button class="tall small">Pick them</button></td>
        <td class="rowactions"><a class="button small tall">Pick them</a></td>
      </tr></table></div>""", 2)


@pytest.mark.visual
def test_a_recovery_code_is_on_one_line(monkeypatch):
    """One broken in two is copied out in two. The first is one letter, so one line."""
    codes = "".join(f"<li><code class='tall'>{code}</code></li>"
                    for code in ("W", *["WWWWW-WWWWW-WWWWW"] * twofactor.RECOVERY_CODE_COUNT))
    as_tall_as_each_other(monkeypatch, f"<div class='panel'><ul class='codes'>{codes}</ul></div>",
                          twofactor.RECOVERY_CODE_COUNT + 1)


@pytest.mark.visual
def test_a_steps_name_is_level_with_its_number(monkeypatch):
    """In the setup's list of steps, where only one passed over has a second line."""
    steps = "".join(f"<li><span class='wiznum'>{n}</span><span class='wizlabel'>{name}</span></li>"
                    for n, name in enumerate(("Welcome", "Your account", "Finish"), start=1))
    for width, off in seen(monkeypatch, MIDDLES, f"<ol class='wizrail'>{steps}</ol>"):
        assert len(off) == 3
        assert max(map(abs, off)) < 1, (width, off)
