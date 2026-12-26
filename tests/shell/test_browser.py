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
    "a box with no style": "<form><label>Name <input name='name'></label></form>",
    "a list too narrow for what is chosen":
        "<select style='width:50px'><option>fortnightly</option></select>",
    "figures of two sizes side by side":
        "<div class='tiles'><p class='tile'><b class='big' style='font-size:20px'>67</b></p>"
        "<p class='tile'><b class='big' style='font-size:15px'>$1,234</b></p></div>",
}
# Too narrow for the two words together in any font: a runner has its own.
SPLIT_BADGE = "<p style='width:30px'>Windows <span class='badge'>this one</span></p>"
SQUEEZED = ("<div class='tablewrap'><table><tr><td style='width:20px;overflow-wrap:anywhere'>"
            "reinvest</td></tr></table></div>")
# It has no size until the menu is open.
IN_A_MENU = ("<details class='menu' style='position:relative;margin-left:30%'><summary>m</summary>"
             "<div style='position:absolute;width:60px;overflow-wrap:anywhere'>"
             "<button style='width:50px'>Disconnect</button></div></details>")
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
@pytest.mark.parametrize("page, label", [
    (SPLIT_BADGE, "this one"), (SQUEEZED, "reinvest"), (IN_A_MENU, "Disconnect")])
def test_other_labels_can_be_in_two(page, label):
    for report in browser.measured(PAGE.format(page)).values():
        assert browser.faults(report) == [f"a label broken in two: {label}"]


# Each looks like one of the faults above, and isn't.
NO_FAULT = {
    "a row stacked for a phone":
        "<table><tr style='display:block'><td style='display:block;height:40px'>a</td>"
        "<td style='display:block;height:20px'>b</td></tr></table>",
    "a button for Enter, clipped from view":
        "<button style='position:absolute;width:1px;height:1px;overflow:hidden;"
        "clip-path:inset(50%)'>Save</button>"
        "<div class='panel' style='height:90px'>a card</div>",
    "a long path in a table":
        "<div class='tablewrap'><table><tr><td style='width:20px;overflow-wrap:anywhere'>"
        "sqlite-at/databases_of_the_app.db</td></tr></table></div>",
    "a long word in a table":
        "<div class='tablewrap'><table><tr><td style='width:20px;overflow-wrap:anywhere'>"
        "Superannuation</td></tr></table></div>",
    "a dialog over the page":
        "<div class='panel' style='height:300px'>a card</div>"
        "<dialog open style='top:290px;margin:0;padding:0;border:0'>"
        "<div class='panel' style='height:90px'>a form</div>"
        "<p><button>Close</button></p></dialog>",
    "a narrow list, with a long line in it that isn't chosen":
        "<select style='width:60px'><option>AUD</option><option>fortnightly</option></select>",
    "a list with room for the start of somebody's long name":
        "<select style='width:200px'><option>Harbour Bank, the account for the kitchen"
        "</option></select>",
    "an arrow, smaller than the figure it goes with":
        "<div class='tiles'><p class='tile'><b class='big'><small class='dir'>▲</small>$1,234</b></p>"
        "<p class='tile'><b class='big'>67</b></p></div>",
}


@pytest.mark.visual
@pytest.mark.parametrize("page", NO_FAULT)
def test_the_probe_passes(page):
    reports = browser.measured(PAGE.format(NO_FAULT[page]))
    assert {size: browser.faults(report) for size, report in reports.items()} == {
        size: [] for size in browser.WIDTHS}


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
