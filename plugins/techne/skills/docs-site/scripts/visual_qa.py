"""Screenshot a Zensical site in both schemes at wide, desktop and phone width, and measure it.

    uv run --quiet --no-project --with playwright==1.63.0 \\
        --with axe-playwright-python==0.1.8 --with pillow \\
        python visual_qa.py http://127.0.0.1:8000/ --out qa/ [--pages 12] [--path getting-started/]

Every page in the sitemap (or the --path list) is loaded in light and dark at 1920, 1280 and
390 wide, scrolled so reveals and lazy images fire, and captured full-page. One contact sheet
per page puts the six captures side by side; report.json and the printed summary carry what the
eye misses:

- a dark surface in light mode, or a light one in dark mode (area over 5000 px2)
- sideways scroll at phone width
- text under the WCAG AA contrast ratio (axe-core's color-contrast rule)
- broken images, page errors, failed same-origin requests
- markup that did not render: attr-list braces, :icon: shortcodes, admonition bangs, raw math
- landing sections still invisible after scrolling
- social tags written twice (a template and the social plugin both emitting them)
- inline code in a table split inside a token, at any width
- a table that scrolls sideways at 1920 or 1280 wide (at phone width that is expected)
- Mermaid source a reader sees before the diagram: the page is loaded once more with
  Zensical's script blocked, which is what the first paint shows, and any `pre.mermaid`
  whose text is visible fails (docs_hooks/mermaid_svg.py draws diagrams at build time),
  as does a diagram shipped as the browser fallback (`pre.mermaid-pending`)
- layout shift: cumulative layout shift (PerformanceObserver, layout-shift entries without
  recent input) from load until the page settles, over 0.1 fails (web.dev's "good" bound),
  in both schemes at every width; the summary lists it for each page with a diagram
- a figure (figure.mermaid-svg) that scrolls sideways, or whose smallest label renders
  under 12 px, at any width
- a figure's pulse (figures.css): with reduced motion every pulse path must be undrawn and
  every node shown (the finished figure); otherwise the pulse must start once the figure is
  in view, and its frames are timed at 1920 wide and at phone width with the CPU slowed 4x
  (a mid-range phone, as Lighthouse's mobile run does): a 95th-percentile frame over 20 ms
  (under 50 fps against a 60 fps target) fails

Uses Playwright's Chromium (`playwright install chromium`, the browser the setup doctor checks)
and the axe-core that axe-playwright-python bundles, so a run needs no network.
"""

from __future__ import annotations

import argparse
import functools
import json
import re
import sys
import urllib.request
from pathlib import Path

from PIL import Image  # ty: ignore[import-not-found]
from playwright.sync_api import Page, sync_playwright  # ty: ignore[import-not-found]

