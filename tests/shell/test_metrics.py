"""The Prometheus endpoint.

Only half of what is tested is the exposition format. The other half is a
privacy boundary: this is the only unauthenticated route that reads the
database, so `test_the_metric_names_are_a_closed_set` holds the exact list of
names. Adding one is a deliberate act that fails until somebody writes it down.

Off by default for the same reason: an upgrade that silently opened an anonymous
endpoint would be a surprise in the direction nobody wants.
"""

from __future__ import annotations

import re

import pytest

from appcore import make_session_factory
from appcore.config import DatabaseSettings
from appcore.shell import metrics
from appcore.shell.settings import MetricsSettings


@pytest.fixture(autouse=True)
def _fresh_counters(shell):
    """Counters are process state; one test's run is not another's."""
    shell.link_runs.reset()
    yield
    shell.link_runs.reset()


@pytest.fixture
def on(shell, monkeypatch):
    monkeypatch.setattr(shell.settings.metrics, "enabled", True)


def body(client) -> str:
    response = client.get("/metrics")
    assert response.status_code == 200
    return response.text


def series(text: str) -> dict[str, float]:
    """The exposition format as {name: value}, ignoring comments."""
    return {name: float(value) for name, _, value in
            (line.partition(" ") for line in text.splitlines() if line and line[0] != "#")}


def test_it_is_off_by_default(client):
    """404, not 403: a 403 confirms it exists."""
    assert MetricsSettings().enabled is False
    assert client.get("/metrics").status_code == 404


def test_it_serves_without_a_session_when_enabled(client, on):
    """Prometheus has no cookie and cannot log in, and `client` never has."""
    response = client.get("/metrics")

    assert response.status_code == 200 and "demo_session" not in client.cookies
    assert response.headers["content-type"].startswith("text/plain")
    assert "version=0.0.4" in response.headers["content-type"]


@pytest.fixture
def gone(shell, monkeypatch, tmp_path):
    """A database that was there when the app started, and has gone away since."""
    def go():
        there = make_session_factory(DatabaseSettings(path=str(tmp_path / "volume/x.db")))
        (tmp_path / "volume").rmdir()
        monkeypatch.setattr(shell.db, "_factory", there)
    return go


def test_database_ready_says_whether_the_database_answers(client, on, shell, monkeypatch, gone):
    """The alert is for the one that goes away. Asking only whether there was one at
    startup, it could never have fired."""
    assert series(body(client))["demo_database_ready"] == 1
    gone()
    assert series(body(client))["demo_database_ready"] == 0

    monkeypatch.setattr(shell.db, "_factory", None)      # the wizard hasn't been finished
    assert series(body(client))["demo_database_ready"] == 0


def test_an_apps_own_series_have_the_database_when_there_is_one(
        client, on, shell, monkeypatch, gone):
    def beds(db):
        return [metrics.Series("beds_asked", "Whether it could ask.", "gauge", int(db is not None))]

    monkeypatch.setattr(shell, "series", beds)
    assert series(body(client))["demo_beds_asked"] == 1
    gone()
    assert series(body(client))["demo_beds_asked"] == 0


def test_runs_count_and_only_a_success_stamps_the_time():
    """The alert asks "how long since this last WORKED". A failed run that moved
    the time on would answer "just now" for ever."""
    runs = metrics.Runs("fetch", "Fetches")
    values = {one.name: one.value for one in runs.series()}
    assert values == {"fetch_runs_total": 0, "fetch_failures_total": 0,
                      "fetch_last_success_seconds": None}

    runs.record(ok=False)
    failed = {one.name: one.value for one in runs.series()}
    runs.record(ok=True)
    worked = {one.name: one.value for one in runs.series()}
    runs.record(ok=False)
    after = {one.name: one.value for one in runs.series()}

    assert failed == {"fetch_runs_total": 1, "fetch_failures_total": 1,
                      "fetch_last_success_seconds": None}
    assert worked["fetch_last_success_seconds"] > 0
    assert after == {"fetch_runs_total": 3, "fetch_failures_total": 2,
                     "fetch_last_success_seconds": worked["fetch_last_success_seconds"]}


def test_a_value_there_is_none_of_is_absent_not_zero():
    """Zero would claim it last happened in 1970, and page somebody."""
    text = metrics.render("demo", [metrics.Series("a", "A.", "gauge", None),
                                   metrics.Series("b", "B.", "gauge", 0)])

    assert "demo_a" not in text and "demo_b 0" in text


ALLOWED = {
    "demo_database_ready",
    "demo_link_sync_runs_total",
    "demo_link_sync_failures_total",
    "demo_link_sync_last_success_seconds",
}


def test_the_metric_names_are_a_closed_set(client, on, shell):
    """**Read the module docstring before changing this list.** Every name here
    describes the machine, and never what anybody keeps in it."""
    shell.link_runs.record(ok=True)

    assert set(series(body(client))) == ALLOWED


def test_it_says_nothing_about_what_is_kept(client, on, bound):
    from demo.models import Bed

    bound.add(Bed(name="Unmistakable"))
    bound.commit()

    assert "Unmistakable" not in body(client)


def test_every_series_is_well_formed(client, on, shell):
    """A broken exposition breaks the whole scrape, not one series."""
    shell.link_runs.record(ok=True)
    text = body(client)

    for name in series(text):
        assert f"# HELP {name} " in text
        kind = "counter" if name.endswith("_total") else "gauge"
        assert f"# TYPE {name} {kind}\n" in text
    assert text.endswith("\n"), "some parsers reject the last line without it"
    # Legal, and unreadable at 3am when an alert has just fired.
    assert not re.search(r"\d[eE][+-]", text)
