"""Dates are answered in the garden's timezone, not the container's.

Every test here picks an instant where the two disagree — the hours between
midnight in Melbourne and midnight in UTC — because that window is the entire
bug. A container runs in UTC, so for the first ten hours of every Australian
morning a UTC container believes it is still yesterday: something entered at 8am
is "in the future", and a new financial year arrives a day late.
"""

from __future__ import annotations

import datetime as dt
import re

import pytest
from freezegun import freeze_time

from appcore.shell import clock, federation, tenancy
from appcore.shell.settings import DEFAULT_TIMEZONE
from appcore.shell.tables import t
from appcore.shell.testing import said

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
# What it fixes
# --------------------------------------------------------------------------- #

@freeze_time(EARLY_MORNING_UTC)
def test_a_page_shows_a_moment_on_the_apps_clock(
        people, sign_in, session_factory, shell, monkeypatch):
    """They are kept in UTC, and were shown in it too: the wrong time all day and the
    wrong date all morning, on the page that asks whether a session is yours."""
    monkeypatch.setattr(shell.settings.links, "nursery", "http://nursery.example.test")
    monkeypatch.setattr(federation, "configured", lambda settings: True)
    instant, theirs = dt.datetime.now(dt.timezone.utc), people.owner
    with session_factory() as db:
        tenancy.bind_unchecked(db, people.tenant)
        db.add_all([
            t.ApiKey(name="Kitchen", key_hash="k" * 64, prefix="gar_kitchen",
                     created_by=theirs, last_used_at=instant),
            t.WebauthnCredential(user_id=theirs, name="Laptop", credential_id="c", public_key="p",
                                 rp_id="example.test", last_used_at=instant),
            t.ExternalIdentity(user_id=theirs, issuer="https://id.example.test", subject="s"),
            t.Invite(token_hash="i" * 64, tenant_id=people.tenant, role="viewer",
                     created_by=theirs, expires_at=instant + dt.timedelta(days=7)),
            t.Link(tenant_id=people.tenant, app="nursery", key="nur_key", remote_id=7,
                   remote_name="Greenhouse", synced_at=instant),
        ])
        db.commit()
    browser = sign_in(theirs)
    shown = {page: re.findall(r"\d\d Aug(?: 2026)?(?: \d\d:\d\d)?", said(browser.get(page)))
             for page in ("/profile", "/admin", "/admin/apps")}

    assert shown == {
        "/profile": ["02 Aug", "02 Aug 09:00",          # this session
                     "02 Aug 2026 09:00",               # the key
                     "02 Aug 2026", "02 Aug 2026",      # the passkey
                     "02 Aug 2026"],                    # the sign-in elsewhere
        "/admin": ["02 Aug 2026"],                      # the invitation
        "/admin/apps": ["02 Aug 2026 09:00"],
    }