VIEWPORTS = {"wide": (1920, 1080), "desktop": (1280, 800), "phone": (390, 844)}
SCHEMES = {"light": "default", "dark": "slate"}
SHEET_HEIGHT = 3200
CLS_LIMIT = 0.1
# Layout shifts from navigation on, before any input; read once the page has settled.
CLS_OBSERVER = """
window.__cls = 0;
try {
  new PerformanceObserver((list) => {
    for (const e of list.getEntries()) if (!e.hadRecentInput) window.__cls += e.value;
  }).observe({ type: "layout-shift", buffered: true });
} catch (e) { window.__cls = null; }
"""
# Mermaid source left for the browser to draw, visible before Zensical's script runs.
MERMAID_SOURCE = r"""
() => [...document.querySelectorAll("pre.mermaid")].filter((pre) => {
  const code = pre.querySelector("code") || pre;
  const cs = getComputedStyle(code);
  const box = code.getBoundingClientRect();
  return cs.visibility !== "hidden" && cs.display !== "none" && +cs.opacity > 0 &&
    box.width * box.height > 0 && code.textContent.trim().length > 0;
}).map((pre) => pre.textContent.trim().split("\n")[0].slice(0, 60))
"""
# Each figure: sideways overflow, and its smallest label in screen pixels (the drawn label
# size times the shrink of whichever drawing shows).
FIGURES = r"""
() => [...document.querySelectorAll(".md-typeset figure.mermaid-svg")].map((f) => {
  const svg = [...f.children].find((c) => c.tagName === "svg" && c.getClientRects().length);
  let label = null;
  if (svg && svg.viewBox.baseVal && svg.viewBox.baseVal.width) {
    const scale = svg.getBoundingClientRect().width / svg.viewBox.baseVal.width;
    for (const el of svg.querySelectorAll(".nodeLabel, .edgeLabel p, .cluster-label span, text")) {
      if (!el.textContent.trim() || !el.getClientRects().length) continue;
      const px = parseFloat(getComputedStyle(el).fontSize) * scale;
      if (label === null || px < label) label = px;
    }
  }
  return { overflow: f.scrollWidth - f.clientWidth, label: label && +label.toFixed(1),
           motion: f.hasAttribute("data-motion") };
})
"""
LABEL_MIN = 11.9
# The finished figure under reduced motion: no pulse drawn or running, every node shown.
STILL = r"""
() => [...document.querySelectorAll(".md-typeset figure.mermaid-svg")].map((f) => ({
  pulses: [...f.querySelectorAll(".fig-pulse")].filter((p) => p.getClientRects().length).length,
  running: f.getAnimations({ subtree: true }).filter((a) => a.playState === "running").length,
  hidden: [...f.querySelectorAll(":scope > svg .node")]
    .filter((n) => n.closest("svg").getClientRects().length && +getComputedStyle(n).opacity < 1)
    .length,
}))
"""
# rAF intervals over ms milliseconds: 95th percentile and worst, in ms.
FRAMES = r"""
async (ms) => {
  const t = []; let last = performance.now();
  await new Promise((done) => {
    const end = last + ms;
    const tick = (now) => {
      t.push(now - last); last = now;
      if (now < end) requestAnimationFrame(tick); else done();
    };
    requestAnimationFrame(tick);
  });
  t.sort((a, b) => a - b);
  return { frames: t.length, p95: +t[Math.floor(0.95 * (t.length - 1))].toFixed(1),
           worst: +t[t.length - 1].toFixed(1) };
}
"""
FRAME_LIMIT = 20.0
CENTRE = "(f) => f.scrollIntoView({ block: 'center', behavior: 'instant' })"
# Whether a figure's pulse has started; null for a figure not on show (a closed details, a
# hidden tab), which cannot be judged.
JUDGE = (
    "(f) => f.getClientRects().length ? f.getAnimations({ subtree: true })"
    ".some((a) => a.animationName === 'fig-pulse' && "
    "['running', 'finished'].includes(a.playState)) : null"
)
# A full-page capture of a very long page at 1920 wide passes Pillow's decompression-bomb
# limit; the sheet uses only the top of each capture, and the checks read the DOM.
MAX_CAPTURE_HEIGHT = 16384

