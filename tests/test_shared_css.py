"""The shared docs-site stylesheet and script in a real Chromium: code in a table stays whole
even when a site's own CSS, which loads after shared.css, tries to make it wrap."""

from __future__ import annotations

import importlib.util
import os
import pathlib
import subprocess
import sys

import pytest
from test_slides_web import needs_browser

ROOT = pathlib.Path(__file__).resolve().parent.parent
SHARED = ROOT / "plugins/techne/skills/docs-site/templates/shared/docs"
FONT_FALLBACKS_SCRIPT = ROOT / "plugins/techne/skills/docs-site/scripts/font_fallbacks.py"


def _load_font_fallbacks():
    spec = importlib.util.spec_from_file_location("font_fallbacks", FONT_FALLBACKS_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


# Zensical's own rule, then the phone rule keryx carried, which outranks the shared
# selector and loads after it.
SITE_CSS = """
.md-typeset code { word-break: break-word; }
@media (max-width: 600px) {
  .md-typeset table:not([class]) td:first-child code { white-space: normal; }
}
.md-typeset table:not([class]) td code { white-space: nowrap; }
"""
PAGE = f"""<!doctype html><html><head>
<meta name=viewport content="width=device-width,initial-scale=1">
<style>{(SHARED / "stylesheets/shared.css").read_text()}</style>
<style>{SITE_CSS}</style></head><body><article class="md-typeset">
<table style="width:14rem"><tr>
<td><code>distinct_voices_setting</code></td>
<td><code>/plugin install dokimasia@techne</code></td>
<td>a description with enough words to take most of the width</td>
</tr></table></article>
<script>{(SHARED / "javascripts/shared.js").read_text()}</script></body></html>"""

WORDS_SPLIT = """() => [...document.querySelectorAll("table code")].flatMap((c) => {
  const out = [];
  const walker = document.createTreeWalker(c, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    for (const m of n.data.matchAll(/\\S+/g)) {
      const r = document.createRange();
      r.setStart(n, m.index);
      r.setEnd(n, m.index + m[0].length);
      if (new Set([...r.getClientRects()].map((x) => Math.round(x.top))).size > 1) out.push(m[0]);
    }
  }
  return out;
})"""


@needs_browser
@pytest.mark.parametrize("width", [390, 1280])
def test_table_code_stays_whole_against_a_site_override(width):
    from playwright.sync_api import sync_playwright  # ty: ignore[import-not-found]

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": width, "height": 800})
            page.set_content(PAGE)
            assert page.evaluate(WORDS_SPLIT) == []
            command = page.locator("table code").nth(1)
            assert command.evaluate("e => e.classList.contains('words')")
            lines = command.evaluate(
                "e => new Set([...e.querySelectorAll('.nobr')]"
                ".map((s) => Math.round(s.getBoundingClientRect().top))).size"
            )
            assert lines > 1, "a command should still wrap between its words"
        finally:
            browser.close()


FOOTER = """<!doctype html><html><head><style>{css}</style>
<style>body {{ margin: 0; background: {bg}; }} .md-copyright {{ color: {fg}; font-size: 40px; }}
</style></head><body><div class="md-copyright"><div class="md-copyright__highlight">
2026 <span class="footer-brand" aria-hidden="true"></span> AJ Barea</div></div></body></html>"""


@needs_browser
@pytest.mark.parametrize(
    ("bg", "fg"), [("#1e2129", "rgb(255, 255, 255)"), ("#ffffff", "rgb(0, 0, 0)")]
)
def test_footer_brand_mark_takes_the_footer_text_color(bg, fg):
    """The mark is drawn in the footer's text color, so it reads on a dark and a light
    footer alike, at the height of the text."""
    from playwright.sync_api import sync_playwright  # ty: ignore[import-not-found]

    css = (SHARED / "stylesheets/shared.css").read_text()
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            page.set_content(FOOTER.format(css=css, bg=bg, fg=fg))
            mark = page.locator(".footer-brand")
            box = mark.bounding_box()
            assert box is not None
            assert box["height"] == pytest.approx(40, abs=1)
            assert box["width"] == pytest.approx(40 * 0.583, abs=1)
            assert mark.evaluate("e => getComputedStyle(e).backgroundColor") == fg
            # The glyph is masked, not a filled box: on a transparent page only part of
            # the mark's box paints (the brand image is about a third ink).
            assert mark.evaluate("e => getComputedStyle(e).maskImage").startswith(
                'url("data:image/png'
            )
            from io import BytesIO

            from PIL import Image  # ty: ignore[import-not-found]

            page.evaluate("document.body.style.background = 'transparent'")
            alpha = Image.open(BytesIO(mark.screenshot(omit_background=True))).getchannel("A")
            counts = alpha.histogram()
            painted = sum(counts[129:]) / sum(counts)
            assert 0.05 < painted < 0.8, painted
            # Forced colors drop backgrounds; the mark keeps a system-color fill.
            page.emulate_media(forced_colors="active")
            fill = mark.evaluate("e => getComputedStyle(e).backgroundColor")
            assert fill not in ("rgba(0, 0, 0, 0)", "transparent")
        finally:
            browser.close()


def test_shared_css_carries_metric_matched_font_fallbacks(tmp_path: pathlib.Path) -> None:
    """Every fallback @font-face and stack in shared.css matches font_fallbacks.py."""
    mod = _load_font_fallbacks()
    css_path = SHARED / "stylesheets/shared.css"
    assert mod.check_css(css_path) == []
    cli = subprocess.run(
        [sys.executable, str(FONT_FALLBACKS_SCRIPT), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli.returncode == 0, cli.stderr

    css = css_path.read_text()
    for token in (
        '"Inter Fallback"',
        '"Inter Fallback DejaVu"',
        '"Inter Fallback Roboto"',
        '"JetBrains Mono Fallback"',
        '"JetBrains Mono Fallback DejaVu"',
    ):
        assert token in css

    # Verify fallback order in --md-text-font-family and --md-code-font-family.
    text_idx = css.index("--md-text-font-family:")
    text_end = css.index(";", text_idx)
    text_decl = css[text_idx:text_end]
    assert (
        text_decl.index("var(--md-text-font, _)")
        < text_decl.index('"Inter Fallback"')
        < text_decl.index("-apple-system")
    )

    code_idx = css.index("--md-code-font-family:")
    code_end = css.index(";", code_idx)
    code_decl = css[code_idx:code_end]
    assert (
        code_decl.index("var(--md-code-font, _)")
        < code_decl.index('"JetBrains Mono Fallback"')
        < code_decl.index("SFMono-Regular")
    )

    # Removing a fallback face or drifting an override fails the check.
    missing_face = css.replace('font-family: "Inter Fallback DejaVu";', 'font-family: "Removed";')
    missing_path = tmp_path / "missing.css"
    missing_path.write_text(missing_face)
    assert any("Inter Fallback DejaVu" in err for err in mod.check_css(missing_path))

    drifted = css.replace("size-adjust: 107.1194%;", "size-adjust: 100%;", 1)
    drifted_path = tmp_path / "drifted.css"
    drifted_path.write_text(drifted)
    assert any("Inter Fallback" in err for err in mod.check_css(drifted_path))


def test_font_fallbacks_extracts_real_font_metrics() -> None:
    """When fontTools and a recorded local TTF are present, live extraction matches the table."""
    pytest.importorskip("fontTools")
    mod = _load_font_fallbacks()
    candidates = {
        "dejavu-sans-400": pathlib.Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        "dejavu-mono-400": pathlib.Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
    }
    found = {k: p for k, p in candidates.items() if p.is_file()}
    if not found:
        if os.environ.get("CI"):
            pytest.fail("CI has no DejaVu fonts, so nothing checks the recorded metrics there")
        pytest.skip("DejaVu TTF files not installed on this host")
    for key, font_path in found.items():
        assert mod.extract_metrics(font_path) == mod.FALLBACK_METRICS[key]


@needs_browser
def test_font_fallbacks_parse_and_scale_in_browser() -> None:
    """Chromium parses every @font-face override and puts fallbacks between web and system fonts."""
    from playwright.sync_api import sync_playwright  # ty: ignore[import-not-found]

    css = (SHARED / "stylesheets/shared.css").read_text()
    html = (
        "<!doctype html><html><head>"
        "<style>:root{--md-text-font:'MissingWebInter';--md-code-font:'MissingWebMono';}</style>"
        f"<style>{css}</style>"
        "<style>"
        "body{font-family:var(--md-text-font-family);font-size:16px;}"
        "code{font-family:var(--md-code-font-family);font-size:16px;}"
        "</style></head><body>"
        "<p id='p'>Hello fallback metrics</p>"
        "<code id='c'>fallback_code()</code>"
        "</body></html>"
    )
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            page.set_content(html)
            rules = page.evaluate("""() => {
              const out = [];
              for (const ss of document.styleSheets) {
                for (const r of ss.cssRules) {
                  if (
                    r.type === CSSRule.FONT_FACE_RULE &&
                    r.style.fontFamily.includes("Fallback")
                  ) {
                    out.push({
                      family: r.style.fontFamily,
                      sizeAdjust: r.style.sizeAdjust,
                      ascent: r.style.ascentOverride,
                      descent: r.style.descentOverride,
                      lineGap: r.style.lineGapOverride,
                    });
                  }
                }
              }
              return out;
            }""")
            assert len(rules) == 10
            for rule in rules:
                assert rule["sizeAdjust"].endswith("%")
                assert rule["ascent"].endswith("%")
                assert rule["descent"].endswith("%")
                assert rule["lineGap"] == "0%"

            stacks = page.evaluate("""() => {
              const cs = getComputedStyle(document.body);
              return {
                text: cs.getPropertyValue("--md-text-font-family"),
                code: cs.getPropertyValue("--md-code-font-family"),
              };
            }""")
            assert '"Inter Fallback"' in stacks["text"]
            assert '"JetBrains Mono Fallback"' in stacks["code"]
            assert (
                stacks["text"].index("MissingWebInter")
                < stacks["text"].index('"Inter Fallback"')
                < stacks["text"].index("-apple-system")
            )
            assert (
                stacks["code"].index("MissingWebMono")
                < stacks["code"].index('"JetBrains Mono Fallback"')
                < stacks["code"].index("SFMono-Regular")
            )
        finally:
            browser.close()


def test_font_fallbacks_check_refuses_overrides_it_cannot_see(tmp_path: pathlib.Path) -> None:
    """A second face for one family and weight, a later body rule with another stack, or a
    lookalike selector ("tbody {") standing in for body all fail --check."""
    mod = _load_font_fallbacks()
    css = (SHARED / "stylesheets/shared.css").read_text()
    face = css[css.index("@font-face {") : css.index("}", css.index("@font-face {")) + 1]
    body = css[css.rindex("body {") :]
    cases = {
        "duplicate": css + "\n" + face.replace("107.1194%", "100%") + "\n",
        "later body": css + "\nbody {\n  --md-text-font-family: Arial, sans-serif;\n}\n",
        "tbody": css.replace(body, "t" + body),
    }
    for label, text in cases.items():
        path = tmp_path / f"{label.replace(' ', '_')}.css"
        path.write_text(text)
        assert mod.check_css(path), label
    # The well-formed file still passes, and a body rule setting other properties is fine.
    path = tmp_path / "ok.css"
    path.write_text(css + "\nbody {\n  color: red;\n}\n")
    assert mod.check_css(path) == []


def test_font_fallbacks_measure_skips_a_font_fc_match_substitutes(monkeypatch, capsys) -> None:
    """fc-match answers a missing font with another one; --measure reports it as not measured
    (exit 2) rather than measuring the substitute as drift."""
    import types

    mod = _load_font_fallbacks()
    monkeypatch.setitem(sys.modules, "brotli", types.ModuleType("brotli"))
    monkeypatch.setattr(mod, "_fetch_google_font_urls", lambda: {})
    monkeypatch.setattr(
        mod.subprocess, "check_output", lambda *a, **k: b"Some Other Sans|/nonexistent.ttf"
    )
    assert mod.measure_live() == 2
    out = capsys.readouterr().out
    assert out.count("SKIPPED") == 10 and "Some Other Sans" in out


def test_techne_css_reads_the_font_stacks_with_their_fallbacks() -> None:
    """techne's own stylesheets take fonts from --md-text-font-family / --md-code-font-family;
    a rule naming --md-text-font or --md-code-font alone skips shared.css's fallback faces."""
    import re

    for path in sorted((ROOT / "docs/stylesheets").rglob("*.css")):
        if path.name == "shared.css":
            continue
        for line in path.read_text().splitlines():
            if "font-family" in line:
                assert not re.search(r"--md-(text|code)-font\b(?!-)", line), (path, line)
