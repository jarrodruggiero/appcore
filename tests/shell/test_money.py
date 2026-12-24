"""An amount of money, out to a page and back in from a form."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import Column, Numeric

from appcore.shell import money
from appcore.shell.shell import covered

PRICE = Column("price", Numeric(12, 2))


@pytest.mark.parametrize("value, currency, said", [
    (Decimal("1234.5"), None, "$1,234.50"), (Decimal("-4"), None, "-$4.00"), (None, None, "—"),
    (Decimal("3"), "GBP", "£3.00"), (Decimal("3"), "krw", "KRW3.00"), (0, None, "$0.00"),
])
def test_an_amount_says_which_money_it_is(value, currency, said):
    assert money.text(value, currency) == said


@pytest.mark.parametrize("value, said", [
    (Decimal("612000.49"), "$612,000"), (Decimal("-0.5"), "-$1"), (0.4, "$0"), (-0.4, "$0"),
    (None, "—"), (1e40, "$" + f"{int(1e40):,}")])
def test_to_the_dollar(value, said):
    assert money.whole(value) == said
    assert money.whole_plain(value) == said.replace("$", "")


def test_digits_alone():
    assert money.plain(Decimal("1234567.891")) == "1,234,567.89"
    assert money.plain(None) == "—"


def test_a_symbol_more_than_one_currency_uses_is_known_to_be():
    assert money.is_shared() and money.is_shared("usd") and not money.is_shared("GBP")


@pytest.mark.parametrize("typed, read", [
    ("12.34", "12.34"), (" 5 ", "5"), ("-3", "-3"), ("9999999999.99", "9999999999.99"),
])
def test_a_figure_is_read_as_typed(typed, read):
    assert money.parse(typed, PRICE) == Decimal(read)


@pytest.mark.parametrize("typed, says", [
    ("NaN", "is not a number"), ("Infinity", "is not a number"), ("twelve", "is not a number"),
    ("", "is not a number"), ("1E+999999", "is too large"), ("10000000000", "is too large"),
    # Under the limit as typed, and on it once the database has rounded.
    ("9999999999.999", "is too large"),
])
def test_what_would_not_fit_the_column_is_refused(typed, says):
    with pytest.raises(money.FigureError, match=says) as caught:
        money.parse(typed, PRICE, "Price")
    assert str(caught.value).startswith("Price: ")


def test_a_message_does_not_repeat_a_pasted_page():
    with pytest.raises(money.FigureError) as caught:
        money.parse("9" * 5000, PRICE)
    assert len(str(caught.value)) < 120


def test_a_figure_is_text_and_not_markup():
    assert covered("<b>4</b>") == '<span class="m">&lt;b&gt;4&lt;/b&gt;</span>'


@pytest.mark.parametrize("name, value, said", [
    ("money", Decimal("1.5"), "1.50"), ("cash", Decimal("1.5"), "$1.50"),
    ("cash", None, "—"), ("whole", Decimal("1.5"), "$2"), ("whole_money", Decimal("1.5"), ">2<"),
    ("pct", Decimal("0.0725"), "+7.25%"), ("pct", None, "—"),
    ("rate", Decimal("2.50"), "2.5%"), ("rate", Decimal("6.00"), "6%"), ("rate", None, "—"),
])
def test_what_a_template_writes(app_shell, name, value, said):
    written = app_shell.templates.env.filters[name](value)
    assert said in str(written)