MEASURE = r"""
() => {
  const probe = document.createElement("canvas").getContext("2d");
  const rgba = (c) => {
    probe.fillStyle = "#000"; probe.fillStyle = c;
    probe.fillRect(0, 0, 1, 1);
    probe.clearRect(0, 0, 1, 1); probe.fillStyle = c; probe.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = probe.getImageData(0, 0, 1, 1).data;
    return [r, g, b, a / 255];
  };
  const lum = ([r, g, b]) => [r, g, b].map((v) => {
    v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  }).reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);
  const scheme = document.body.getAttribute("data-md-color-scheme");
  const surfaces = [];
  for (const el of document.querySelectorAll("body *")) {
    const cs = getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden" || +cs.opacity === 0) continue;
    const box = el.getBoundingClientRect();
    if (box.width * box.height < 5000 || box.width < 40 || box.height < 24) continue;
    const c = rgba(cs.backgroundColor);
    if (c[3] < 0.6) continue;
    const L = lum(c);
    const wrong = scheme === "slate" ? L > 0.6 : L < 0.08;
    if (wrong && !el.closest(".md-button, button, code, pre, img, video, canvas, svg"))
      surfaces.push(`${el.tagName.toLowerCase()}.${[...el.classList].slice(0, 2).join(".")} ` +
        `${Math.round(box.width)}x${Math.round(box.height)} ${cs.backgroundColor}`);
  }
  const main = document.querySelector(".md-content") || document.body;
  const text = main.innerText;
  const raw = [
    [/\{\s*\.[a-z][\w-]*[^}\n]*\}/, "attr-list braces"],
    [/:(octicons|material|fontawesome|simple)-[a-z0-9-]+:/, "icon shortcode"],
    [/^!!!\s/m, "admonition bang"],
  ].filter(([re]) => re.test(text)).map(([, name]) => name);
  const math = [...main.querySelectorAll(".arithmatex")]
    .filter((e) => !e.querySelector(".katex, mjx-container")).length;
  if (math) raw.push(`${math} unrendered math`);
  return {
    scheme,
    // innerWidth grows to the content width on a phone. The visual viewport is what the
    // reader sees: as wide as the content when a page with no viewport tag is zoomed to fit.
    overflow: document.scrollingElement.scrollWidth - Math.round(visualViewport.width),
    surfaces: [...new Set(surfaces)].slice(0, 6),
    raw,
    brokenImages: [...document.images].filter((i) => i.complete && i.naturalWidth === 0)
      .map((i) => i.getAttribute("src")),
    // A word of inline code in a table that renders on two lines was split inside it.
    splitTokens: [...document.querySelectorAll("table code")].flatMap((c) => {
      const split = [];
      const walker = document.createTreeWalker(c, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        for (const m of node.data.matchAll(/\S+/g)) {
          const range = document.createRange();
          range.setStart(node, m.index);
          range.setEnd(node, m.index + m[0].length);
          const tops = new Set([...range.getClientRects()].map((r) => Math.round(r.top)));
          if (tops.size > 1) split.push(m[0]);
        }
      }
      return split;
    }).slice(0, 6),
    // A table box that scrolls sideways (Zensical wraps tables in .md-typeset__scrollwrap).
    tableScroll: [...document.querySelectorAll(".md-typeset__scrollwrap, table:not([class])")]
      .filter((e) => e.matches(".md-typeset__scrollwrap") || !e.closest(".md-typeset__scrollwrap"))
      .filter((e) => e.scrollWidth > e.clientWidth + 1)
      .filter((e) => ["auto", "scroll"].includes(getComputedStyle(e).overflowX))
      .length,
    duplicateMeta: ["og:title", "og:description", "og:url", "twitter:card"].filter((k) =>
      document.querySelectorAll(`meta[property="${k}"], meta[name="${k}"]`).length > 1),
    hiddenSections: [...document.querySelectorAll(".landing-section")]
      .filter((s) => +getComputedStyle(s).opacity < 0.1).length,
  };
}
"""


def sitemap_paths(base: str) -> list[str]:
    """Page paths relative to the site root, wherever the build is being served.

    The sitemap lists deployed URLs (https://host/repo/page/); the shortest one is the root,
    so every page path is its URL minus that root.
    """
    with urllib.request.urlopen(base + "sitemap.xml", timeout=20) as r:
        locs = re.findall(r"<loc>([^<]+)</loc>", r.read().decode())
    if not locs:
        return [""]
    root = min(locs, key=len)
    return [loc[len(root) :] if loc.startswith(root) else "" for loc in locs]


def schemes_offered(page: Page) -> list[str]:
    offered = page.evaluate(
        "() => [...document.querySelectorAll('[data-md-color-scheme]')]"
        ".map(e => e.getAttribute('data-md-color-scheme'))"
        ".concat([...document.querySelectorAll('input[name=__palette]')]"
        ".map(i => i.getAttribute('data-md-color-scheme')))"
    )
    names = [k for k, v in SCHEMES.items() if v in offered]
    return names or ["light"]


@functools.cache
def axe_source() -> str:
    from importlib import resources

    return (resources.files("axe_playwright_python") / "axe.min.js").read_text()


