"""docs-site's visual_qa.py against two static pages in a real Chromium: one clean, one with
low-contrast text and a block wider than a phone. Shares the browser guard with
test_slides_web.py: a machine without Playwright's Chromium sets TECHNE_NO_BROWSER=1."""

from __future__ import annotations

import functools
import http.server
import json
import pathlib
import subprocess
import sys
import threading
from typing import Any

import pytest
from test_slides_web import needs_browser

SCRIPT = (
    pathlib.Path(__file__).resolve().parent.parent
    / "plugins/techne/skills/docs-site/scripts/visual_qa.py"
)
PAGE = (
    "<!doctype html><html lang=en><head>"
    "<meta name=viewport content='width=device-width,initial-scale=1'>{0}<title>t</title>"
    "</head><body><main>{1}</main></body></html>"
)
FITS = "<table><tr><td><code>short_name</code></td><td>Text</td></tr></table>"
# Zensical's `code { word-break: break-word }` in a squeezed column splits identifiers.
SPLIT = (
    "<table style='width:12rem'><tr><td><code style='word-break:break-word'>"
    "a_long_identifier_name</code></td>"
    "<td>a cell with enough words to take the width</td></tr></table>"
)
# A long flag in a multi-word command, split inside the flag.
SPLIT_WORD = (
    "<table style='width:12rem'><tr><td><code style='word-break:break-word'>"
    "run --with-a-very-long-flag-name</code></td>"
    "<td>a cell with enough words to take the width</td></tr></table>"
)
# A box that clips a wide table without scrolling it.
CLIPPED = (
    "<div style='overflow-x:hidden;width:10rem'><table><tr>"
    "<td style='white-space:nowrap'>" + "clipped " * 80 + "</td></tr></table></div>"
)
WIDE = (
    "<div class='md-typeset__scrollwrap' style='overflow-x:auto'><table><tr>"
    "<td style='white-space:nowrap'>" + "wide " * 600 + "</td></tr></table></div>"
)
CLEAN = PAGE.format("", "<p style='color:#000;background:#fff'>Readable</p>" + FITS + CLIPPED)
BROKEN = PAGE.format(
    "<meta property='og:title' content='a'><meta name='og:title' content='b'>",
    "<p style='color:#ccc;background:#fff'>Faint</p><div style='width:1000px;height:30px'></div>"
    + SPLIT
    + SPLIT_WORD
    + WIDE,
)

PATHS = ["--path", "clean.html", "--path", "broken.html"]


@pytest.fixture
def site(tmp_path):
    root = tmp_path / "site"
    root.mkdir()
    (root / "clean.html").write_text(CLEAN)
    (root / "broken.html").write_text(BROKEN)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()
    server.server_close()


