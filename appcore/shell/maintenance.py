"""Daily housekeeping.

Its own scheduled job rather than a passenger on anything else an app does on a
timer, so that switching one off cannot silently stop the other.

Each step is small, independent, and wrapped: a step that fails logs and the
rest still run. Everything runs on an unscoped session, which is correct rather
than convenient: sessions and login attempts belong to no tenant.
"""

from __future__ import annotations

import datetime as dt
import logging

from sqlalchemy import delete

from . import federation, passkeys, tenancy
from .tables import t

log = logging.getLogger(__name__)


def purge_expired_sessions(session, settings) -> int:
    """Drop sessions that have already expired.

    `load_session` deletes an expired row when it happens to be presented, so
    without this the table keeps every session nobody ever returned to — which
    is most of them.
    """
    now = dt.datetime.now(dt.timezone.utc)
    result = session.execute(delete(t.UserSession).where(t.UserSession.expires_at < now))
    return result.rowcount or 0


def purge_old_login_attempts(session, settings) -> int:
    """Forget failed sign-ins past the retention window.

    They exist to drive lockout, not as an audit log, so keeping them longer
    than the lockout window serves nobody and quietly accumulates a list of
    which addresses tried which email.
    """
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(
        days=settings.maintenance.attempt_retention_days
    )
    result = session.execute(delete(t.LoginAttempt).where(t.LoginAttempt.created_at < cutoff))
    return result.rowcount or 0


def purge_passkey_challenges(session, settings) -> int:
    """Ceremonies nobody came back from.

    A challenge is consumed on use, so these are only the abandoned ones — a
    prompt dismissed, a tab closed. They expire in minutes and are useless
    afterwards, but nothing deletes a row that is never presented again.
    """
    return passkeys.purge_expired_challenges(session)


def purge_oidc_states(session, settings) -> int:
    """Sign-ins that went to a provider and never came back."""
    return federation.purge_expired_states(session)


# Order is not significant: each step stands alone. An app adds its own through
# `Shell(housekeeping=...)`, and they run inside the same error handling.
STEPS = (
    ("expired sessions", purge_expired_sessions),
    ("stale passkey challenges", purge_passkey_challenges),
    ("stale sign-in attempts", purge_oidc_states),
    ("old login attempts", purge_old_login_attempts),
)


def run(session_factory, settings, extra=()) -> dict[str, int | str]:
    """Run every step once, the app's own among them, and say what each did."""
    counts: dict[str, int | str] = {}
    for name, step in (*STEPS, *extra):
        try:
            with tenancy.unscoped_session(session_factory) as session:
                counts[name] = step(session, settings)
        except Exception as exc:
            # One failing step must not take the others with it.
            log.exception("maintenance step %r failed", name)
            counts[name] = f"failed: {type(exc).__name__}"
    log.info("maintenance run: %s", counts)
    return counts
