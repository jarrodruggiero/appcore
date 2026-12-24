"""Australian facts two applications would otherwise each keep a copy of: the
financial year, when a capital gain is discounted, and what tax a resident pays on
an income.

The rates change every July, and a second copy is one somebody forgets. Every
figure says where it was published. Whoever adds a year adds it here once.

A year is named by the year it ends in: 2026 is 1 July 2025 to 30 June 2026.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

_CENT = Decimal("0.01")


# --- the financial year ----------------------------------------------------- #

def fy_of(day: dt.date) -> int:
    return day.year if day.month <= 6 else day.year + 1


def fy_bounds(fy: int) -> tuple[dt.date, dt.date]:
    return dt.date(fy - 1, 7, 1), dt.date(fy, 6, 30)


def fy_label(fy: int) -> str:
    """FY25/26, as the applications write it."""
    return f"FY{(fy - 1) % 100:02d}/{fy % 100:02d}"


# --- capital gains ----------------------------------------------------------- #

def over_a_year(bought: dt.date, sold: dt.date) -> bool:
    """Whether what was sold was held long enough for the discount: at least twelve
    months, not counting the day it was bought or the day it was sold (ITAA 1997,
    s 115-25)."""
    try:
        year_on = bought.replace(year=bought.year + 1)
    except ValueError:          # 29 February
        year_on = bought.replace(year=bought.year + 1, day=28)
    return sold > year_on


# --- what is published for a year ------------------------------------------- #

@dataclass(frozen=True)
class LevyThresholds:
    """Income below which there is no Medicare levy. It then phases in at 10
    cents in the dollar until it reaches the full rate."""

    single: int
    family: int                 # a couple or a sole parent, together
    each_child: int
    # For somebody entitled to the seniors and pensioners tax offset.
    senior_single: int
    senior_family: int


@dataclass(frozen=True)
class Rates:
    # (income over, rate on what is over it), lowest first.
    brackets: tuple[tuple[int, Decimal], ...]
    # None until they are set: usually in the May budget of the year itself.
    levy: LevyThresholds | None


def _brackets(second: str) -> tuple[tuple[int, Decimal], ...]:
    return ((18_200, Decimal(second)), (45_000, Decimal("0.30")),
            (135_000, Decimal("0.37")), (190_000, Decimal("0.45")))


# Brackets: Income Tax Rates Act 1986 as amended by the Treasury Laws Amendment
# (Cost of Living Tax Cuts) Act 2024 and (More Cost of Living Relief) Act 2025,
# which cut the second rate to 15% from July 2026 and 14% from July 2027.
# Levy thresholds: Medicare Levy Act 1986, sections 3 and 8, as compiled on
# 28 March 2025 and 1 July 2026.
RATES: dict[int, Rates] = {
    2025: Rates(_brackets("0.16"), LevyThresholds(27_222, 45_907, 4_216, 43_020, 59_886)),
    2026: Rates(_brackets("0.16"), LevyThresholds(28_011, 47_238, 4_338, 44_268, 61_623)),
    2027: Rates(_brackets("0.15"), None),
    2028: Rates(_brackets("0.14"), None),
}

LEVY_RATE = Decimal("0.02")
_PHASE_IN = Decimal("0.10")

# The low income tax offset, unchanged since July 2020: Income Tax Assessment
# Act 1997, section 61-115. (income over, offset at that point, lost per dollar).
_LITO = ((66_667, Decimal(0), Decimal(0)), (45_000, Decimal(325), Decimal("0.015")),
         (37_500, Decimal(700), Decimal("0.05")), (0, Decimal(700), Decimal(0)))


def published(fy: int) -> bool:
    """Whether the brackets for `fy` are known. An estimate for a year they are
    not known for would be a guess, and should say so or say nothing."""
    return fy in RATES


def levy_year(fy: int) -> int:
    """The year whose levy thresholds apply to `fy`: its own, or the last ones
    set before it. An application that uses an earlier year's should say so."""
    return max((year for year, rates in RATES.items() if rates.levy and year <= fy),
               default=min(RATES))


