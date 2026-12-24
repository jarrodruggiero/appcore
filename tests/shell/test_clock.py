"""Dates are answered in the garden's timezone, not the container's.

Every test here picks an instant where the two disagree — the hours between
midnight in Melbourne and midnight in UTC — because that window is the entire
bug. A container runs in UTC, so for the first ten hours of every Australian
morning a UTC container believes it is still yesterday: something entered at 8am
is "in the future", and a new financial year arrives a day late.
"""

from __future__ import annotations

import datetime as dt

import pytest
from freezegun import freeze_time

from appcore.shell import clock
from appcore.shell.settings import DEFAULT_TIMEZONE

# 2026-08-01 23:00 UTC is 2026-08-02 09:00 in Melbourne (AEST, +10). The two
# calendars disagree about what day it is, which is the only interesting case.
EARLY_MORNING_UTC = "2026-08-01 23:00:00"
MELBOURNE_DATE = dt.date(2026, 8, 2)
UTC_DATE = dt.date(2026, 8, 1)


@pytest.fixture(autouse=True)
def melbourne():
    """Every test in this file runs with the clock configured as production is."""
    clock.configure(DEFAULT_TIMEZONE)
    yield
    clock.configure(DEFAULT_TIMEZONE)


# --------------------------------------------------------------------------- #
# The clock itself
# --------------------------------------------------------------------------- #

@freeze_time(EARLY_MORNING_UTC)
def test_today_is_the_local_date_not_the_utc_one():
    assert dt.datetime.now(dt.timezone.utc).date() == UTC_DATE   # what the box thinks
    assert clock.today() == MELBOURNE_DATE                        # what the app must use


@freeze_time(EARLY_MORNING_UTC)
def test_now_is_an_aware_local_instant():
    moment = clock.now()

    assert moment.tzinfo is not None
    assert (moment.hour, moment.date()) == (9, MELBOURNE_DATE)


def test_configuring_an_unknown_zone_fails_loudly():
    """A typo in config.yaml must stop the app at boot rather than quietly
    serving dates from somewhere else."""
    from zoneinfo import ZoneInfoNotFoundError

    with pytest.raises(ZoneInfoNotFoundError):
        clock.configure("Australia/Nowhere")


@freeze_time(EARLY_MORNING_UTC)
def test_the_zone_is_configurable_not_hardcoded():
    """The app is Australian by default, not by assumption — someone in another
    country configures their own zone and every date follows it."""
    clock.configure("Europe/London")   # 2026-08-02 00:00 UTC+1 → still 1 Aug

    assert clock.today() == dt.date(2026, 8, 2)

    clock.configure("America/New_York")   # 2026-08-01 19:00 EDT
    assert clock.today() == dt.date(2026, 8, 1)


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #

# --------------------------------------------------------------------------- #
# What it fixes
# --------------------------------------------------------------------------- #

