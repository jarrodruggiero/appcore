"""Prometheus metrics: about the machine, never about the money.

The only endpoint that reads the database without a session, so *what* is
published matters more than the format. Every series describes the app's own
health. An app adds its own through `Shell(series=...)`, under the same rule.

Off by default, and no `prometheus_client` dependency: stocktake decisions.md
#85.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

# The version matters: Prometheus content-negotiates, and a bare `text/plain`
# is accepted but leaves the parser guessing. 0.0.4 is the text exposition
# format everything speaks.
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


@dataclass(frozen=True)
class Series:
    name: str           # without the app's prefix
    help: str
    kind: str           # gauge | counter
    # None is absent, not zero: a zero timestamp would claim something last
    # happened in 1970 and fire a staleness alert on every fresh install.
    value: float | None


class Runs:
    """How a job that runs on a timer has been going, since this process started.

    Prometheus expects counters to reset with a process and handles it, so there
    is nothing to persist. The last success is stamped on success only: the
    question an alert asks is "how long since this last *worked*".
    """

    def __init__(self, name: str, what: str) -> None:
        self._name, self._what = name, what
        self.reset()

    def reset(self) -> None:
        self._runs = self._failures = 0
        self._last_success: float | None = None

    def record(self, *, ok: bool) -> None:
        self._runs += 1
        if ok:
            self._last_success = time.time()
        else:
            self._failures += 1

    def series(self) -> list[Series]:
        return [
            Series(f"{self._name}_runs_total",
                   f"{self._what} since this process started.", "counter", self._runs),
            Series(f"{self._name}_failures_total",
                   f"{self._what} that failed, since this process started.",
                   "counter", self._failures),
            Series(f"{self._name}_last_success_seconds",
                   f"When one of the {self._what.lower()} last succeeded, as unix seconds.",
                   "gauge", self._last_success),
        ]


def render(prefix: str, series: list[Series]) -> str:
    """The exposition body. `:.0f` rather than repr: these are whole numbers,
    and the default float formatting turns them into 1.7543e+09, which is legal
    and unreadable at 3am when an alert has just fired."""
    return "".join(
        f"# HELP {prefix}_{one.name} {one.help}\n"
        f"# TYPE {prefix}_{one.name} {one.kind}\n"
        f"{prefix}_{one.name} {one.value:.0f}\n"
        for one in series if one.value is not None)