def capture(page: Page, url: str, scheme: str, errors: list[str]) -> dict:
    page.goto(url, wait_until="networkidle", timeout=45000)
    page.wait_for_timeout(500)
    cls = page.evaluate("window.__cls")
    page.evaluate(
        "(s) => { document.body.setAttribute('data-md-color-scheme', s); }", SCHEMES[scheme]
    )
    page.evaluate(
        """async () => {
          for (let y = 0; y < document.body.scrollHeight; y += 300) {
            window.scrollTo(0, y); await new Promise((r) => setTimeout(r, 120));
          }
          window.scrollTo(0, 0); await new Promise((r) => setTimeout(r, 600));
        }"""
    )
    found = page.evaluate(MEASURE)
    found["cls"] = round(cls, 4) if isinstance(cls, (int, float)) else None
    found["diagrams"] = page.evaluate(
        "document.querySelectorAll('.mermaid-svg, .mermaid, pre.mermaid').length"
    )
    found["figures"] = page.evaluate(FIGURES)
    try:
        page.add_script_tag(content=axe_source())
        axe = page.evaluate(
            """async () => (await axe.run(document, { runOnly: ["color-contrast"] }))
              .violations.flatMap((v) => v.nodes.map((n) => n.target.join(" ")))"""
        )
    except Exception as exc:  # a CSP or a missing axe package still gets the rest
        axe = []
        found["axeError"] = f"axe unavailable, contrast not checked: {exc.__class__.__name__}"
    found["contrast"] = axe[:8]
    found["contrastCount"] = len(axe)
    found["errors"] = sorted(set(errors))[:6]
    return found


def first_paint_source(browser, url: str) -> tuple[list[str], int]:
    """Mermaid source visible at first paint (the page with Zensical's bundle blocked), and
    how many diagrams shipped as the browser fallback rather than drawn at build time."""
    ctx = browser.new_context(viewport={"width": 1920, "height": 1080})
    page = ctx.new_page()
    page.route(re.compile(r".*/assets/javascripts/bundle\.[^/]*\.js(\?.*)?$"), lambda r: r.abort())
    try:
        page.goto(url, wait_until="load", timeout=45000)
        return page.evaluate(MERMAID_SOURCE), page.evaluate(
            "document.querySelectorAll('pre.mermaid-pending').length"
        )
    finally:
        ctx.close()


def motion(browser, url: str) -> dict:
    """The pulse: the finished figure under reduced motion, then that every figure's pulse
    starts in view, and how the first one's frames time at 1920 and at a CPU-slowed phone."""
    out: dict = {}
    ctx = browser.new_context(viewport={"width": 1920, "height": 1080}, reduced_motion="reduce")
    page = ctx.new_page()
    try:
        page.goto(url, wait_until="networkidle", timeout=45000)
        if not page.locator("figure.mermaid-svg[data-motion]").count():
            return {}
        page.wait_for_timeout(300)
        out["still"] = page.evaluate(STILL)
    finally:
        ctx.close()
    for device, (w, h), cpu in (("wide", (1920, 1080), 1), ("phone", (390, 844), 4)):
        ctx = browser.new_context(viewport={"width": w, "height": h}, is_mobile=device == "phone")
        page = ctx.new_page()
        try:
            page.goto(url, wait_until="networkidle", timeout=45000)
            ctx.new_cdp_session(page).send("Emulation.setCPUThrottlingRate", {"rate": cpu})
            figure = page.locator("figure.mermaid-svg[data-motion]").first
            page.evaluate(
                "window.scrollTo({top: document.documentElement.scrollHeight, behavior: 'instant'})"
            )
            page.wait_for_timeout(300)
            figure.evaluate(CENTRE)
            page.wait_for_timeout(600)
            figures = page.locator("figure.mermaid-svg[data-motion]")
            started = [figures.nth(0).evaluate(JUDGE)]
            seconds = figure.evaluate(
                "(f) => parseFloat(getComputedStyle(f).getPropertyValue('--fig-step')) * "
                "(1 + Math.max(0, ...[...f.querySelectorAll('.fig-pulse')].map("
                "(p) => +getComputedStyle(p).getPropertyValue('--fig-i') || 0)))"
            )
            # Run it again from the start, so the frames timed are frames of the pulse even
            # on a page too short for the figure ever to leave view and reset.
            figure.evaluate(
                "(f) => f.getAnimations({ subtree: true }).forEach((a) => "
                "{ a.currentTime = 0; a.play(); })"
            )
            frames = page.evaluate(FRAMES, int(max(1.0, seconds) * 1000) + 300)
            for n in range(1, figures.count()):
                one = figures.nth(n)
                one.evaluate(CENTRE)
                page.wait_for_timeout(1200)
                started.append(one.evaluate(JUDGE))
            frames["started"] = started
            out[device] = frames
        finally:
            ctx.close()
    return out


