"""Somebody's pay, read from the file a pay calculator made of it."""

from __future__ import annotations

import io
import time
import zipfile
from decimal import Decimal as D

import pytest
from hypothesis import given
from hypothesis import strategies as st

from appcore import paycalculator
from appcore.paycalculator import NotAResult, Pay, read
from appcore.testing import PAY_CALCULATOR, pay_calculator

NOT_ONE = ("That isn't a file from Pay Calculator. Use the Download XLSX button there, and "
           "choose the file it makes.")


def lines(changed: dict | None = None, under: dict | None = None) -> list[tuple]:
    """The usual file's rows: some said differently, or left out with None, and others put
    in `under` one of them. A line is named here without its spaces."""
    changed, under, rows = dict(changed or {}), dict(under or {}), []
    for row in PAY_CALCULATOR:
        name = " ".join(row[0].split()) if row else ""
        said = changed.pop(name, row[1:]) if name else row[1:]
        if said is not None:
            rows.append((*row[:1], *said))
        rows += under.pop(name, []) if name else []
    assert not changed and not under, f"no such line: {[*changed, *under]}"
    return rows


def file(changed: dict | None = None, under: dict | None = None) -> bytes:
    return pay_calculator(lines(changed, under))


def line(name: str, year: float) -> tuple:
    return (f"  ·  {name}", "", "", "", year)


def test_what_a_file_says():
    assert read(pay_calculator()) == Pay(
        fy=2027,
        take_home={"weekly": D("1489.07"), "fortnightly": D("2978.15"),
                   "monthly": D("6452.34"), "yearly": D(77_800)},
        salary=D(110_000), gross=D(100_000), allowances=D(0),
        # Twelve times the $1,881 it shows for a month.
        withheld=D(22_572), sacrificed=D(10_000), extra_super=D(10_000))


def test_overtime_and_a_bonus_are_pay_and_not_salary():
    pay = read(file(under={"· Base salary": [line("Overtime income", 6_240),
                                             line("Bonus pay", 8_000)]}))
    assert (pay.salary, pay.gross) == (D(110_000), D(114_240))


@pytest.mark.parametrize("name", ["Salary sacrifice", "Novated Lease"])
def test_what_is_given_up_for_something_else_is_not_pay(name):
    pay = read(file(under={"· Base salary": [line(name, -6_000)]}))
    assert (pay.salary, pay.gross) == (D(110_000), D(94_000))


def test_an_allowance_is_by_itself():
    pay = read(file(under={"· Base salary": [line("Allowances", 2_600)]}))
    assert (pay.gross, pay.allowances) == (D(100_000), D(2_600))


def test_an_allowance_that_is_not_taxed_counts_towards_nothing():
    said = ("  ·  Allowances", "[$50.00]", "[$100.00]", "[$216.67]", "[$2,600.00]")
    assert read(file(under={"· Base salary": [said]})).allowances == 0


def test_a_bonus_paid_into_super_is_reported_with_the_rest():
    pay = read(file(under={"· Super Guarantee": [
        line("Bonus Salary sacrifice (Bonus paid as super)", 8_000)]}))
    assert (pay.sacrificed, pay.extra_super) == (D(18_000), D(18_000))


def test_what_else_an_employer_pays_in_was_not_sacrificed():
    pay = read(file(under={"· Super Guarantee": [
        line("Extra employer contributions (Non-reportable contributions)", 3_000)]}))
    assert (pay.sacrificed, pay.extra_super) == (D(10_000), D(13_000))


def test_what_somebody_pays_in_counts_as_far_as_it_is_before_tax():
    """Some of it may have been taxed already: what is past the cap, or what the
    government adds a co-contribution to."""
    pay = read(file(under={
        "· Base salary": [line("Concessional voluntary Super (Taxable deduction)", -3_000)],
        "· Super Guarantee": [line("Voluntary contributions", 4_000)]}))
    assert (pay.sacrificed, pay.extra_super) == (D(10_000), D(13_000))


def test_what_an_employer_has_to_pay_is_not_extra():
    pay = read(file(under={"· Super Guarantee": [line("Super on Bonus", 960)]}))
    assert pay.extra_super == D(10_000)


def test_tax_still_owed_at_the_end_was_not_withheld():
    owed = ("Estimated Tax Return (Repayment)", 0, 0, 0, -1_728)
    pay = read(file({"Tax": (434, 868, 1881, 24_300), "Estimated Tax Return": None},
                    under={"· Income tax": []} | {"Estimated Tax Return": [owed]}))
    assert pay.withheld == D(22_572)


def test_pay_that_leaves_something_out_is_still_the_pay():
    # Each part of it can be ticked off on the site, and the line then says so.
    rows = lines({"Pay": None}, under={"Pay": [("Pay (adjusted)", 1, 2, 3, 4)]})
    assert read(pay_calculator(rows)).take_home["monthly"] == 3


def test_an_hourly_rate_has_a_column_for_a_day_in_front():
    rows = [(row[0], row[1] and 1, *row[1:]) if len(row) == 5 else row for row in lines()]
    rows[9] = ("", "Daily", "Weekly", "Fortnightly", "Monthly", "Annually")
    assert read(pay_calculator(rows)) == read(pay_calculator())


# --- a file it can't use ------------------------------------------------------- #

def refused(data: bytes) -> str:
    with pytest.raises(NotAResult) as said:
        read(data)
    return str(said.value)


