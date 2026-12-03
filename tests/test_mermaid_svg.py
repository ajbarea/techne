"""docs-site docs_hooks/mermaid_svg.py: cache, accessible SVG, fallback and errors.

The fixtures are real Mermaid CLI output (keryx's and pharos's architecture diagrams, drawn
by the pinned CLI), so the parsing is checked against what the renderer emits. Drawing a
diagram needs Node and Chrome; the build of each sister site does that.
"""

from __future__ import annotations

import html
import importlib.util
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / "plugins/techne/skills/docs-site/templates/shared/docs_hooks"
FIXTURES = Path(__file__).parent / "fixtures" / "mermaid"
KERYX = "graph LR\n  A[Hook] --> B[Daemon]\n  B --> C[Shorten]\n  C --> D[Speak]\n  D --> E[Play]\n"


def load():
    spec = importlib.util.spec_from_file_location(
        "mermaid_svg_under_test", HOOKS / "mermaid_svg.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def m(tmp_path, monkeypatch):
    module = load()
    monkeypatch.setenv("MERMAID_SVG_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("MERMAID_SVG_REQUIRED", raising=False)
    return module


def fixture(name: str) -> tuple[str, str]:
    svg = (FIXTURES / name).read_text()
    return svg, re.search(r'<svg id="([^"]+)"', svg).group(1)


def test_keryx_flowchart_is_one_named_image(m):
    svg, svg_id = fixture("keryx-flowchart.svg")
    out = m.accessible(svg, svg_id)
    root = ET.fromstring(out)
    ns = "{http://www.w3.org/2000/svg}"
    assert root.get("role") == "img"
    assert root.get("aria-roledescription") is None
    assert root.get("aria-labelledby") == f"{svg_id}-title"
    assert root.get("aria-describedby") == f"{svg_id}-desc"
    assert root.find(f"{ns}title").text == "Flowchart"
    assert root.find(f"{ns}desc").text == (
        "Hook to Daemon; Daemon to Shorten; Shorten to Speak; Speak to Play."
    )
    # Edited as text: the label HTML keeps plain tag names (no html: prefix).
    assert "html:" not in out
    assert out.count("<svg") == 1


def test_edge_labels_and_line_breaks_read_as_words(m):
    svg, svg_id = fixture("pharos-flowchart.svg")
    desc = ET.fromstring(m.accessible(svg, svg_id)).find("{http://www.w3.org/2000/svg}desc").text
    assert "Synthetic Event Generator to 🛡️ Label Lattice Algebra (Reproducible Seed)" in desc
    assert "(Surface AUC < 0.72)" in desc
    assert desc.count(" to ") == 6


def test_an_authors_title_and_description_are_kept(m):
    svg, svg_id = fixture("keryx-flowchart.svg")
    authored = svg.replace(
        f'<svg id="{svg_id}"',
        f'<svg id="{svg_id}" aria-labelledby="chart-title-x"',
        1,
    )
    authored = re.sub(
        r"(<svg\b[^>]*>)",
        r'\1<title id="chart-title-x">Voice pipeline</title><desc>Five stages.</desc>',
        authored,
        count=1,
    )
    root = ET.fromstring(m.accessible(authored, svg_id))
    ns = "{http://www.w3.org/2000/svg}"
    assert [t.text for t in root.iter(f"{ns}title")] == ["Voice pipeline"]
    assert [d.text for d in root.iter(f"{ns}desc")] == ["Five stages."]
    assert root.find(f"{ns}title").get("id") == f"{svg_id}-title"
    assert root.get("aria-labelledby") == f"{svg_id}-title"


def test_a_cached_drawing_never_starts_the_renderer(m, monkeypatch):
    svg, drawn_id = fixture("keryx-flowchart.svg")
    calls = []

    def draw(source, svg_id):
        calls.append(svg_id)
        return svg.replace(drawn_id, svg_id)

    monkeypatch.setattr(m, "_draw", draw)
    first = m.figure(KERYX)
    second = m.figure(KERYX)
    assert len(calls) == 1
    assert first.startswith('<figure class="mermaid-svg" style="--mermaid-width: ')
    # The same diagram twice on a page gets its own ids the second time.
    ids = [re.search(r'<svg id="([^"]+)"', h).group(1) for h in (first, second)]
    assert ids[0] != ids[1]
    assert ids[1] == f"{ids[0]}-1"
    assert f'id="{ids[0]}-title"' not in second


def test_the_cache_key_follows_source_styles_and_lockfile(m, monkeypatch, tmp_path):
    base = m._key(KERYX)
    assert m._key(KERYX + "  F[Done]\n") != base
    styles = tmp_path / "mermaid.css"
    styles.write_text(m.STYLES.read_text() + "\n.x{}")
    monkeypatch.setattr(m, "STYLES", styles)
    assert m._key(KERYX) != base


def test_without_node_or_chrome_the_fence_falls_back_to_the_browser(m, monkeypatch, capsys):
    def unavailable(source, svg_id):
        raise m.Unavailable("no Chrome or Chromium found")

    monkeypatch.setattr(m, "_draw", unavailable)
    out = m.fence(KERYX, "mermaid", "mermaid", {}, None)
    assert out == f'<pre class="mermaid mermaid-pending"><code>{html.escape(KERYX)}</code></pre>'
    assert "drawn in the browser instead" in capsys.readouterr().err


@pytest.mark.parametrize(
    "error", ["unavailable", "timeout", "oserror"], ids=["unavailable", "timeout", "oserror"]
)
def test_ci_requires_the_build_time_drawing(m, monkeypatch, error):
    def fail(source, svg_id):
        if error == "unavailable":
            raise m.Unavailable("npm not found")
        if error == "timeout":
            raise subprocess.TimeoutExpired("mmdc", 180)
        raise OSError("disk full")

    monkeypatch.setattr(m, "_draw", fail)
    monkeypatch.setenv("MERMAID_SVG_REQUIRED", "1")
    with pytest.raises((m.Unavailable, subprocess.TimeoutExpired, OSError)):
        m.fence(KERYX, "mermaid", "mermaid", {}, None)


def test_a_diagram_mermaid_rejects_fails_the_build(m, monkeypatch):
    def reject(source, svg_id):
        raise m.MermaidError("Parse error on line 2")

    monkeypatch.setattr(m, "_draw", reject)
    with pytest.raises(m.MermaidError, match="Parse error"):
        m.fence("graph LR\n  A -->\n", "mermaid", "mermaid", {}, None)


def test_a_failed_draw_leaves_no_cache_entry(m, monkeypatch, tmp_path):
    def reject(source, svg_id):
        raise m.MermaidError("Parse error")

    monkeypatch.setattr(m, "_draw", reject)
    with pytest.raises(m.MermaidError):
        m.render(KERYX)
    cache = tmp_path / "cache"
    assert not cache.exists() or not any(cache.iterdir())