@needs_browser
def test_visual_qa_flags_the_broken_page_only(site, tmp_path):
    out = tmp_path / "qa"
    run = subprocess.run(
        [sys.executable, str(SCRIPT), site, "--out", str(out), *PATHS],
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert (out / "report.json").exists(), run.stderr
    assert run.returncode == 1, run.stdout + run.stderr
    report = json.loads((out / "report.json").read_text())
    for device in ("wide", "desktop", "phone"):
        clean, broken = report[f"clean.html light {device}"], report[f"broken.html light {device}"]
        assert clean["contrastCount"] == 0 and clean["overflow"] <= 1
        assert "axeError" not in clean and "axeError" not in broken, "axe-core did not load"
        assert broken["contrastCount"] >= 1
        assert clean["duplicateMeta"] == [] and broken["duplicateMeta"] == ["og:title"]
        assert clean["splitTokens"] == [] and clean["tableScroll"] == 0
        assert broken["splitTokens"] == ["a_long_identifier_name", "--with-a-very-long-flag-name"]
        assert broken["tableScroll"] >= 1
    assert "scroll sideways at desktop width" in run.stdout
    assert report["broken.html light phone"]["overflow"] > 1
    assert (out / "broken.html-sheet.png").exists()


TEMPLATE = SCRIPT.parent.parent / "templates/shared/docs"
FIGURE_ASSETS = (
    f"<style>{(TEMPLATE / 'stylesheets/figures.css').read_text()}</style>"
    f"<script>{(TEMPLATE / 'javascripts/figures.js').read_text()}</script>"
)
GOOD_FIGURE = (
    "<div class='md-typeset'><figure class='mermaid-svg' data-motion='pulse' "
    "style='--fig-step: 0.3s; margin: 0'><svg viewBox='0 0 300 120' width='300' height='120'>"
    "<g class='node'><rect x='10' y='40' width='80' height='40'/>"
    "<text x='20' y='65' style='font-size:16px'>Hook</text></g>"
    "<path d='M90 60H200' stroke='#000'/>"
    "<path class='fig-pulse' d='M90 60H200' pathLength='1' style='--fig-i:0'/>"
    "</svg></figure></div>"
)
# Labels drawn at 16 px in a 1200-wide drawing squeezed to 240 px; a second figure wider
# than its box; a pulse with no figure styles, so it is drawn under reduced motion and
# never starts.
BAD_FIGURES = (
    "<div class='md-typeset'><figure class='mermaid-svg' data-motion='pulse' "
    "style='--fig-step: 0.3s'><svg viewBox='0 0 1200 100' width='240' height='20'>"
    "<text x='10' y='60' style='font-size:16px'>Tiny</text>"
    "<path class='fig-pulse' d='M0 50H1200' stroke='#000' pathLength='1'/></svg></figure>"
    "<figure class='mermaid-svg' style='display:block;overflow-x:auto;width:200px'>"
    "<svg viewBox='0 0 900 100' style='display:block;width:900px;height:100px'>"
    "<text x='10' y='60' style='font-size:16px'>Wide</text></svg></figure></div>"
)


@needs_browser
def test_visual_qa_checks_figures_and_their_pulse(tmp_path):
    root = tmp_path / "site"
    root.mkdir()
    (root / "good.html").write_text(PAGE.format(FIGURE_ASSETS, GOOD_FIGURE))
    (root / "bad.html").write_text(PAGE.format("", BAD_FIGURES))
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        out = tmp_path / "qa"
        run = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                f"http://127.0.0.1:{server.server_address[1]}/",
                "--out",
                str(out),
                "--path",
                "good.html",
                "--path",
                "bad.html",
            ],
            capture_output=True,
            text=True,
            timeout=300,
        )
    finally:
        server.shutdown()
        server.server_close()
    report = json.loads((out / "report.json").read_text())
    good = report["good.html motion"]["motion"]
    assert good["still"] == [{"pulses": 0, "running": 0, "hidden": 0}]
    assert good["wide"]["started"] == [True] and good["phone"]["started"] == [True]
    assert good["wide"]["p95"] > 0
    assert report["good.html light phone"]["figures"] == [
        {"overflow": 0, "label": 16.0, "motion": True}
    ]
    bad = report["bad.html motion"]["motion"]
    assert bad["still"][0]["pulses"] == 1
    assert bad["wide"]["started"] == [False]
    tiny, wide = report["bad.html light wide"]["figures"]
    assert tiny["label"] == 3.2 and wide["overflow"] > 1
    good_lines = [line for line in run.stdout.splitlines() if line.startswith("good.html")]
    assert good_lines == [], good_lines
    assert "labels render at 3.2px" in run.stdout
    assert "figure 2 scrolls sideways" in run.stdout
    assert "not its finished self under reduced motion" in run.stdout
    assert "figure 1's pulse never started in view at wide width" in run.stdout


# Where a figure sits decides when its pulse may start: (space above, space below, figure
# height, drawing width, how it is hidden). Each must start once centred, by wheel
# scrolling as a reader does, with scripts (figures.js) and without them (figures.css's
# scroll trigger, which re-checks only on scroll, so a figure revealed without scrolling
# waits for the next one).
POSITIONS = {
    "short page, figure at top": (0, 0, 120, 300),
    "long page, figure at top": (0, 3000, 120, 300),
    "figure mid-page": (1500, 3000, 120, 300),
    "figure at the page's end": (3000, 0, 120, 300),
    "figure taller than the screen": (1500, 3000, 1400, 300),
    "figure in a closed details, then opened": (1500, 3000, 120, 300, "details"),
    "figure in a hidden tab, then shown": (1500, 3000, 120, 300, "tab"),
    "figure on screen in a tab hidden from the start, then shown": (
        0,
        3000,
        120,
        300,
        "tab at load",
    ),
    # Drawings wider than the column scroll sideways inside the figure, so only part of
    # their width is ever in view, at visible-area shares an area-based check skips.
    "drawing that scrolls sideways, mid-page": (1500, 3000, 120, 1400),
    "drawing far wider than the column": (1500, 3000, 300, 4150),
    "drawing very far wider than the column": (1500, 3000, 300, 8000),
    "tall drawing that scrolls sideways": (1500, 3000, 2500, 1400),
}
# How each hidden figure is wrapped, and the script that reveals it once centred.
WRAPS = {
    "details": ("<details open><summary>More</summary>{}</details>", "d.open = true"),
    "tab": ("<div class='tab'>{}</div>", "t.style.display = 'block'"),
    "tab at load": ("<div class='tab' style='display:none'>{}</div>", "t.style.display = 'block'"),
}
# The pulse's state: "idle" (not started, or reset), "started" (running or finished), or the
# current time while it runs, for the no-restart check.
STATE = """() => {
  const a = document.querySelector('figure').getAnimations({ subtree: true });
  if (!a.length || a.every((x) => x.playState === 'paused' && !x.currentTime)) return 'idle';
  return a.some((x) => ['running', 'finished'].includes(x.playState)) ? 'started' : 'other';
}"""
CLOCK = """() => Math.max(...document.querySelector('figure').getAnimations({ subtree: true })
  .map((x) => x.playState === 'finished' ? 1e9 : (x.currentTime || 0)))"""


