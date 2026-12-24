"""The page probe, shown one of each fault it looks for."""

from __future__ import annotations

import pytest

from appcore.shell.testing import browser

PAGE = "<!doctype html><html><body style='margin:0'>{}</body></html>"
PLANTED = {
    "past the edge": "<div style='width:3000px;height:5px'>x</div>",
    "text outside its box":
        "<div class='tile' style='width:40px;white-space:nowrap'>far too long for it</div>",
    "a cell that does not fill its row":
        "<table><tr><td style='height:90px'>a</td>"
        "<td class='rowactions' style='display:flex'>b</td></tr></table>",
    "a button against a card":
        "<div class='panel' style='height:90px'>a card</div><button>Not in it</button>",
    "two cards with no gap":
        "<div class='tablewrap' style='height:90px'>a table</div>"
        "<form class='panel' style='height:90px'>a form</form>",
    "a label broken in two":
        "<button style='width:50px;overflow-wrap:anywhere'>Disconnect</button>",
    "popups off screen":
        "<details class='menu' style='position:relative;width:60px'><summary>m</summary>"
        "<div style='position:absolute;right:40px;width:300px'>x</div></details>",
    "a button out of sight":
        "<div class='tablewrap' style='overflow-x:auto;width:300px'><table><tr>"
        "<td><div style='width:290px'>a</div></td><td><button>Sign out</button></td>"
        "</tr></table></div>",
    "one column hiding the rest":
        "<div class='tablewrap' style='overflow-x:auto'><table><tr>"
        "<td><div style='width:400px'>a long name</div></td><td>1,234</td></tr></table></div>",
}
# Too narrow for the two words together in any font: a runner has its own.
SPLIT_BADGE = "<p style='width:30px'>Windows <span class='badge'>this one</span></p>"
# The rest are faults at every size. A table may scroll on a phone, and that second
# one has room for both of its columns on a desk.
ONLY_AT = {"a button out of sight": {"desktop", "laptop"},
           "one column hiding the rest": {"phone"}}


@pytest.mark.visual
@pytest.mark.parametrize("fault", PLANTED)
def test_the_probe_sees(fault):
    reports = browser.measured(PAGE.format(PLANTED[fault]))
    found = {size: browser.faults(report) for size, report in reports.items()}
    seen = {size for size in found if any(one.startswith(fault) for one in found[size])}
    assert seen == ONLY_AT.get(fault, set(browser.WIDTHS)), found


@pytest.mark.visual
def test_a_badge_over_two_lines_is_a_label_in_two():
    for report in browser.measured(PAGE.format(SPLIT_BADGE)).values():
        assert browser.faults(report) == ["a label broken in two: this one"]


@pytest.mark.visual
def test_a_page_with_nothing_wrong_has_nothing_to_report():
    page = PAGE.format("<table><tr><td>a</td><td>b</td></tr></table>"
                       "<div class='panel'><button>In its card</button>"
                       "<div class='panel' style='margin:9px'>and a card in it</div></div>"
                       "<p>Windows <span class='badge'>this one</span></p>"
                       "<p><button>Below it</button>"
                       "<button style='width:70px'>Two-factor codes</button></p>"
                       "<div class='tablewrap' style='overflow-x:auto'><table><tr>"
                       + "<td><div style='width:70px'>1</div></td>" * 9 +
                       "<td><button>Edit</button></td></tr></table></div>")
    assert [browser.faults(one) for one in browser.measured(page).values()] == [[], [], []]
