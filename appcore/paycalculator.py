"""The spreadsheet paycalculator.com.au makes of somebody's pay, read.

    pay = paycalculator.read(upload)            # the bytes of its "Download XLSX"
    pay.take_home["fortnightly"], pay.salary, pay.withheld

Nothing is asked of the site. A person downloads the file there and gives it to an
application, which fills its own form in for them to check and save.

It is one sheet: what was typed, then a table of `Pay`, `Taxable Income`,
`Superannuation`, `Tax` and `Estimated Tax Return`, each with what makes it up under it,
and a column for a week, a fortnight, a month and the year. The names are the site's and
it may change them. A line that isn't known is refused, because a bonus under a new name
would otherwise be left out without a word.

What goes wrong is a `NotAResult`, and its message is for the person who chose the file.
"""

from __future__ import annotations

import io
import re
import zipfile
import zlib
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from xml.etree import ElementTree

NAME, SITE = "Pay Calculator", "https://paycalculator.com.au"
HOW = "Work out your pay there, press Download XLSX, and choose that file here."
ACCEPT = ".xlsx"
# Its files are about 9 KB. An application reads no more than this of what it is sent.
LARGEST = 512 * 1024

# What each column is called there, and here.
CYCLES = {"Weekly": "weekly", "Fortnightly": "fortnightly", "Monthly": "monthly",
          "Annually": "yearly"}

_NOT_ONE = (f"That isn't a file from {NAME}. Use the Download XLSX button there, and "
            "choose the file it makes.")

_PAY, _INCOME, _SUPER, _TAX, _RETURN = (
    "Pay", "Taxable Income", "Superannuation", "Tax", "Estimated Tax Return")
# The lines that say what an employer pays, and those that say what goes into super. The
# others are listed so that one nobody has seen before is noticed.
_EMPLOYER = ("Base salary", "Overtime income", "Bonus pay", "Salary sacrifice",
             "Salary sacrifice super", "Novated Lease")
_SACRIFICED = ("Salary Sacrifice Super", "Bonus Salary sacrifice")
_EXTRA = (*_SACRIFICED, "Extra employer contributions")
# What they pay in themselves, as far as it comes off their income. The rest of it was
# taxed already.
_CLAIMED = "Concessional voluntary Super"
_KNOWN = {
    _INCOME: {*_EMPLOYER, "Allowances", "Deductions", "Capital Gain", "Capital Loss",
              "Other income", "Business income", "Business loss", "Rental income",
              "Rental expenses", "Rental loss carried forward", "Fringe Benefits",
              "Franking credits", _CLAIMED, "Non-concessional Super"},
    _SUPER: {*_EXTRA, "Voluntary contributions", "Super Guarantee", "Super on Bonus",
             "Co-contribution", "Tax Offset", "Tax", "Concessional", "Non-concessional",
             "Excess non-concessional"},
}


class NotAResult(ValueError):
    """A file this can't use. The message is for the person who chose it."""


@dataclass(frozen=True)
class Pay:
    """What the calculator says of one job, for the year to 30 June `fy`."""

    fy: int
    # What reaches the bank, by the names in `CYCLES`.
    take_home: dict[str, Decimal]
    # The rest are a year's. Before tax, and without super, overtime or a bonus.
    salary: Decimal
    # What an income statement calls gross pay: overtime and a bonus are in it, and what
    # is sacrificed is not. Nor is an allowance, which has a box of its own there.
    gross: Decimal
    allowances: Decimal
    # What the employer takes out for tax.
    withheld: Decimal
    # What is given up for super, which an income statement reports.
    sacrificed: Decimal
    # All that goes into super on top of what an employer has to pay, before tax.
    extra_super: Decimal


def read(data: bytes) -> Pay:
    """What a downloaded file says, or a `NotAResult`."""
    try:
        return _pay(_rows(data))
    except NotAResult:
        raise
    except (zipfile.BadZipFile, zlib.error, ElementTree.ParseError, LookupError, ValueError,
            ArithmeticError, EOFError, OSError, RuntimeError) as exc:
        raise NotAResult(_NOT_ONE) from exc


# --- the sheet --------------------------------------------------------------- #