def wheel(page, distance: float, steps: int = 4) -> None:
    """Scroll as a wheel does, in a few events (the CSS trigger re-checks on scroll)."""
    page.mouse.move(100, 100)
    for _ in range(steps):
        page.mouse.wheel(0, distance / steps)
        page.wait_for_timeout(10)


FIGURE_TOP = """(share) => { const r = document.querySelector('figure').getBoundingClientRect();
  return r.top - (innerHeight - share * Math.min(r.height, innerHeight)); }"""
CENTRE_GAP = """() => { const r = document.querySelector('figure').getBoundingClientRect();
  return r.top + r.height / 2 - innerHeight / 2; }"""
HIDE = """() => { const d = document.querySelector('details'); if (d) d.open = false;
  const t = document.querySelector('.tab'); if (t) t.style.display = 'none'; }"""


@needs_browser
@pytest.mark.parametrize("scripts", [True, False], ids=["scripts", "no-scripts"])
def test_the_pulse_starts_wherever_the_figure_sits(scripts):
    """Idle before the figure comes into view and while only a sliver shows, started with 70%
    of it in view, not restarted by more scrolling, and reset then replayed when it leaves
    and comes back. Every cell runs at once, one step at a time, so the waits are shared."""
    from playwright.sync_api import sync_playwright  # ty: ignore[import-not-found]

    css = (TEMPLATE / "stylesheets/figures.css").read_text()
    js = (TEMPLATE / "javascripts/figures.js").read_text()
    wrong: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        cells: list[dict[str, Any]] = []
        for name, (above, below, tall, drawn, *hidden) in POSITIONS.items():
            if hidden and not scripts:
                continue
            for width, height in ((1920, 1080), (390, 844)):
                ctx = browser.new_context(
                    viewport={"width": width, "height": height}, java_script_enabled=scripts
                )
                page = ctx.new_page()
                figure = (
                    "<figure class='mermaid-svg' data-motion='pulse' "
                    "style='--fig-step: 0.3s; margin: 0; overflow-x: auto'>"
                    f"<svg viewBox='0 0 {drawn} {tall}' width='{drawn}' height='{tall}' "
                    f"style='display: block; min-width: {drawn}px'>"
                    "<path d='M10 60H200' stroke='#000'/><path class='fig-pulse' "
                    "d='M10 60H200' pathLength='1' style='--fig-i:0'/></svg></figure>"
                )
                kind = hidden[0] if hidden else None
                if kind:
                    figure = WRAPS[kind][0].format(figure)
                page.set_content(
                    PAGE.format(
                        f"<style>{css}</style><script>{js}</script>",
                        f"<div class='md-typeset'><div style='height:{above}px'></div>"
                        f"{figure}<div style='height:{below}px'></div></div>",
                    )
                )
                cells.append(
                    {
                        "name": f"{name} at {width}",
                        "page": page,
                        "ctx": ctx,
                        "kind": kind,
                        "above": above,
                        "below": below,
                        "tall": tall,
                        "height": height,
                    }
                )

        def step(act, wait: int) -> None:
            for c in cells:
                act(c)
            cells[0]["page"].wait_for_timeout(wait)

        def expect(c, state: str, what: str) -> None:
            if c["page"].evaluate(STATE) != state:
                wrong.append(f"{c['name']}: {what}")

        def measured(c) -> bool:  # the 20% and 70% steps (the trigger's rule differs when tall)
            return not c["kind"] and (scripts or c["tall"] < c["height"])

        cells[0]["page"].wait_for_timeout(400)
        for c in cells:
            if c["above"] >= c["height"]:
                expect(c, "idle", "ran before the figure came into view")
            c["gap"] = 0 if c["kind"] == "tab at load" else c["page"].evaluate(CENTRE_GAP)
            if c["kind"] in ("details", "tab"):  # measured open, then hidden before scrolling
                c["page"].evaluate(HIDE)

        def to_share(share: float):
            def act(c):
                c["moved"] = False
                if measured(c):
                    distance = c["page"].evaluate(FIGURE_TOP, share)
                    if distance > 0:
                        wheel(c["page"], distance)
                        c["gap"] -= distance
                        c["moved"] = True

            return act

        step(to_share(0.2), 600)
        for c in cells:
            if c["moved"]:
                expect(c, "idle", "started with only 20% of it in view")
        step(to_share(0.7), 800)
        for c in cells:
            if c["moved"]:
                expect(c, "started", "not started with 70% of it in view")
        step(lambda c: wheel(c["page"], c["gap"]), 800)
        if any(c["kind"] for c in cells):
            step(
                lambda c: (
                    c["kind"]
                    and c["page"].evaluate(
                        "(() => { const d = document.querySelector('details');"
                        " const t = document.querySelector('.tab'); "
                        + WRAPS[c["kind"]][1]
                        + "; })()"
                    )
                ),
                800,
            )
        for c in cells:
            expect(c, "started", "never started")
            trigger = c["page"].evaluate(
                "getComputedStyle(document.querySelector('.fig-pulse')).animationTrigger"
            )
            if scripts and trigger not in (None, "", "none"):
                wrong.append(f"{c['name']}: CSS trigger on beside the script")
            c["clock"] = c["page"].evaluate(CLOCK)
        step(lambda c: wheel(c["page"], 30, steps=3), 100)
        for c in cells:
            if c["page"].evaluate(CLOCK) < c["clock"]:
                wrong.append(f"{c['name']}: restarted while still in view")
        away = [c for c in cells if c["below"] > 2 * c["height"]]
        for c in away:
            wheel(c["page"], 2 * c["height"] + c["tall"])
        cells[0]["page"].wait_for_timeout(500)
        for c in away:
            expect(c, "idle", "not reset after leaving")
            wheel(c["page"], -(2 * c["height"] + c["tall"]))
        cells[0]["page"].wait_for_timeout(1000)
        for c in away:
            expect(c, "started", "not replayed on return")
        for c in cells:
            c["ctx"].close()
        browser.close()
    assert wrong == [], wrong


