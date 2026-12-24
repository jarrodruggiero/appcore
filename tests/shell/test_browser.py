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
    "a word broken in two":
        "<button style='width:70px;overflow-wrap:anywhere'>Disconnect</button>",
    "popups off screen":
        "<details class='menu' style='position:relative;width:60px'><summary>m</summary>"
        "<div style='position:absolute;right:40px;width:300px'>x</div></details>",
}


@pytest.mark.visual
@pytest.mark.parametrize("fault", PLANTED)
def test_the_probe_sees(fault):
    for size, report in browser.measured(PAGE.format(PLANTED[fault])).items():
        found = browser.faults(report)
        assert any(one.startswith(fault) for one in found), (size, found)


@pytest.mark.visual
def test_a_page_with_nothing_wrong_has_nothing_to_report():
    page = PAGE.format("<table><tr><td>a</td><td>b</td></tr></table>"
                       "<div class='panel'><button>In its card</button></div>"
                       "<p><button>Below it</button>"
                       "<button style='width:70px'>Two-factor codes</button></p>")
    assert [browser.faults(one) for one in browser.measured(page).values()] == [[], []]
