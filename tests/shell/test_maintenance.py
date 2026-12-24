"""Daily housekeeping.

The purges are not tidiness for its own sake. An expired session row is only
deleted when somebody happens to present that exact cookie again, so without a
sweep the table keeps every session nobody returned to. Login attempts are a
record of which address tried which email, kept only to drive lockout. Both
accumulate personal data with nothing watching them.
"""

from __future__ import annotations

import datetime as dt
import time

import pytest
from demo.settings import DemoSettings
from sqlalchemy import select

from appcore.shell import maintenance
from appcore.shell.tables import t


@pytest.fixture
def settings():
    return DemoSettings()


def add_session(db, user, *, expires_in_days: float) -> t.UserSession:
    now = dt.datetime.now(dt.timezone.utc)
    row = t.UserSession(
        token_hash=f"hash-{expires_in_days}-{time.time_ns()}",
        user_id=user.id,
        csrf_token="csrf",
        created_at=now,
        last_seen_at=now,
        expires_at=now + dt.timedelta(days=expires_in_days),
    )
    db.add(row)
    db.flush()
    return row


# --------------------------------------------------------------------------- #
# Sessions
# --------------------------------------------------------------------------- #

def test_expired_sessions_are_removed_and_live_ones_kept(db, owner, settings):
    user, _ = owner
    add_session(db, user, expires_in_days=-1)     # expired yesterday
    add_session(db, user, expires_in_days=-30)    # long gone
    add_session(db, user, expires_in_days=7)      # still valid
    db.commit()

    removed = maintenance.purge_expired_sessions(db, settings)

    assert removed == 2
    assert len(db.scalars(select(t.UserSession)).all()) == 1


def test_a_session_expiring_in_a_moment_is_left_alone(db, owner, settings):
    """The sweep must not race the boundary — only what has actually expired."""
    user, _ = owner
    add_session(db, user, expires_in_days=0.001)
    db.commit()

    assert maintenance.purge_expired_sessions(db, settings) == 0


# --------------------------------------------------------------------------- #
# Login attempts
# --------------------------------------------------------------------------- #

def test_login_attempts_past_the_retention_window_are_forgotten(db, settings):
    now = dt.datetime.now(dt.timezone.utc)
    for age_days in (1, 15, 29, 31, 400):
        db.add(t.LoginAttempt(email="someone@example.test", ip="192.0.2.1", success=False,
                            created_at=now - dt.timedelta(days=age_days)))
    db.commit()

    # Default retention is 30 days, so the 31- and 400-day rows go.
    removed = maintenance.purge_old_login_attempts(db, settings)

    assert removed == 2
    assert len(db.scalars(select(t.LoginAttempt)).all()) == 3


def test_the_retention_window_is_configurable(db, monkeypatch, settings):
    now = dt.datetime.now(dt.timezone.utc)
    for age_days in (2, 10):
        db.add(t.LoginAttempt(email="someone@example.test", ip="192.0.2.1", success=False,
                            created_at=now - dt.timedelta(days=age_days)))
    db.commit()
    settings.maintenance.attempt_retention_days = 5

    assert maintenance.purge_old_login_attempts(db, settings) == 1


def test_purging_attempts_does_not_disturb_lockout_inside_the_window(db, settings):
    """Lockout counts recent failures, so the sweep must never touch those."""
    now = dt.datetime.now(dt.timezone.utc)
    for _ in range(5):
        db.add(t.LoginAttempt(email="locked@example.test", ip="192.0.2.1", success=False,
                            created_at=now - dt.timedelta(minutes=2)))
    db.commit()

    maintenance.purge_old_login_attempts(db, settings)

    assert len(db.scalars(select(t.LoginAttempt)).all()) == 5


# --------------------------------------------------------------------------- #
# The run as a whole
# --------------------------------------------------------------------------- #

def test_a_run_reports_what_each_step_did(session_factory, settings):
    """The app's own steps among them."""
    counts = maintenance.run(session_factory, settings,
                             extra=(("wilted seedlings", lambda session, settings: 3),))

    # Compared against STEPS rather than a hand-written list, so adding a job to
    # the sweeper does not silently leave it unreported here.
    assert set(counts) == {name for name, _ in maintenance.STEPS} | {"wilted seedlings"}
    assert all(isinstance(v, int) for v in counts.values())
    assert counts["wilted seedlings"] == 3


def test_one_failing_step_does_not_stop_the_others(session_factory, settings, monkeypatch):
    """One app's stuck folder is no reason to stop expiring sessions."""
    def explode(session, settings):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(maintenance, "STEPS", (
        ("broken", explode),
        ("expired sessions", maintenance.purge_expired_sessions),
    ))

    counts = maintenance.run(session_factory, settings)

    assert counts["broken"].startswith("failed: RuntimeError")
    assert counts["expired sessions"] == 0     # ran anyway


def test_the_schedule_lands_on_the_next_occurrence():
    from appcore.shell.shell import next_run as _next_run

    now = dt.datetime(2026, 8, 2, 10, 0)
    # Later today.
    assert _next_run(now, 14, 30) == dt.datetime(2026, 8, 2, 14, 30)
    # Already passed, so tomorrow.
    assert _next_run(now, 3, 30) == dt.datetime(2026, 8, 3, 3, 30)