TWIN = (
    "<style>.md-typeset figure.mermaid-svg.fig-twin{container-type:inline-size}"
    "#wide{display:block}#narrow{display:none}"
    "@container (width < 600px){#wide{display:none}#narrow{display:block}}</style>"
    "<div class='md-typeset'><div style='height:300px'></div>"
    "<figure class='mermaid-svg fig-twin' data-motion='pulse' "
    "style='--fig-step: 0.3s; margin: 0'>"
    "<svg id='wide' viewBox='0 0 700 120' width='700' height='120'>"
    "<path class='fig-pulse' d='M10 60H600' pathLength='1' style='--fig-i:0'/></svg>"
    "<svg id='narrow' viewBox='0 0 300 300' width='300' height='300'>"
    "<path class='fig-pulse' d='M150 10V280' pathLength='1' style='--fig-i:0'/></svg>"
    "</figure><div style='height:3000px'></div></div>"
)


@needs_browser
def test_a_twin_a_resize_reveals_plays_its_pulse():
    from playwright.sync_api import sync_playwright  # ty: ignore[import-not-found]

    css = (TEMPLATE / "stylesheets/figures.css").read_text()
    js = (TEMPLATE / "javascripts/figures.js").read_text()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1920, "height": 1080})
        page.set_content(PAGE.format(f"<style>{css}</style><script>{js}</script>", TWIN))
        page.wait_for_timeout(1500)  # the wide drawing plays and finishes
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(800)
        states = page.evaluate(
            "document.querySelector('#narrow').getAnimations({ subtree: true })"
            ".map((a) => a.playState)"
        )
        browser.close()
    assert states and set(states) <= {"running", "finished"}, states


