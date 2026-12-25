/* Draws every chart on the page from what charts.py wrote beside it. Chart.js,
   in Stocktake's manner: thin lines, a solid hairline grid, text in the ink
   colour, a tooltip on everything, and colours read from the stylesheet so that
   a theme's own reach the canvas.

   `suiteCharts.draw()` again after replacing a chart's canvas and data. */
(function () {
  "use strict";
  if (typeof Chart === "undefined") { return; }

  var drawn = [];

  function tokens() {
    /* From `body` and not the root: the theme is set on `body`, so the root only
       ever has the light one's. */
    var style = getComputedStyle(document.body);
    var read = function (name) { return style.getPropertyValue(name).trim(); };
    return {
      colours: { 1: read("--viz-1"), 2: read("--viz-2"), 3: read("--viz-3") },
      missing: read("--viz-neg"), grid: read("--viz-grid"), axis: read("--viz-axis"),
      ink: read("--viz-ink"), text: read("--text"), panel: read("--panel-solid"),
    };
  }

  /* The canvas is a picture, so the blur that hides figures does not reach what
     is written in it. */
  function hidden() { return document.body.classList.contains("hide-values"); }

  function grouped(value, digits) {
    return value.toLocaleString("en-AU", { maximumFractionDigits: digits });
  }

  /* As the server writes money: the sign before the symbol. */
  function figure(value, unit, symbol) {
    if (value === null || value === undefined) { return "—"; }
    if (unit === "percent") { return value.toFixed(1) + "%"; }
    var size = grouped(Math.abs(value), 0);
    return (Math.round(value) < 0 ? "-" : "") + (unit === "money" ? symbol : "") + size;
  }

  /* Short on an axis, where the grid lines are round numbers. */
  function tick(value, unit, symbol, biggest) {
    if (unit === "percent") { return value + "%"; }
    var size = Math.abs(value), sign = value < 0 ? "-" : "";
    /* The top line can be a million where nothing drawn reaches one. */
    var said = biggest >= 1e6 || size >= 1e6 ? grouped(size / 1e6, 2) + (size ? "m" : "")
             : biggest >= 1e4 ? grouped(size / 1e3, 1) + (size ? "k" : "")
             : grouped(size, 0);
    return sign + (unit === "money" ? symbol : "") + said;
  }

  /* Colours arrive as whatever the theme wrote; the canvas mixes them for us. */
  function faint(colour, share) {
    return "color-mix(in srgb, " + colour + " " + share + "%, transparent)";
  }

  function datasets(data, t) {
    var made = [];
    data.series.forEach(function (one) {
      var colour = t.colours[one.colour];
      if (one.form === "band") {
        /* Two lines nobody sees, and the wash between them. */
        var edge = { borderWidth: 0, pointRadius: 0, pointHoverRadius: 0, tension: 0 };
        made.push(Object.assign({ data: one.values, label: one.label, edge: "low", band: one },
                                edge));
        made.push(Object.assign({ data: one.top, label: one.label, edge: "high", band: one,
                                  fill: "-1", backgroundColor: faint(colour, 16) }, edge));
      } else if (one.form === "line") {
        made.push({
          label: one.label, data: one.values, borderColor: colour, backgroundColor: colour,
          borderWidth: 2, borderDash: one.dashed ? [6, 4] : [], borderCapStyle: "round",
          borderJoinStyle: "round", tension: 0, spanGaps: true,
          /* One point draws no line, so a lone one is shown. */
          pointRadius: one.values.filter(function (v) { return v !== null; }).length === 1 ? 4 : 0,
          pointHoverRadius: 5, pointHoverBorderColor: t.panel, pointHoverBorderWidth: 2,
        });
      } else {
        var missing = one.form === "missing";
        made.push({
          type: "bar", label: one.label, data: one.values,
          backgroundColor: missing ? faint(t.missing, 12) : colour,
          borderColor: missing ? t.missing : t.panel,
          /* Between two parts of a bar, a gap in the panel's colour and no line. */
          borderWidth: missing ? 1.5 : { top: data.stacked ? 2 : 0 },
          borderRadius: data.stacked ? 0 : 4, borderSkipped: missing ? false : "bottom",
          maxBarThickness: 24, categoryPercentage: 0.8, barPercentage: 0.9,
        });
      }
    });
    return made;
  }

  /* What happens along the way: a hairline each, named at the top. A name that
     would run into the one before it goes on the next line down, and its
     hairline starts there too, so that it crosses nobody's name. */
  function marks(data, t) {
    return {
      id: "marks",
      beforeDatasetsDraw: function (chart) {
        var area = chart.chartArea, ctx = chart.ctx, ends = [];
        ctx.save();
        ctx.font = "12px " + Chart.defaults.font.family;
        data.marks.slice().sort(function (a, b) { return a.at - b.at; }).forEach(function (one) {
          var x = chart.scales.x.getPixelForValue(one.at);
          var wide = ctx.measureText(one.label).width;
          var left = x + 6 + wide > area.right ? x - 6 - wide : x + 6;
          var row = 0;
          while (ends[row] !== undefined && ends[row] > left - 8) { row += 1; }
          ends[row] = left + wide;
          ctx.strokeStyle = t.axis;
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(x, area.top + row * 16);
          ctx.lineTo(x, area.bottom);
          ctx.stroke();
          ctx.fillStyle = t.ink;
          ctx.textBaseline = "top";
          ctx.fillText(one.label, left, area.top + 2 + row * 16);
        });
        ctx.restore();
      },
      /* The crosshair: where along the way the tooltip is about. */
      afterDatasetsDraw: function (chart) {
        var on = chart.tooltip && chart.tooltip.getActiveElements()[0];
        if (!on || on.element.x === undefined) { return; }
        var ctx = chart.ctx;
        ctx.save();
        ctx.strokeStyle = t.axis;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(on.element.x, chart.chartArea.top);
        ctx.lineTo(on.element.x, chart.chartArea.bottom);
        ctx.stroke();
        ctx.restore();
      },
    };
  }

  /* Chart.js moves with JavaScript, which the stylesheet's own rule for people
     who asked for less of that cannot reach. */
  var still = window.matchMedia("(prefers-reduced-motion: reduce)");

  function options(data, t) {
    var biggest = 0;
    data.series.forEach(function (one) {
      one.values.concat(one.top).forEach(function (v) { biggest = Math.max(biggest, Math.abs(v || 0)); });
    });
    var many = data.series.length > 1;
    return {
      responsive: true, maintainAspectRatio: false,
      animation: still.matches ? false : { duration: 420, easing: "easeOutQuart" },
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: {
          display: many, align: "start",
          labels: {
            color: t.ink, usePointStyle: true, pointStyleWidth: 22, boxHeight: 8,
            /* A band is one thing, drawn as two lines. */
            filter: function (item, all) { return all.datasets[item.datasetIndex].edge !== "low"; },
            generateLabels: function (chart) {
              var made = Chart.defaults.plugins.legend.labels.generateLabels(chart);
              made.forEach(function (item) {
                var of = chart.data.datasets[item.datasetIndex];
                var line = of.type !== "bar" && !of.edge;
                item.pointStyle = line ? "line" : "rectRounded";
                item.lineWidth = line ? 2 : of.edge ? 0 : of.borderWidth === 1.5 ? 1.5 : 0;
                /* Dashed here as well: the dash is what tells it apart. */
                item.lineDash = line && of.borderDash.length ? [5, 3.5] : [];
              });
              return made;
            },
          },
          /* Hiding half a band, or part of a whole, would leave a chart that is
             wrong. */
          onClick: function () {},
        },
        tooltip: {
          padding: 10, boxPadding: 4, usePointStyle: true,
          filter: function (item) { return item.dataset.edge !== "low"; },
          callbacks: {
            title: function (items) { return items.length ? data.titles[items[0].dataIndex] : ""; },
            label: function (item) {
              var of = item.dataset;
              if (hidden()) { return of.label; }
              var said = function (v) { return figure(v, data.unit, data.symbol); };
              return of.edge
                ? of.label + ": " + said(of.band.values[item.dataIndex]) + " to " + said(item.raw)
                : of.label + ": " + said(item.raw);
            },
          },
        },
      },
      scales: {
        x: {
          stacked: data.stacked, grid: { display: false }, border: { color: t.axis },
          ticks: { color: t.ink, maxRotation: 0, autoSkipPadding: 24 },
        },
        y: {
          stacked: data.stacked, beginAtZero: true, grid: { color: t.grid },
          /* Room for the names of the marks, above what is drawn. */
          grace: data.marks.length ? "15%" : 0,
          border: { display: false },
          ticks: {
            color: t.ink, maxTicksLimit: 6,
            callback: function (v) { return hidden() ? "" : tick(v, data.unit, data.symbol, biggest); },
          },
        },
      },
    };
  }

  function draw() {
    drawn.splice(0).forEach(function (one) { one.destroy(); });
    var t = tokens();
    Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
    Chart.defaults.font.size = 12;
    document.querySelectorAll("canvas[data-chart]").forEach(function (canvas) {
      var from = document.getElementById("chart-" + canvas.dataset.chart);
      if (!from) { return; }
      var data = JSON.parse(from.textContent);
      drawn.push(new Chart(canvas, {
        type: data.series.some(function (one) { return one.form === "bar"; }) ? "bar" : "line",
        data: { labels: data.labels, datasets: datasets(data, t) },
        options: options(data, t), plugins: [marks(data, t)],
      }));
    });
  }

  window.suiteCharts = { draw: draw };
  draw();
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", draw);
  window.addEventListener("values-visibility-changed", draw);
})();
