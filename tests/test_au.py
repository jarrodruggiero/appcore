"""The published figures, checked against the tables they were published in."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest
from hypothesis import given
from hypothesis import strategies as st

from appcore import au

YEARS = sorted(au.RATES)


@pytest.mark.parametrize(("day", "fy"), [
    ("2025-06-30", 2025), ("2025-07-01", 2026), ("2025-12-31", 2026), ("2026-06-30", 2026)])
def test_a_year_is_named_by_the_one_it_ends_in(day, fy):
    assert au.fy_of(dt.date.fromisoformat(day)) == fy


def test_a_years_bounds_are_its_own_first_and_last_day():
    for fy in range(1999, 2040):
        start, end = au.fy_bounds(fy)
        assert (au.fy_of(start), au.fy_of(end)) == (fy, fy)
        assert au.fy_of(start - dt.timedelta(1)) == fy - 1
        assert au.fy_of(end + dt.timedelta(1)) == fy + 1


def test_a_year_is_written_the_way_the_applications_write_it():
    assert [au.fy_label(fy) for fy in (2026, 2000, 2001, 2010)] == [
        "FY25/26", "FY99/00", "FY00/01", "FY09/10"]


# The tax office prints each bracket as "$4,288 plus 30c for each $1 over $45,000".
@pytest.mark.parametrize(("fy", "at", "tax"), [
    (2026, 18_200, 0), (2026, 45_000, 4_288), (2026, 135_000, 31_288), (2026, 190_000, 51_638),
    (2025, 45_000, 4_288), (2025, 190_000, 51_638),
    (2027, 45_000, 4_020), (2027, 135_000, 31_020), (2027, 190_000, 51_370),
    (2028, 45_000, 3_752),
    # Past the last threshold, and between two.
    (2026, 200_000, 56_138), (2026, 100_000, 20_788)])
def test_tax_is_what_the_published_table_says(fy, at, tax):
    assert au.income_tax(D(at), fy) == tax


def test_the_cents_of_an_income_are_dropped_and_not_rounded():
    assert au.income_tax(D("45001.99"), 2026) == au.income_tax(D(45_001), 2026) == D("4288.30")


def test_a_loss_is_not_taxed():
    assert au.income_tax(D(-5_000), 2026) == 0
    assert au.low_income_offset(D(-5_000)) == 700
    assert au.medicare_levy(D(-5_000), 2026) == 0


def test_a_year_nobody_has_published_is_refused():
    assert not au.published(max(YEARS) + 1)
    with pytest.raises(KeyError):
        au.income_tax(D(50_000), max(YEARS) + 1)


@given(st.integers(0, 400_000), st.sampled_from(YEARS))
def test_another_dollar_never_costs_more_than_it_is_worth(income, fy):
    more = au.income_tax(D(income + 1), fy) - au.income_tax(D(income), fy)
    assert more == au.marginal_rate(D(income), fy)
    assert 0 <= more <= D("0.45")


@pytest.mark.parametrize(("income", "offset"), [
    (0, 700), (37_500, 700), (40_000, 575), (45_000, 325), (50_000, 250), (66_667, 0),
    (90_000, 0)])
def test_the_low_income_offset_tapers_twice(income, offset):
    assert au.low_income_offset(D(income)) == offset


# --- the levy ----------------------------------------------------------------- #

def test_the_levy_starts_at_the_threshold_and_phases_in():
    assert au.medicare_levy(D(28_011), 2026) == 0
    assert au.medicare_levy(D(28_111), 2026) == 10
    # The published upper threshold, where ten cents in the dollar meets 2%.
    assert au.medicare_levy(D(35_013), 2026) == D("700.20")
    assert au.medicare_levy(D(35_014), 2026) == D("700.28") == D(35_014) * D("0.02")
    assert au.medicare_levy(D(100_000), 2026) == 2_000


@pytest.mark.parametrize(("fy", "lower", "upper"), [
    (2025, 27_222, 34_027), (2026, 28_011, 35_013)])
def test_the_upper_threshold_is_the_published_one(fy, lower, upper):
    assert au.RATES[fy].levy.single == lower
    assert au.medicare_levy(D(upper), fy) < D(upper) * au.LEVY_RATE
    assert au.medicare_levy(D(upper + 1), fy) == D(upper + 1) * au.LEVY_RATE


def test_somebody_with_the_seniors_offset_starts_paying_later():
    assert au.medicare_levy(D(44_268), 2026, senior=True) == 0
    assert au.medicare_levy(D(44_268), 2026) == D("885.36")
    assert au.medicare_levy(D(55_336), 2026, senior=True) == D("1106.72")


def test_a_family_under_its_threshold_pays_none():
    assert au.medicare_levy(D(47_238), 2026, spouse=D(0)) == 0
    assert au.medicare_levy(D(47_238), 2026) > 0
    assert au.medicare_levy(D(61_623), 2026, spouse=D(0), senior=True) == 0
    assert au.medicare_levy(D(61_623), 2026, spouse=D(0)) > 0
    # Each child raises it, and a sole parent is a family.
    assert au.medicare_levy(D(47_238 + 4_338), 2026, children=1) == 0
    assert au.medicare_levy(D(47_238 + 4_338), 2026) > 0


def test_a_familys_reduction_runs_out_at_the_published_limit():
    assert au.medicare_levy(D(59_047), 2026, spouse=D(0)) < D(59_047) * au.LEVY_RATE
    assert au.medicare_levy(D(59_048), 2026, spouse=D(0)) == D(59_048) * au.LEVY_RATE


def test_a_family_with_too_little_between_them_is_told_from_one_with_enough():
    """Three children make it 60,252, and a quarter more is where it runs out."""
    def low(income, **family):
        return au.low_family_income(D(income), 2026, **family)

    assert low(75_314, spouse=D(0), children=3) and low(45_314, spouse=D(30_000), children=3)
    assert not low(75_315, spouse=D(0), children=3)
    assert not low(45_315, spouse=D(30_000), children=3)
    # A sole parent is a family, and somebody alone is not, however little they have.
    assert low(75_314, children=3) and low(20_000, spouse=D(0)) and not low(20_000)
    assert low(77_028, spouse=D(0), senior=True) and not low(77_029, spouse=D(0), senior=True)
    # A loss takes an income to nothing, and nothing off the other one's.
    assert not low(-9_000, spouse=D(60_000)) and not low(60_000, spouse=D(-9_000))


def test_two_who_both_pay_share_the_reduction_by_income():
    """With three children the threshold is 60,252, and 40,000 with 35,000 is
    14,748 over it: 1,205.04 less 1,179.84 leaves 25.20 to share."""
    ours, theirs = D(40_000), D(35_000)
    alone = au.medicare_levy(ours, 2026) + au.medicare_levy(theirs, 2026)
    one = au.medicare_levy(ours, 2026, spouse=theirs, children=3)
    other = au.medicare_levy(theirs, 2026, spouse=ours, children=3)
    assert au.medicare_levy(ours, 2026) - one == D("13.44")
    assert au.medicare_levy(theirs, 2026) - other == D("11.76")
    assert alone - one - other == D("25.20")


def test_what_one_of_them_cannot_use_goes_to_the_other():
    """75.80 between them. The smaller levy is 8.90, and its share would be 36.66."""
    assert au.medicare_levy(D(28_100), 2026) == D("8.90")
    assert au.medicare_levy(D(28_100), 2026, spouse=D(30_000)) == 0
    assert (au.medicare_levy(D(30_000), 2026)
            - au.medicare_levy(D(30_000), 2026, spouse=D(28_100))) == D("66.90")


def test_a_spouse_who_pays_no_levy_leaves_the_whole_reduction():
    # 944.76 less 8% of 2,762.
    assert au.medicare_levy(D(40_000), 2026) - au.medicare_levy(D(40_000), 2026,
                                                               spouse=D(10_000)) == D("723.80")


def test_a_year_without_thresholds_yet_uses_the_last_ones_set():
    assert au.RATES[2027].levy is None, "now they are set, so test another year"
    assert au.levy_year(2027) == 2026
    assert au.levy_year(2026) == 2026
    assert au.medicare_levy(D(30_000), 2027) == au.medicare_levy(D(30_000), 2026)


@given(st.integers(0, 150_000), st.integers(0, 150_000) | st.none(), st.integers(0, 4),
       st.booleans())
def test_the_levy_is_never_negative_and_never_over_the_full_rate(income, spouse, children, senior):
    levy = au.medicare_levy(D(income), 2026, senior=senior, children=children,
                            spouse=None if spouse is None else D(spouse))
    assert 0 <= levy <= D(income) * au.LEVY_RATE


@given(st.integers(0, 90_000), st.integers(0, 90_000), st.integers(0, 6))
def test_a_couple_loses_none_of_the_reduction_between_them(one, other, children):
    """However it is shared, the two together pay what they would alone less the
    whole of it, or nothing."""
    one, other = D(one), D(other)
    alone = au.medicare_levy(one, 2026) + au.medicare_levy(other, 2026)
    limit = 47_238 + children * 4_338
    whole = max(limit * D("0.02") - max(one + other - limit, 0) * D("0.08"), 0)
    together = (au.medicare_levy(one, 2026, spouse=other, children=children)
                + au.medicare_levy(other, 2026, spouse=one, children=children))
    assert abs(together - max(alone - whole, 0)) <= D("0.02")


# --- how long something was held -------------------------------------------- #

@pytest.mark.parametrize("bought, sold, more", [
    # The day it was bought and the day it was sold are not counted, so a year
    # to the day is one day short.
    ("2025-02-02", "2026-02-02", False), ("2025-02-02", "2026-02-03", True),
    ("2023-06-30", "2024-06-30", False), ("2024-01-15", "2024-12-31", False),
    # A leap day has no anniversary, and is taken to be a year old on the 28th.
    ("2024-02-29", "2025-02-28", False), ("2024-02-29", "2025-03-01", True)])
def test_the_discount_needs_more_than_a_year(bought, sold, more):
    assert au.over_a_year(dt.date.fromisoformat(bought), dt.date.fromisoformat(sold)) is more

