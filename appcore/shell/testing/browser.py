"""A real browser, for what reading the markup cannot see: a page that scrolls
sideways on a phone, a popup off the edge of the screen, a link drawn as a button
that is not the button's height.

Every layout fault the suite has had was found by somebody looking, and the slow
ones existed at one width. `Walk.layout()` puts every page an app has through
this at both.

Nothing here serves anything: a page is taken from the test client and saved with
its styles and scripts inside it, because a `file://` page can load neither.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pytest

HERE = Path(__file__).parent
SHELL_STATIC = HERE.parent / "static"
PROBE = (HERE / "probe.js").read_text(encoding="utf-8")

# The layout's design width, a small laptop's, and a phone's in CSS pixels.
WIDTHS = {"desktop": 1400, "laptop": 1200, "phone": 412}

# Names first, absolute paths second: a Linux runner has one on PATH and nothing
# under /Applications, and a Mac has it the other way round.
CANDIDATES = (
    "google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
)

# Each page goes in an IFRAME of the wanted width, not a window of it: headless
# Chrome silently refuses to go below 500px, so a check that trusted
# `--window-size=412` measured something no phone has. An iframe has a viewport of
# its own, which media queries and `100vw` answer to.
FRAMES = """<!doctype html><html><body style="margin:0">%s
<script>
var frames = Array.from(document.querySelectorAll("iframe")), tries = 0;
(function collect() {
  var found = frames.map(function (frame) {
    try { return frame.contentDocument.title; } catch (e) { return "BLOCKED " + e.message; }
  });
  if (found.every(function (one) { return /^(VC|BLOCKED)/.test(one); }) || ++tries > 80) {
    var pre = document.createElement("pre");
    pre.id = "result";
    pre.textContent = JSON.stringify(found);
    document.body.appendChild(pre);
    return;
  }
  setTimeout(collect, 50);
})();
</script></body></html>
"""


def find_chrome() -> str | None:
    """The first usable Chrome, or None if the machine has none."""
    for candidate in CANDIDATES:
        found = shutil.which(candidate)
        if found:
            return found
        if "/" in candidate and Path(candidate).is_file():
            return candidate
    return None


def standalone(page: str, *folders: Path, script: str = "") -> str:
    """A page with its stylesheets and scripts inside it. `folders` are the app's
    own static files, looked in before the shell's; `script` runs last."""
    def read(name: str) -> str:
        for folder in (*folders, SHELL_STATIC):
            if (folder / name).is_file():
                return (folder / name).read_text(encoding="utf-8")
        raise FileNotFoundError(f"the page asks for /static/{name}, which nothing serves")

    # Functions rather than replacement strings: a stylesheet is full of `\`.
    page = re.sub(r'<link rel="stylesheet" href="/static/([^"?]+)[^>]*>',
                  lambda m: f"<style>{read(m[1])}</style>", page)
    page = re.sub(r'<script src="/static/([^"?]+)[^>]*></script>',
                  lambda m: f"<script>{read(m[1])}</script>", page)
    return page.replace("</body>", f"<script>{script}</script></body>") if script else page


def run(page: Path, *options: str) -> str:
    """Chrome over one saved page; the test is skipped where there is no Chrome."""
    chrome = find_chrome()
    if chrome is None:
        pytest.skip("no headless Chrome on this machine")
    return subprocess.run(
        [chrome, "--headless", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
         "--allow-file-access-from-files", "--virtual-time-budget=6000", *options, page.as_uri()],
        capture_output=True, text=True, timeout=90, check=False).stdout


def answer(page: str, width: int = 1400, *options: str) -> Any:
    """What a page's own script left in `<pre id="result">`, as JSON."""
    with tempfile.TemporaryDirectory() as folder:
        saved = Path(folder) / "page.html"
        saved.write_text(page, encoding="utf-8")
        dom = run(saved, "--dump-dom", f"--window-size={max(width, 500)},2000", *options)
    found = re.search(r'<pre id="result">(.*?)</pre>', dom, re.S)
    assert found, "the page's script did not finish"
    return json.loads(html.unescape(found.group(1)))


def measured(page: str, *folders: Path) -> dict[str, dict]:
    """One page at every width in `WIDTHS`, and what the probe saw at each."""
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "page.html").write_text(standalone(page, *folders, script=PROBE),
                                        encoding="utf-8")
        frames = "".join(f'<iframe src="page.html" style="width:{width}px;height:900px;border:0">'
                         "</iframe>" for width in WIDTHS.values())
        (root / "frames.html").write_text(FRAMES % frames, encoding="utf-8")
        dom = run(root / "frames.html", "--dump-dom",
                  f"--window-size={sum(WIDTHS.values()) + 100},960")
    found = re.search(r'<pre id="result">(.*?)</pre>', dom, re.S)
    assert found, "the probe did not finish"
    titles = json.loads(html.unescape(found.group(1)))
    assert all(title.startswith("VC") for title in titles), f"the probe did not run: {titles}"
    return {name: json.loads(title[2:]) for name, title in zip(WIDTHS, titles, strict=True)}


def faults(report: dict) -> list[str]:
    """What the probe found wrong, in words; nothing when nothing is."""
    found = []
    if report["overflow"] > 0:
        found.append(f"the document scrolls sideways by {report['overflow']}px")
    for key, what in (("wide", "past the edge"), ("spill", "text outside its box"),
                      ("panels", "popups off screen"),
                      ("ragged", "a cell that does not fill its row"),
                      ("against", "a button against a card"),
                      ("touching", "two cards with no gap"),
                      ("broken", "a label broken in two"),
                      ("hidden", "a button out of sight"),
                      ("crowded", "one column hiding the rest"),
                      ("cut", "a list too narrow for what is chosen"),
                      ("bare", "a box with no style"),
                      ("uneven", "figures of two sizes side by side")):
        if report[key]:
            found.append(f"{what}: {', '.join(report[key][:4])}")
    return found


def picture(page: str, to: Path, *folders: Path, width: int = 1400, height: int = 1000,
            theme: str = "light") -> None:
    """A screenshot, for looking at. The probe measures; it has no taste."""
    # Before the styles go in, which are full of `[data-theme="dark"]`.
    themed = standalone(re.sub(r'data-theme="\w+"', f'data-theme="{theme}"', page, count=1),
                        *folders)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "page.html").write_text(themed, encoding="utf-8")
        shown = root / "page.html"
        if width < 500:
            shown = root / "frame.html"
            shown.write_text(f'<body style="margin:0"><iframe src="page.html" style="border:0;'
                             f'width:{width}px;height:{height}px"></iframe></body>',
                             encoding="utf-8")
        to.parent.mkdir(parents=True, exist_ok=True)
        run(shown, f"--screenshot={to}", f"--window-size={max(width, 500)},{height}")
