"""What the test kit makes of a page: the words, as somebody reads them."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from appcore.shell.testing import alert, said
from appcore.shell.testing.walk import _printed_well, misprinted


def page(markup: str) -> SimpleNamespace:
    return SimpleNamespace(text=f"<nav>Garden</nav><main>{markup}</main>")


def test_a_page_is_read_as_somebody_would():
    assert said(page("<h1>Beds</h1>\n  <p>It&#39;s  dry</p>")) == "Beds It's dry"


def test_two_cells_are_two_words_and_a_word_in_bold_is_part_of_one():
    """`Taxable income84,548` was how a table read, and no test could say otherwise."""
    assert said(page("<table><tr><td>Picked</td><td>$1,<b>200</b></td></tr></table>")) \
        == "Picked $1,200"


def test_a_script_is_not_something_a_page_says():
    assert said(page("<style>p { color: red }</style><p>Dry</p><script>var wet = 1;</script>")) \
        == "Dry"


def test_what_is_wrong_is_read_on_its_own():
    assert alert(page('<p role="alert" class="panel error">Name: <b>too long</b></p>')) \
        == "Name: too long"
    assert alert(page("<p>Dry</p>")) == ""


@pytest.mark.parametrize("found, markup", [
    ("You have $1,200 left", "<p>You have $1,200 left</p>"),
    ("£40", "<p>That is <b>£40</b></p>"),
    ("of $900", '<p><span class="m">$5<br></span> of $900</p>'),
    ("1,200.50", "<table><tr><th>Bed</th><th>Cost (AUD)</th></tr>"
                 "<tr><td>North</td><td><input>1,200.50</td></tr></table>"),
    ("▼ 40", "<table><tr><th colspan=\"2\">Bed</th><th>Cost (AUD)</th></tr>"
             "<tr><td>North</td><td>3</td><td>▼ 40</td></tr></table>")])
def test_a_figure_nothing_blurs_is_found(found, markup):
    assert misprinted(markup) == [f"{found}: it would show on a page left idle"]


def test_a_symbol_is_in_the_heading_or_the_cell_and_not_both():
    def cell(inside: str) -> list[str]:
        return misprinted("<table><tr><th>Bed</th><th>Cost (AUD)</th></tr>"
                          f"<tr><td>North</td><td>{inside}</td></tr></table>")

    assert cell('▼ <span class="m">$40</span>') == [
        "▼ $40: its heading says which money it is"]
    assert cell('▼ <span class="m">40</span>') == []
    # In a sentence it is the only thing that says so.
    assert cell('Paid <span class="m">$40</span>, and the rest is owing') == []


@pytest.mark.parametrize("markup", [
    '<p>You have <span class="m">$1,200</span> left</p>',
    '<details class="tip menu"><p>Seed is about $4 a packet</p></details>',
    '<script>var cost = "$4";</script><p>40 beds in 2026</p>',
    # A number that is not money, beside one that is, and words under its heading.
    "<table><tr><th>Beds</th><th>Cost (AUD)</th></tr>"
    '<tr><td>3</td><td><input value="7"><span class="m">40</span> for 12 months</td></tr></table>',
    # The next table's columns are its own.
    "<table><tr><th>Cost (AUD)</th></tr></table><table><tr><td>3</td></tr></table>"])
def test_a_figure_that_blurs_or_is_nobodys_is_not(markup):
    assert misprinted(markup) == []


@pytest.mark.parametrize("body", [
    "<p>{{ bed.name }}</p>", "<td> None </td>", '<input value="None">', "<p>That is $40</p>"])
def test_opening_a_page_reads_it_as_well(body):
    def answer(text: str) -> SimpleNamespace:
        return SimpleNamespace(status_code=200, text=text, headers={"content-type": "text/html"})

    _printed_well(answer("<p>None yet</p>"), "/beds")
    with pytest.raises(AssertionError, match="/beds"):
        _printed_well(answer(body), "/beds")
