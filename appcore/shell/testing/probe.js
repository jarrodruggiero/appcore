/* The probe. Runs inside the page under test and leaves its findings in the
   document title, where the page around it (browser.py) can read them. */
document.addEventListener("DOMContentLoaded", function () {
  var doc = document.documentElement;
  var report = { overflow: doc.scrollWidth - doc.clientWidth,
                 wide: [], spill: [], panels: [], ragged: [], against: [], touching: [], broken: [],
                 hidden: [], crowded: [], cut: [], bare: [], uneven: [] };

  /* An element crossing the viewport edge is only a fault if nothing between
     it and the page is a scroll container. `.tablewrap` exists precisely so a
     twelve-column table can scroll on its own; that is a design decision, not
     a bug, and a check that cannot tell the two apart gets switched off. */
  function scrollableAncestor(el) {
    for (var p = el.parentElement; p; p = p.parentElement) {
      var o = getComputedStyle(p).overflowX;
      if (o === "auto" || o === "scroll" || o === "hidden") return true;
    }
    return false;
  }

  document.querySelectorAll("body *").forEach(function (el) {
    var r = el.getBoundingClientRect();
    if (r.width > 0 && r.right > doc.clientWidth + 1 && !scrollableAncestor(el)) {
      report.wide.push(el.tagName.toLowerCase() +
        (el.className && typeof el.className === "string"
          ? "." + el.className.split(" ")[0] : "") +
        "@" + Math.round(r.right));
    }
  });

  /* Text outside its own box. A 29px number in a 170px tile does not widen the
     document — the tile clips or the glyphs simply hang out — so the overflow
     check above never sees it. Compare each leaf's scroll width against its
     client width instead. */
  document.querySelectorAll(".tile, .m-tile, .chartcard, .panel, button, .fytabs a")
    .forEach(function (el) {
      if (el.scrollWidth > el.clientWidth + 2 &&
          getComputedStyle(el).overflowX === "visible") {
        report.spill.push(el.tagName.toLowerCase() +
          (el.className && typeof el.className === "string"
            ? "." + el.className.split(" ")[0] : "") +
          " content=" + el.scrollWidth + " box=" + el.clientWidth);
      }
    });

  /* A cell given `display: flex` stops filling its row: its content rides up and
     the line under it breaks away from the others'. A row that is no row any more,
     stacked for a phone, has cells one under another. */
  document.querySelectorAll("td, th").forEach(function (cell) {
    if (getComputedStyle(cell.parentElement).display !== "table-row") { return; }
    var row = cell.parentElement.getBoundingClientRect().height;
    var own = cell.getBoundingClientRect().height;
    if (own > 0 && cell.rowSpan === 1 && Math.abs(row - own) > 2) {
      report.ragged.push(cell.tagName.toLowerCase() +
        (cell.className ? "." + cell.className.split(" ")[0] : "") +
        " " + Math.round(own) + " in a row of " + Math.round(row));
    }
  });

  /* What is in a shut <details> has a size and a place: `checkVisibility`. So has what
     `.visually-hidden` clips from view, for a screen reader or for Enter. */
  function shown(selector, within) {
    return Array.from((within || document).querySelectorAll(selector)).filter(function (el) {
      return el.checkVisibility() && el.getBoundingClientRect().width > 0 &&
             getComputedStyle(el).clipPath !== "inset(50%)";
    });
  }

  /* A button right up against a card it isn't in looks like part of it, and two
     cards with nothing between them look like one that went wrong. A dialog lies
     over the page, so nothing in it is beside anything there. */
  function touch(a, b) {
    if (a.closest("dialog") !== b.closest("dialog")) { return false; }
    var one = a.getBoundingClientRect(), two = b.getBoundingClientRect();
    var beside = one.right <= two.left || one.left >= two.right;
    var apart = Math.max(one.top - two.bottom, two.top - one.bottom);
    return !beside && apart < 4 && !a.contains(b) && !b.contains(a);
  }
  function kind(card) { return "." + card.className.split(" ")[0]; }
  var cards = shown(".panel, .tile, .chartcard, .tablewrap");
  shown("button, a.button").forEach(function (el) {
    cards.forEach(function (card) {
      if (touch(el, card)) { report.against.push(el.textContent.trim() + " on " + kind(card)); }
    });
  });
  cards.forEach(function (card, n) {
    cards.slice(n + 1).forEach(function (other) {
      if (touch(card, other)) { report.touching.push(kind(card) + " on " + kind(other)); }
    });
  });

  /* A label in two halves: a badge over two lines, a word on a button too narrow for
     it, or one in a table whose column was squeezed. At a hyphen it may break, and in a
     table so may what is long or no word: a path, an address. */
  shown(".badge").forEach(function (el) {
    if (el.getClientRects().length > 1) { report.broken.push(el.textContent.trim()); }
  });
  function words(el, which) {
    var texts = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (var text = texts.nextNode(); text; text = texts.nextNode()) {
      for (var word of text.data.matchAll(which)) {
        var letters = document.createRange();
        letters.setStart(text, word.index);
        letters.setEnd(text, word.index + word[0].length);
        if (letters.getClientRects().length > 1) { report.broken.push(word[0]); }
      }
    }
  }
  shown("button, a.button").forEach(function (el) { words(el, /[^\s-]+/g); });
  shown(".tablewrap th, .tablewrap td").forEach(function (el) {
    words(el, /(?<!\S)\(?\p{L}{2,12}[).,:]*(?!\S)/gu);
  });

  /* A list squeezed until what is chosen can't be read: "mo", for monthly or for
     something else. It has to be as wide as it would be with that one line in it, or
     as twenty letters are: somebody's own name for a thing may be longer than any box,
     and the start of it says which. */
  shown("select").forEach(function (el) {
    var chosen = el.options[el.selectedIndex];
    if (!chosen) { return; }
    var whole = el.cloneNode(false);
    whole.appendChild(chosen.cloneNode(true));
    whole.style.cssText = "position:absolute;visibility:hidden;width:auto;min-width:0;max-width:200px";
    el.after(whole);
    if (whole.offsetWidth > el.offsetWidth + 1) { report.cut.push(chosen.text.trim()); }
    whole.remove();
  });

  /* A box the stylesheet missed, so the browser drew it: a form that isn't in a card. */
  shown("input:not([type=checkbox], [type=radio], [type=range], [type=file])").forEach(function (el) {
    if (getComputedStyle(el).borderTopStyle === "inset") { report.bare.push(el.name || el.type); }
  });

  /* Two sizes of figure side by side: one that shrinks to fit its tile, beside one
     that doesn't. The arrow before a figure is meant to be smaller. */
  shown(".tiles").forEach(function (row) {
    var sizes = [];
    shown(".big", row).forEach(function (el) {
      var texts = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      for (var text = texts.nextNode(); text; text = texts.nextNode()) {
        if (text.data.trim() && !text.parentElement.closest(".dir")) {
          sizes.push(parseFloat(getComputedStyle(text.parentElement).fontSize));
        }
      }
    });
    if (Math.max(...sizes) - Math.min(...sizes) > 1) {
      report.uneven.push(Array.from(new Set(sizes), Math.round).join(" and "));
    }
  });

  /* What a scroller hides. A wide table may scroll on a phone, but a desk has the
     room, and nobody goes looking for a button they can't see. On any screen, one
     long name shouldn't have all of it while the figures wait off to the side. */
  shown(".tablewrap").forEach(function (wrap) {
    if (wrap.scrollWidth <= wrap.clientWidth + 1) { return; }
    var edge = wrap.getBoundingClientRect().right;
    if (doc.clientWidth > 900) {
      shown("button, a.button", wrap).forEach(function (el) {
        if (el.getBoundingClientRect().right > edge) {
          report.hidden.push(el.textContent.trim());
        }
      });
    }
    shown("td", wrap).forEach(function (cell) {
      if (cell.colSpan === 1 && cell.getBoundingClientRect().width > 0.6 * wrap.clientWidth) {
        report.crowded.push(cell.textContent.trim().slice(0, 40));
      }
    });
  });

  /* ── the floating panels ──────────────────────────────────────────────
     Everything above measures the page as it FIRST renders, which means
     every <details class="menu"> is shut and has no geometry at all. A popup
     that anchors `right: 0` to a control at the far LEFT of a phone opens off
     the left edge, which does not widen the document either, so nothing above
     would notice it.

     Clipping is checked too. A panel is position:absolute inside its control,
     so an ancestor that scrolls (`.tablewrap`) crops it. Off-screen and
     cropped are different faults with the same symptom. */
  var opened = document.querySelectorAll("details.menu");
  opened.forEach(function (m) { m.open = true; });

  /* Measured a tick later, ON PURPOSE. Setting `.open` from script QUEUES the
     `toggle` event rather than dispatching it, and topbar.js does its
     keep-it-on-screen placement in that handler — so measuring on this turn of
     the loop would report the unplaced geometry and the check would fail
     against a page that is actually correct in a browser. */
  setTimeout(function () { measure_panels(); }, 60);

  function measure_panels() {
  opened.forEach(function (menu) {
    var panel = menu.querySelector("summary ~ *");
    if (!panel) { return; }
    var r = panel.getBoundingClientRect();
    if (r.width === 0) { return; }
    shown("button, a.button", panel).forEach(function (el) { words(el, /[^\s-]+/g); });
    var name = (menu.className || "").split(" ").filter(function (c) {
      return c !== "menu";
    })[0] || "menu";
    if (r.left < -1) {
      report.panels.push(name + " starts at " + Math.round(r.left));
    } else if (r.right > doc.clientWidth + 1) {
      report.panels.push(name + " ends at " + Math.round(r.right) +
                         " (window " + doc.clientWidth + ")");
    }
    /* A `fixed` panel has left the flow, so no ancestor's overflow can crop
       it — that is exactly how topbar.js gets the holdings table's panel out
       of `.tablewrap`. Testing containment against an ancestor it is no longer
       laid out inside reports every escape as the fault it just fixed. */
    if (getComputedStyle(panel).position === "fixed") { return; }
    for (var p = panel.parentElement; p && p !== document.body; p = p.parentElement) {
      var style = getComputedStyle(p);
      if (style.overflowX === "visible" && style.overflowY === "visible") { continue; }
      var box = p.getBoundingClientRect();
      if (r.left < box.left - 1 || r.right > box.right + 1 || r.bottom > box.bottom + 1) {
        report.panels.push(name + " is cropped by ." +
                           (p.className || p.tagName).split(" ")[0]);
      }
      break;
    }
  });

  opened.forEach(function (m) { m.open = false; });
  document.title = "VC" + JSON.stringify(report);
  }

  /* Nothing to open: report immediately rather than waiting on a timer that
     has no work to do. */
  if (!opened.length) { document.title = "VC" + JSON.stringify(report); }
});