def sheet(shots: list[Path], out: Path) -> None:
    images = [Image.open(p) for p in shots]
    scale = [min(1.0, 640 / im.width) if im.width > 640 else 1.0 for im in images]
    tiles = [
        im.crop((0, 0, im.width, min(im.height, int(SHEET_HEIGHT / s)))).resize(
            (int(im.width * s), int(min(im.height, SHEET_HEIGHT / s) * s))
        )
        for im, s in zip(images, scale, strict=True)
    ]
    width = sum(t.width for t in tiles) + 16 * (len(tiles) - 1)
    canvas = Image.new("RGB", (width, max(t.height for t in tiles)), (128, 128, 128))
    x = 0
    for t in tiles:
        canvas.paste(t, (x, 0))
        x += t.width + 16
    canvas.save(out)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base", help="site root URL, with trailing slash")
    parser.add_argument("--out", type=Path, default=Path("qa"))
    parser.add_argument("--path", action="append", help="page path under the root; repeatable")
    parser.add_argument("--pages", type=int, default=0, help="first N sitemap pages only")
    args = parser.parse_args()
    base = args.base if args.base.endswith("/") else args.base + "/"
    paths = args.path or sitemap_paths(base)
    if args.pages:
        paths = paths[: args.pages]
    args.out.mkdir(parents=True, exist_ok=True)
    found_origin = re.match(r"https?://[^/]+", base)
    if not found_origin:
        parser.error("base must be an http(s) URL")
    origin = found_origin.group(0)

    report: dict[str, dict] = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for path in paths:
            slug = path.strip("/").replace("/", "_") or "home"
            shots: list[Path] = []
            probe = browser.new_page()
            probe.goto(base + path, wait_until="domcontentloaded")
            offered = schemes_offered(probe)
            probe.close()
            flash, pending = first_paint_source(browser, base + path)
            if flash or pending:
                report[f"{path or '/'} first paint"] = {
                    "mermaidSource": flash,
                    "mermaidPending": pending,
                }
            for scheme in offered:
                for device, (w, h) in VIEWPORTS.items():
                    ctx = browser.new_context(
                        viewport={"width": w, "height": h},
                        color_scheme="dark" if scheme == "dark" else "light",
                        is_mobile=device == "phone",
                        has_touch=device == "phone",
                    )
                    page = ctx.new_page()
                    page.add_init_script(CLS_OBSERVER)
                    errors: list[str] = []
                    page.on("pageerror", lambda e, errs=errors: errs.append(str(e)[:120]))
                    page.on(
                        "response",
                        lambda r, errs=errors: (
                            r.status >= 400
                            and r.url.startswith(origin)
                            and errs.append(f"{r.status} {r.url[len(origin) :]}")
                        ),
                    )
                    shot = args.out / f"{slug}-{scheme}-{device}.png"
                    try:
                        found = capture(page, base + path, scheme, errors)
                        # Frozen animations: a particle canvas redraws every frame, and a
                        # full-page capture of a moving page never settles.
                        height = min(
                            page.evaluate("document.documentElement.scrollHeight"),
                            MAX_CAPTURE_HEIGHT,
                        )
                        page.screenshot(
                            path=str(shot),
                            full_page=True,
                            clip={"x": 0, "y": 0, "width": w, "height": height},
                            animations="disabled",
                            timeout=90000,
                        )
                        shots.append(shot)
                    except Exception as exc:  # one bad page must not end the run
                        found = {"errors": [f"capture failed: {exc.__class__.__name__}"]}
                    report[f"{path or '/'} {scheme} {device}"] = found
                    ctx.close()
            moves = any(
                fig.get("motion")
                for key, found in report.items()
                if key.startswith(f"{path or '/'} ")
                for fig in found.get("figures") or []
            )
            if moves:
                try:
                    moving = {"motion": motion(browser, base + path)}
                except Exception as exc:  # one bad page must not end the run
                    moving = {"errors": [f"motion check failed: {exc.__class__.__name__}"]}
                report[f"{path or '/'} motion"] = moving
            if shots:
                sheet(shots, args.out / f"{slug}-sheet.png")
        browser.close()

    (args.out / "report.json").write_text(json.dumps(report, indent=2))
    problems = 0
    for key, f in report.items():
        issues = []
        if f.get("overflow", 0) > 1:
            issues.append(f"scrolls sideways by {f['overflow']}px")
        if f.get("surfaces"):
            issues.append(f"wrong-scheme surfaces {f['surfaces']}")
        if f.get("contrastCount"):
            issues.append(f"{f['contrastCount']} low-contrast {f['contrast'][:3]}")
        if f.get("splitTokens"):
            issues.append(f"code split inside a token {f['splitTokens'][:3]}")
        if f.get("tableScroll") and not key.endswith(" phone"):
            issues.append(f"{f['tableScroll']} table(s) scroll sideways at desktop width")
        if f.get("axeError"):
            issues.append(f["axeError"])
        for name in ("raw", "brokenImages", "duplicateMeta", "errors"):
            if f.get(name):
                issues.append(f"{name} {f[name]}")
        if f.get("hiddenSections"):
            issues.append(f"{f['hiddenSections']} sections left hidden")
        if f.get("mermaidSource"):
            issues.append(f"Mermaid source visible before the diagram {f['mermaidSource'][:3]}")
        if f.get("mermaidPending"):
            issues.append(
                f"{f['mermaidPending']} diagram(s) left to the browser: build with Node and "
                "Chrome (MERMAID_SVG_REQUIRED=1) so they are drawn at build time"
            )
        for n, fig in enumerate(f.get("figures") or [], 1):
            if fig["overflow"] > 1:
                issues.append(f"figure {n} scrolls sideways by {fig['overflow']}px")
            if fig["label"] is not None and fig["label"] < LABEL_MIN:
                issues.append(f"figure {n} labels render at {fig['label']}px (under 12)")
        moving = f.get("motion") or {}
        for n, still in enumerate(moving.get("still", []), 1):
            if still["pulses"] or still["running"] or still["hidden"]:
                issues.append(f"figure {n} is not its finished self under reduced motion {still}")
        for device in ("wide", "phone"):
            run = moving.get(device)
            for n, ok in enumerate(run["started"] if run else [], 1):
                if ok is False:
                    issues.append(f"figure {n}'s pulse never started in view at {device} width")
            if run and run["p95"] > FRAME_LIMIT:
                issues.append(f"pulse frames at {device} width: p95 {run['p95']} ms (over 20)")
        if (f.get("cls") or 0) > CLS_LIMIT:
            issues.append(f"layout shift {f['cls']} (over {CLS_LIMIT})")
        if issues:
            problems += 1
            print(f"{key}: " + "; ".join(issues))
    shifts = [
        f"{key} CLS {f['cls']}" for key, f in report.items() if f.get("diagrams") and "cls" in f
    ]
    if shifts:
        print("Pages with diagrams: " + "; ".join(shifts))
    timed = [
        f"{key.removesuffix(' motion')} p95 {f['motion'][d]['p95']} ms at {d}"
        for key, f in report.items()
        if f.get("motion")
        for d in ("wide", "phone")
        if d in f["motion"]
    ]
    if timed:
        print("Pulse frames: " + "; ".join(timed))
    print(f"{len(report)} captures, {problems} with findings; sheets in {args.out}/")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