# --- tax on an income ------------------------------------------------------- #

def whole_dollars(amount: Decimal) -> Decimal:
    """Taxable income as a return states it: the cents dropped, never rounded."""
    return amount.quantize(Decimal(1), rounding=ROUND_DOWN)


def income_tax(taxable: Decimal, fy: int) -> Decimal:
    """Before offsets and the levy. KeyError for a year with nothing published."""
    taxable = whole_dollars(max(taxable, Decimal(0)))
    tax, above = Decimal(0), None
    for over, rate in reversed(RATES[fy].brackets):
        if taxable > over:
            tax += (min(taxable, above or taxable) - over) * rate
        above = over
    return tax.quantize(_CENT, rounding=ROUND_HALF_UP)


def marginal_rate(taxable: Decimal, fy: int) -> Decimal:
    """What the next dollar is taxed at, without the levy."""
    return next((rate for over, rate in reversed(RATES[fy].brackets) if taxable >= over),
                Decimal(0))


def low_income_offset(taxable: Decimal) -> Decimal:
    """It takes tax to nothing and no further: it is never paid out."""
    taxable = whole_dollars(max(taxable, Decimal(0)))
    over, offset, lost = next(row for row in _LITO if taxable >= row[0])
    return (offset - (taxable - over) * lost).quantize(_CENT, ROUND_HALF_UP)


def medicare_levy(taxable: Decimal, fy: int, *, spouse: Decimal | None = None,
                  children: int = 0, senior: bool = False) -> Decimal:
    """The levy after the reductions for a low income, a person's own and their
    family's. `spouse` is the other one's taxable income, None without one, and
    `senior` is entitled to the seniors and pensioners tax offset: both are, or
    neither."""
    limits = RATES[levy_year(fy)].levy
    taxable = whole_dollars(max(taxable, Decimal(0)))
    levy = _own_levy(taxable, limits, senior)
    if levy and (spouse is not None or children):
        spouse = whole_dollars(max(spouse or Decimal(0), Decimal(0)))
        levy -= _family_reduction(taxable, spouse, limits, children, senior)
    return max(levy, Decimal(0)).quantize(_CENT, rounding=ROUND_HALF_UP)


def low_family_income(taxable: Decimal, fy: int, *, spouse: Decimal | None = None,
                      children: int = 0, senior: bool = False) -> bool:
    """Whether a family has too little between them for the whole levy. More turns on
    it than the levy: somebody it is true of repays nothing of a study loan that
    year."""
    nothing = Decimal(0)
    together = whole_dollars(max(taxable, nothing)) + whole_dollars(max(spouse or nothing, nothing))
    return (spouse is not None or children > 0) and _for_a_family(
        together, RATES[levy_year(fy)].levy, children, senior) > 0


def _own_levy(taxable: Decimal, limits: LevyThresholds, senior: bool) -> Decimal:
    """Section 7: nothing to the threshold, then no more than 10% of the excess."""
    over = taxable - (limits.senior_single if senior else limits.single)
    return min(taxable * LEVY_RATE, max(over, Decimal(0)) * _PHASE_IN)


def _for_a_family(together: Decimal, limits: LevyThresholds, children: int,
                  senior: bool) -> Decimal:
    """Section 8(2): 2% of the family threshold, less 8% of what the family has
    over it."""
    limit = (limits.senior_family if senior else limits.family) + children * limits.each_child
    over = max(together - limit, Decimal(0))
    return max(limit * LEVY_RATE - over * (_PHASE_IN - LEVY_RATE), Decimal(0))


def _family_reduction(taxable: Decimal, spouse: Decimal, limits: LevyThresholds,
                      children: int, senior: bool) -> Decimal:
    """Two who both pay the levy share it by income (3), and what one of them cannot
    use goes to the other (4)."""
    together = taxable + spouse
    reduction = _for_a_family(together, limits, children, senior)
    return reduction - min(reduction * spouse / together, _own_levy(spouse, limits, senior))
