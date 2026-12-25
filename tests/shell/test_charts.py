"""A chart and its table are one object, and the browser draws what it was given."""

from __future__ import annotations

import json
import re
from dataclasses import replace

import pytest
from demo.main import ADDED, HEAT

from appcore.shell.charts import Chart, Mark, Series
from appcore.shell.testing import browser


def test_the_table_has_every_figure_the_picture_does():
    assert HEAT.headings == ["Day", "Expected", "Cold to hot spell: low",
                             "Cold to hot spell: high", "Measured"]
    drawn = HEAT.spec()["series"]
    for at, (title, values) in enumerate(HEAT.rows):
        assert title == f"Day {at + 1}"
        assert values == [drawn[0]["values"][at], drawn[1]["values"][at], drawn[1]["top"][at],
                          drawn[2]["values"][at]]


def test_a_label_stands_for_itself_unless_there_is_more_to_say():
    plain = replace(HEAT, titles=())
    assert plain.spec()["titles"] == plain.spec()["labels"]
    assert plain.rows[0][0] == "1"


@pytest.mark.parametrize("wrong", [
    {"series": (Series("Short", [1, 2]),)},
    {"series": (Series("Half a band", [1] * 12, form="band"),)},
    {"series": (Series("Pie", [1] * 12, form="pie"),)},
    {"series": (Series("A fourth", [1] * 12, colour=4),)},
    {"unit": "furlongs"},
])
def test_a_chart_that_does_not_fit_together_is_refused(wrong):
    with pytest.raises(AssertionError):
        replace(HEAT, **wrong)


def test_the_page_carries_the_figures_and_the_table(signed_in):
    page = signed_in.get("/compost").text
    sent = re.search(r'id="chart-heat">(.*?)</script>', page, re.S).group(1)
    assert json.loads(sent) == json.loads(json.dumps(HEAT.spec()))
    assert '<canvas data-chart="heat" role="img" aria-label="The heap warms' in page
    assert '<canvas data-chart="added" role="img" aria-label="What went in"' in page
    assert "<td>Day 4</td>" in page and "<td class=\"num\">—</td>" in page
    assert page.count("chart.umd.js") == 1


def test_a_name_cannot_close_the_script_it_is_in(signed_in, monkeypatch):
    rude = Chart("heat", ["1"], (Series("</script><b>", [1]),))
    monkeypatch.setattr("demo.main.HEAT", rude)
    page = signed_in.get("/compost").text
    assert "</script><b>" not in page
    assert "&lt;/script&gt;&lt;b&gt;" in page, "the table names it, as text"


# --- drawn --------------------------------------------------------------------- #

SEEN = """
  var out = {};
  document.querySelectorAll("canvas[data-chart]").forEach(function (canvas) {
    var chart = Chart.getChart(canvas), plugins = chart.options.plugins, tip = plugins.tooltip;
    out[canvas.dataset.chart] = {
      sets: chart.data.datasets.map(function (one) {
        return [one.label, one.borderDash || [], String(one.borderColor || "")]; }),
      legend: plugins.legend.display
        ? chart.legend.legendItems.map(function (one) { return one.text; }) : [],
      ticks: chart.scales.y.ticks.map(function (one) { return one.label; }),
      top: chart.scales.y.max,
      title: tip.callbacks.title([{ dataIndex: 0 }]),
      label: chart.data.datasets.map(function (set) {
        return { dataset: set, dataIndex: 0, raw: set.data[0] };
      }).filter(tip.filter).map(tip.callbacks.label),
    };
  });
  var pre = document.createElement("pre");
  pre.id = "result";
  pre.textContent = JSON.stringify(out);
  document.body.appendChild(pre);
"""


def drawn(page: str, before: str = "") -> dict:
    page = page.replace("<script src=\"/static/vendor/chart.umd.js", before + "<script src=\""
                        "/static/vendor/chart.umd.js", 1)
    return browser.answer(browser.standalone(page, script=SEEN))


@pytest.mark.visual
def test_each_series_is_told_apart_without_its_colour(signed_in):
    heat = drawn(signed_in.get("/compost").text)["heat"]
    assert heat["legend"] == ["Expected", "Cold to hot spell", "Measured"], "a band is named once"
    assert [one[1] for one in heat["sets"]] == [[], [], [], [6, 4]]
    assert heat["title"] == "Day 1"
    assert heat["label"] == ["Expected: 40", "Cold to hot spell: 30 to 50", "Measured: 41"]


@pytest.mark.visual
def test_the_theme_s_colours_reach_the_canvas(signed_in):
    page = signed_in.get("/compost").text
    light = drawn(page.replace('data-theme="auto"', 'data-theme="light"'))
    dark = drawn(page.replace('data-theme="auto"', 'data-theme="dark"'))
    assert light["heat"]["sets"][0][2] != dark["heat"]["sets"][0][2]


@pytest.mark.visual
def test_hidden_figures_are_not_written_on_the_canvas(signed_in):
    page = signed_in.get("/compost").text
    seen = drawn(page, "<script>document.body.classList.add('hide-values')</script>")
    for chart in seen.values():
        assert set(chart["ticks"]) == {""}
        assert not re.search(r"\d", "".join(chart["label"]))


@pytest.mark.visual
@pytest.mark.parametrize("biggest, unit, said", [
    (1_500_000, "money", "$1.5m"), (300_000, "money", "$300k"), (12_000, "money", "$12k"),
    (900, "money", "$900"), (900, "number", "900"), (80, "percent", "80%"),
    # The line above it is a million, where a thousand thousand is no name for it.
    (980_000, "money", "$1m")])
def test_an_axis_is_short_and_says_what_it_counts(signed_in, monkeypatch, biggest, unit, said):
    monkeypatch.setattr("demo.main.HEAT", Chart(
        "heat", ["1", "2"], (Series("Kept", [0, biggest]),), unit=unit))
    seen = drawn(signed_in.get("/compost").text)["heat"]
    assert said in seen["ticks"] or seen["ticks"][-1].endswith(said[-1]), seen["ticks"]
    assert seen["legend"] == [], "one series is named by the heading"


@pytest.mark.visual
def test_a_mark_s_name_is_above_what_is_drawn(signed_in, monkeypatch):
    """Two rows of names over a line that reached the top were written across it."""
    def top(*marks) -> float:
        monkeypatch.setattr("demo.main.HEAT", Chart(
            "heat", ["1", "2"], (Series("Kept", [0, 990]),), marks=marks))
        return drawn(signed_in.get("/compost").text)["heat"]["top"]

    assert top() < 1100 < top(Mark(1, "Turned"))


def test_the_demo_shows_every_form():
    from appcore.shell.charts import FORMS
    assert {one.form for chart in (HEAT, ADDED) for one in chart.series} == set(FORMS)