PARTS = {"sheet": "xl/worksheets/sheet1.xml", "words": "xl/sharedStrings.xml",
         "picture": "xl/media/image1.png"}
with zipfile.ZipFile(io.BytesIO(pay_calculator())) as usual:
    SHEET, WORDS = usual.read(PARTS["sheet"]), usual.read(PARTS["words"])


def zipped(kind: int = zipfile.ZIP_DEFLATED, **parts: str | bytes) -> bytes:
    """The usual file, with a part of it replaced or added or, with None, left out."""
    made = io.BytesIO()
    with zipfile.ZipFile(made, "w", kind) as book:
        for name, said in {"sheet": SHEET, "words": WORDS, **parts}.items():
            if said is not None:
                book.writestr(PARTS[name], said)
    return made.getvalue()


def test_the_file_is_the_same_whenever_it_is_made(monkeypatch):
    """A test can be named after its values, and running several at once needs every
    process to find the same names."""
    made = pay_calculator()
    monkeypatch.setattr(time, "localtime", lambda *_: (2031, 5, 6, 7, 8, 10, 0, 0, 0))
    assert pay_calculator() == made


def test_the_parts_these_replace_make_a_file_that_is_read():
    assert read(zipped()) == read(zipped(picture=b"small")) == read(pay_calculator())


SOMETHING_ELSE = {
    "nothing": b"", "a PDF": b"%PDF-1.7 a payslip", "only the start": b"PK\x03\x04",
    "cut short": pay_calculator()[:-40], "no sheet": zipped(sheet=None),
    "no words": zipped(words=None), "an empty sheet": zipped(sheet="<worksheet/>"),
    "a sheet that isn't one": zipped(sheet="words"), "an empty list": zipped(words="<sst/>"),
    # Another way to pack it than the two a spreadsheet uses.
    "packed another way": zipped(zipfile.ZIP_LZMA),
    "a budget": pay_calculator([("Budget", 100), ("Rent", 1)]),
}


@pytest.mark.parametrize("data", SOMETHING_ELSE.values(), ids=SOMETHING_ELSE)
def test_something_else(data):
    assert refused(data) == NOT_ONE


@pytest.mark.parametrize(("name", "said"), [
    ("Tax year", None), ("Tax year", ("2026",)), ("Tax year", ("2026 to 2028",)),
    ("Tax year", (2026,)), ("Pay", None), ("Taxable Income", None),
    ("Estimated Tax Return", None), ("· Base salary", None),
    ("Pay", (1, 2, 3)), ("Pay", (1, 2, "a lot", 4)), ("· Base salary", (1, 2, 3, "a lot")),
    ("Tax", (1, 2, 3, 1e12)), ("Tax", (1, 2, 3, "NaN")), ("Tax", (1, 2, 3, "Infinity")),
])
def test_a_figure_that_is_missing_is_not_taken_to_be_nothing(name, said):
    assert refused(file({name: said})) == NOT_ONE


@pytest.mark.parametrize(("name", "under_it"), [("Superannuation", "Super Guarantee"),
                                                ("Tax", "Income tax")])
def test_a_heading_that_is_missing(name, under_it):
    """What was under it is then under the one before, where nobody expects it."""
    assert refused(file({name: None})) == (
        f"That file has a line this app can't read yet: {under_it}.")


def test_a_column_that_is_missing():
    rows = lines()
    rows[9] = ("", "Weekly", "", "Monthly", "Annually")
    assert refused(pay_calculator(rows)) == NOT_ONE


@pytest.mark.parametrize("group", ["Taxable Income", "Superannuation"])
def test_a_line_nobody_has_seen_before(group):
    said = refused(file(under={group: [line("Carry allowance (new in March)", 900)]}))
    assert said == "That file has a line this app can't read yet: Carry allowance."


def test_a_line_about_something_else_can_be_new():
    assert read(file(under={"· Income tax": [line("A new offset", -1)]})) == read(file())


def test_a_year_that_is_not_over():
    said = refused(file(under={"Calculation date": [("Figures", "Year to date")]}))
    assert said == ("That file is for the year to date. Turn that off in Pay Calculator, and "
                    "download it again.")


# Each of these three would be read, but for the one thing that is wrong with it.

def test_a_part_that_unpacks_to_far_more_than_it_was():
    room = b"<sheetData>" + b" " * 40 * paycalculator.LARGEST
    said = zipped(sheet=SHEET.replace(b"<sheetData>", room))
    assert len(said) < paycalculator.LARGEST
    assert refused(said) == NOT_ONE


def test_a_file_far_larger_than_any_of_these():
    large = zipped(zipfile.ZIP_STORED, picture=bytes(paycalculator.LARGEST))
    assert refused(large) == NOT_ONE


def test_a_document_that_declares_entities_is_not_parsed():
    with_one = WORDS.replace(b"<sst", b'<!DOCTYPE sst [<!ENTITY a "aaaa">]><sst')
    assert refused(zipped(words=with_one)) == NOT_ONE


@given(at=st.integers(0, len(pay_calculator()) - 1), byte=st.integers(0, 255))
def test_a_damaged_file_is_refused_in_words_or_read(at, byte):
    data = bytearray(pay_calculator())
    data[at] = byte
    try:
        read(bytes(data))
    except NotAResult as said:
        assert str(said)
