"""What a person types, read as they meant it or refused by name."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st
from sqlalchemy import Column, Numeric, String

from appcore.shell import typed

AMOUNT = Column("amount", Numeric(12, 2))
NAME = Column("name", String(10))


@pytest.mark.parametrize("text, meant", [
    ("612345.67", "612345.67"), ("$612,345.67", "612345.67"), (" $1,234 ", "1234"),
    ("-$500", "-500"), ("1 234.50", "1234.50"), ("6.5%", "6.5"), ("0", "0"), (".5", "0.5"),
    (Decimal("7.5"), "7.5")])
def test_a_figure_is_read_as_it_is_written_on_a_statement(text, meant):
    assert typed.figure(text, AMOUNT, "Balance") == Decimal(meant)


@pytest.mark.parametrize("text", ["1.234,56", "1,23", "12,34,567", "1,2345", ",5", "5,", "$$5",
                                  "NaN", "Infinity", "1e999999", "twelve", "²", "$"])
def test_a_figure_that_might_mean_something_else_is_refused(text):
    if text == "$":
        assert typed.figure(text, AMOUNT, "Balance") is None, "nothing but the sign was typed"
        return
    with pytest.raises(typed.Refused, match="^Balance: "):
        typed.figure(text, AMOUNT, "Balance")


@pytest.mark.parametrize("read", [
    lambda text: typed.figure(text, AMOUNT, "x"), lambda text: typed.whole(text, "x", 1, 9),
    lambda text: typed.day(text, "x"), lambda text: typed.choice(text, ["a"], "x"),
    lambda text: typed.words(text, NAME, "x")])
@pytest.mark.parametrize("nothing", ["", "   ", None])
def test_nothing_typed_is_nothing(read, nothing):
    assert read(nothing) is None


@pytest.mark.parametrize("text, says", [
    ("-1", "Rate: has to be between 0 and 20"), ("21", "Rate: has to be between 0 and 20")])
def test_a_figure_outside_its_range_says_what_the_range_is(text, says):
    with pytest.raises(typed.Refused) as caught:
        typed.figure(text, AMOUNT, "Rate", least=0, most=20)
    assert str(caught.value) == says
    assert typed.figure("0", AMOUNT, "Rate", least=0, most=20) == 0
    assert typed.figure("20", AMOUNT, "Rate", least=0, most=20) == 20


def test_a_range_with_one_end():
    with pytest.raises(typed.Refused, match="^Balance: has to be 0 or more$"):
        typed.figure("-0.01", AMOUNT, "Balance", least=0)
    with pytest.raises(typed.Refused, match="^Cap: has to be 1,000 or less$"):
        typed.figure("1000.01", AMOUNT, "Cap", most=1000)


@pytest.mark.parametrize("text", ["65.5", "sixty", "²", "9" * 5000, "1e2", "٣"])
def test_an_age_is_a_whole_number(text):
    with pytest.raises(typed.Refused, match="^Age: that is not a whole number$"):
        typed.whole(text, "Age", 18, 99)


def test_an_age_within_reason():
    assert typed.whole(" 65 ", "Age", 18, 99) == 65
    with pytest.raises(typed.Refused, match="^Age: has to be between 18 and 99$"):
        typed.whole("100", "Age", 18, 99)


@pytest.mark.parametrize("text", ["2026-02-30", "20260701", "2026-W01-1", "1/7/2026", "tomorrow"])
def test_a_date_is_a_day_there_was(text):
    with pytest.raises(typed.Refused, match="^Born: that is not a date$"):
        typed.day(text, "Born")


def test_a_date_within_reason():
    first, last = dt.date(2020, 1, 1), dt.date(2026, 7, 1)
    assert typed.day("2020-01-01", "Date", first=first, last=last) == first
    assert typed.day("2026-07-01", "Date", first=first, last=last) == last
    with pytest.raises(typed.Refused, match="^Date: has to be 1 Jan 2020 or later$"):
        typed.day("2019-12-31", "Date", first=first, last=last)
    with pytest.raises(typed.Refused, match="^Date: has to be 1 Jul 2026 or earlier$"):
        typed.day("2026-07-02", "Date", first=first, last=last)


def test_a_choice_is_one_of_them():
    assert typed.choice("super", ["super", "shares"], "Kind") == "super"
    with pytest.raises(typed.Refused, match="^Kind: choose one from the list$"):
        typed.choice("gold", ["super", "shares"], "Kind")


def test_words_fit_their_column():
    with pytest.raises(typed.Refused, match="^Name: that is 11 characters"):
        typed.words("eleven char", NAME, "Name")


def test_what_is_needed_is_asked_for_by_name():
    assert typed.needed(0, "Balance") == 0, "nothing is not the same as none"
    with pytest.raises(typed.Refused, match="^Balance is needed$"):
        typed.needed(None, "Balance")


@given(st.decimals(min_value=-10**9, max_value=10**9, places=2))
def test_what_a_box_shows_reads_back_as_the_same_figure(value):
    assert typed.figure(typed.shown(value), AMOUNT, "Balance") == value


@pytest.mark.parametrize("value, box", [
    (Decimal("612345.67"), "612,345.67"), (Decimal("612345.00"), "612,345"), (None, ""),
    (6.5, "6.50"), (0, "0")])
def test_what_a_box_shows(value, box):
    assert typed.shown(value) == box
