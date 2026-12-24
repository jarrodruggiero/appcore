"""What the test kit makes of a page: the words, as somebody reads them."""

from __future__ import annotations

from types import SimpleNamespace

from appcore.shell.testing import alert, said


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