_X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _rows(data: bytes) -> list[dict[str, str | Decimal]]:
    """The sheet's cells that have something in them, by column, a row at a time."""
    if len(data) > LARGEST:
        raise NotAResult(_NOT_ONE)
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        words = ["".join(text.text or "" for text in one.iter(f"{_X}t"))
                 for one in _part(book, "xl/sharedStrings.xml")]
        sheet = _part(book, "xl/worksheets/sheet1.xml")
    found = []
    for row in sheet.iter(f"{_X}row"):
        cells: dict[str, str | Decimal] = {}
        for cell in row.iter(f"{_X}c"):
            value = cell.findtext(f"{_X}v")
            if value is not None:
                cells[cell.get("r", "").rstrip("0123456789")] = (
                    words[int(value)].strip() if cell.get("t") == "s" else Decimal(value))
        found.append(cells)
    return found


def _part(book: zipfile.ZipFile, name: str) -> ElementTree.Element:
    """One document in the file. It is whatever somebody chose, so no more of it is
    unpacked than one of these could need, and one cut short there doesn't parse. One that
    declares entities is not parsed at all."""
    if book.getinfo(name).compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise NotAResult(_NOT_ONE)
    with book.open(name) as part:
        xml = part.read(LARGEST)
    if b"<!" in xml:
        raise NotAResult(_NOT_ONE)
    return ElementTree.fromstring(xml)


# --- what it says ------------------------------------------------------------ #

def _pay(rows: list[dict[str, str | Decimal]]) -> Pay:
    typed, columns, table = _sort(rows)
    if typed.get("Figures") == "Year to date":
        raise NotAResult(f"That file is for the year to date. Turn that off in {NAME}, and "
                         "download it again.")
    years = re.fullmatch(r"(\d{4}) to (\d{4})", str(typed["Tax year"]))
    if years is None or int(years[2]) != int(years[1]) + 1:
        raise NotAResult(_NOT_ONE)
    for group, known in _KNOWN.items():
        for name in table[group]:
            if name and name not in known:
                raise NotAResult(f"That file has a line this app can't read yet: {name[:60]}.")

    def year(group: str, name: str = "") -> Decimal:
        return _cents(table[group][name][columns["yearly"]])

    def added(group: str, names: tuple[str, ...]) -> Decimal:
        """Those lines, added up. One that would be nothing isn't in the file."""
        return sum((year(group, name) for name in names if name in table[group]), Decimal(0))

    return Pay(
        fy=int(years[2]),
        take_home={cycle: _cents(table[_PAY][""][columns[cycle]]) for cycle in CYCLES.values()},
        salary=year(_INCOME, "Base salary"),
        # What is sacrificed is below nothing in this part of the table already.
        gross=added(_INCOME, _EMPLOYER),
        allowances=added(_INCOME, ("Allowances",)),
        # The tax on the year, and what comes back at the end of it. What is owed then is
        # below nothing.
        withheld=year(_TAX) + year(_RETURN),
        sacrificed=added(_SUPER, _SACRIFICED),
        # What is claimed is below nothing too.
        extra_super=added(_SUPER, _EXTRA) - added(_INCOME, (_CLAIMED,)))


def _sort(rows) -> tuple[dict, dict[str, str], dict[str, dict[str, dict]]]:
    """What was typed, by its name; which column each cycle is in; and the table: each of
    its groups, the lines under it by name, and the group's own line under no name."""
    typed: dict[str, str | Decimal] = {}
    columns: dict[str, str] = {}
    table: dict[str, dict[str, dict]] = {}
    group = ""
    for row in rows:
        name = str(row.get("A", ""))
        if not columns:
            typed.setdefault(name, row.get("B", ""))
            columns = {CYCLES[head]: column for column, head in row.items() if head in CYCLES}
        elif name == "NOTES":
            break
        elif name:
            line = name.removeprefix("·").strip()
            # What is in brackets is about the figure and changes with it.
            short = line.partition(" (")[0]
            if line == name:
                group, short = short, ""
            table.setdefault(group, {})[short] = row
    return typed, columns, table


def _cents(value: str | Decimal) -> Decimal:
    """A figure. The site leaves a cell empty for nothing, and puts what counts towards
    nothing in square brackets."""
    if isinstance(value, str):
        value = Decimal(0) if value == "" or value.startswith("[") else Decimal(value)
    if not abs(value) < 10**9:
        raise NotAResult(_NOT_ONE)
    return value.quantize(Decimal("0.01"), ROUND_HALF_UP)