@needs_browser
def test_a_figure_moved_into_view_without_a_scroll_plays():
    """A details above it closes: the figure moves fully into view with no scroll event."""
    from playwright.sync_api import sync_playwright  # ty: ignore[import-not-found]

    css = (TEMPLATE / "stylesheets/figures.css").read_text()
    js = (TEMPLATE / "javascripts/figures.js").read_text()
    body = (
        "<div class='md-typeset'><details open><summary>More</summary>"
        "<div style='height:700px'></div></details>"
        "<figure class='mermaid-svg' data-motion='pulse' style='--fig-step: 0.3s; margin: 0'>"
        "<svg viewBox='0 0 300 300' width='300' height='300'>"
        "<path class='fig-pulse' d='M10 60H200' pathLength='1' style='--fig-i:0'/></svg>"
        "</figure><div style='height:3000px'></div></div>"
    )
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.set_content(PAGE.format(f"<style>{css}</style><script>{js}</script>", body))
        page.wait_for_timeout(600)
        before = page.evaluate(STATE)
        page.evaluate("document.querySelector('details').open = false")
        page.wait_for_timeout(800)
        after = page.evaluate(STATE)
        browser.close()
    assert (before, after) == ("idle", "started")


# Content above (and for the accordion, below) a 3000 px wide drawing, and the action that
# moves the drawing from 50% to 67% of its height in view with no scroll.
LAYOUT_MOVES = {
    # A details above closes.
    "details": (
        "<details open><summary style='height:20px'>More</summary>"
        "<div style='height:50px'></div></details>",
        "",
        "document.querySelector('details').open = false",
    ),
    # A content tab above switches to a shorter panel, as Zensical's radio tabs do.
    "tab": (
        "<style>.tabs>input{display:none}.tabs>div>div{display:none}"
        "#t1:checked~div>:nth-child(1),#t2:checked~div>:nth-child(2){display:block}</style>"
        "<div class='tabs' style='padding-top:20px'><input type=radio name=t id=t1 checked>"
        "<input type=radio name=t id=t2><div><div style='height:50px'></div>"
        "<div style='height:0'></div></div></div>",
        "",
        "document.getElementById('t2').click()",
    ),
    # Opening the details below closes its exclusive partner above: the page keeps its
    # height, so only the toggle listener sees the drawing move.
    "accordion": (
        "<details name=acc open><summary style='height:20px'>A</summary>"
        "<div style='height:50px'></div></details>",
        "<details name=acc><summary style='height:20px'>B</summary>"
        "<div style='height:50px'></div></details>",
        "document.querySelectorAll('details')[1].open = true",
    ),
}


@needs_browser
@pytest.mark.parametrize("trigger", list(LAYOUT_MOVES))
def test_a_wide_drawing_moved_into_view_without_a_scroll_plays(trigger):
    """A 3000 px wide drawing's visible area stays between 20% and 30% as it moves from 50%
    to 67% of its height in view, so IntersectionObserver does not call back; the
    ResizeObserver (details, tab) or the toggle listener (accordion) must re-run the check."""
    from playwright.sync_api import sync_playwright  # ty: ignore[import-not-found]

    above, below, action = LAYOUT_MOVES[trigger]
    body = (
        "<style>body{margin:0}</style>"
        f"<div class='md-typeset'><div style='height:680px'></div>{above}"
        "<figure class='mermaid-svg' data-motion='pulse' "
        "style='--fig-step: 0.3s; margin: 0; overflow-x: auto'>"
        "<svg viewBox='0 0 3000 300' width='3000' height='300' "
        "style='display: block; min-width: 3000px'>"
        "<path class='fig-pulse' d='M10 60H200' pathLength='1' style='--fig-i:0'/></svg>"
        f"</figure>{below}<div style='height:3000px'></div></div>"
    )
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        page.set_content(PAGE.format(FIGURE_ASSETS, body))
        page.wait_for_timeout(600)
        assert page.evaluate("document.querySelector('svg').getBoundingClientRect().width") >= 3000
        height = page.evaluate("document.body.scrollHeight")
        before = page.evaluate(STATE)
        page.evaluate(action)
        page.wait_for_timeout(800)
        after = page.evaluate(STATE)
        moved = page.evaluate("[window.scrollY, document.body.scrollHeight]")
        browser.close()
    assert moved[0] == 0 and errors == []
    if trigger == "accordion":
        assert moved[1] == height
    assert (before, after) == ("idle", "started")
