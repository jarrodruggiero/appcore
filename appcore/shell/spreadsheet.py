"""A table as a file a spreadsheet opens.

    return spreadsheet.download("innings-years", headings, rows)

Names and notes are typed by people, and a spreadsheet runs a cell that starts
with "=" as a formula, such as a link that carries the sheet's figures to another
server. A CSV has no cell types to say otherwise, so text that starts like one
gets a leading quote, which is OWASP's rule (stocktake decisions.md #142).
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterable, Sequence

from fastapi.responses import Response

FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def inert(value):
    """Text that starts like a formula, quoted so it is shown and not run. Only
    text: a negative number is a number and keeps its sign."""
    if isinstance(value, str) and value.startswith(FORMULA_START):
        return "'" + value
    return value


def to_csv(headings: Sequence[str], rows: Iterable[Sequence]) -> bytes:
    """Nothing is a blank cell, never the word None."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow([inert(one) for one in headings])
    writer.writerows([inert(one) for one in row] for row in rows)
    # utf-8-sig: Excel on Windows opens a plain utf-8 CSV as mojibake.
    return buffer.getvalue().encode("utf-8-sig")


def download(name: str, headings: Sequence[str], rows: Iterable[Sequence]) -> Response:
    """`name` is the file's, without `.csv`. A header is one line of ASCII, so
    anything else in it is left out."""
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.") or "download"
    return Response(to_csv(headings, rows), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})
