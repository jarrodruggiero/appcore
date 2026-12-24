"""A chart, described once: `charts.js` draws it and `_chart.html` writes the
same figures out as a table.

    Chart("heading", labels=years, series=(
        Series("Expected", nest_egg),
        Series("Poor to good run", poor, top=good, form="band")),
        marks=(Mark(12, "Age Pension"),))

Both come from one object, so a chart cannot say something its table does not.

A series is told apart by its shape as well as its colour, because somebody
reading it may not see the colour: one line solid and the other dashed, a band
behind a line, an outline for what is missing. Of the theme's three chart
colours only the first two are offered here: the second and third measure the
same to somebody who is red-green colour blind.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from . import money

FORMS = ("line", "bar", "band", "missing")
UNITS = ("money", "percent", "number")


@dataclass(frozen=True)
class Series:
    label: str
    values: Sequence[float | None]
    form: str = "line"
    # 1 and 2 are the theme's, and 0 is the ink the axis is written in.
    colour: int = 1
    dashed: bool = False
    top: Sequence[float | None] = ()       # a band's upper edge


@dataclass(frozen=True)
class Mark:
    """Something that happens along the way: a hairline, and its name."""

    at: int                                # which label it is at
    label: str


@dataclass(frozen=True)
class Chart:
    key: str
    labels: Sequence[str]
    series: Sequence[Series]
    marks: Sequence[Mark] = ()
    unit: str = "money"
    # What each label is, in full: the tooltip's heading and the table's first
    # column. The labels themselves unless given.
    titles: Sequence[str] = ()
    along: str = "Year"                    # what the labels are
    says: str = ""                         # the picture in a sentence, for a screen reader
    stacked: bool = field(default=False)

    def __post_init__(self) -> None:
        assert self.unit in UNITS, self.unit
        for one in self.series:
            assert one.form in FORMS, one.form
            assert len(one.values) == len(self.labels), f"{one.label}: one value for each label"
            assert one.form != "band" or len(one.top) == len(self.labels), one.label

    def spec(self) -> dict:
        """What `charts.js` reads."""
        return {
            "labels": list(self.labels), "titles": list(self.titles or self.labels),
            "unit": self.unit, "stacked": self.stacked,
            "marks": [{"at": one.at, "label": one.label} for one in self.marks],
            "symbol": money.symbol(),
            "series": [{
                "label": one.label, "form": one.form, "colour": one.colour,
                "dashed": one.dashed, "values": _rounded(one.values),
                "top": _rounded(one.top)} for one in self.series]}

    @property
    def headings(self) -> list[str]:
        """A band is two columns, because it is two figures."""
        named = [self.along]
        for one in self.series:
            named += [f"{one.label}: low", f"{one.label}: high"] if one.form == "band" \
                else [one.label]
        return named

    @property
    def rows(self) -> list[tuple[str, list[float | None]]]:
        columns: list[Sequence[float | None]] = []
        for one in self.series:
            columns += [one.values, one.top] if one.form == "band" else [one.values]
        return [(title, [column[at] for column in columns])
                for at, title in enumerate(self.titles or self.labels)]


def _rounded(values: Sequence[float | None]) -> list[float | None]:
    """Nobody can see a cent on a chart, and a long number is a long page."""
    return [None if value is None else round(float(value), 2) for value in values]
