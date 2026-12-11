"""docs-site docs_hooks/mermaid_svg.py: cache, accessible SVG, fallback and errors.

The fixtures are real Mermaid CLI output (keryx's and pharos's architecture diagrams, drawn
by the pinned CLI), so the parsing is checked against what the renderer emits. Drawing a
diagram needs Node and Chrome; the build of each sister site does that.
"""

from __future__ import annotations

import atexit
import html
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / "plugins/techne/skills/docs-site/templates/shared/docs_hooks"
FIXTURES = Path(__file__).parent / "fixtures" / "mermaid"
KERYX = "graph LR\n  A[Hook] --> B[Daemon]\n  B --> C[Shorten]\n  C --> D[Speak]\n  D --> E[Play]\n"


def load(hooks: Path = HOOKS, name: str = "mermaid_svg"):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", hooks / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def svg_id_of(svg: str) -> str:
    match = re.search(r'<svg id="([^"]+)"', svg)
    assert match is not None, "no <svg id> in the drawing"
    return match.group(1)


def child(root: ET.Element, tag: str) -> ET.Element:
    found = root.find(f"{{http://www.w3.org/2000/svg}}{tag}")
    assert found is not None, f"no <{tag}>"
    return found


def text_of(root: ET.Element, tag: str) -> str:
    text = child(root, tag).text
    assert text is not None, f"<{tag}> is empty"
    return text


@pytest.fixture
def m(tmp_path, monkeypatch):
    module = load()
    monkeypatch.setenv("MERMAID_SVG_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("MERMAID_SVG_REQUIRED", raising=False)
    yield module
    atexit.unregister(module._finish)
    module._renderer.close()


def found(pattern: str, text: str, flags: int = 0, group: int = 1) -> str:
    """The first match's group, failing the test when nothing matches."""
    m = re.search(pattern, text, flags)
    assert m is not None, f"no match for {pattern!r}"
    return m.group(group)


def fixture(name: str) -> tuple[str, str]:
    svg = (FIXTURES / name).read_text()
    return svg, svg_id_of(svg)


def test_keryx_flowchart_is_one_named_image(m):
    svg, svg_id = fixture("keryx-flowchart.svg")
    out = m.accessible(svg, svg_id)
    root = ET.fromstring(out)
    assert root.get("role") == "img"
    assert root.get("aria-roledescription") is None
    assert root.get("aria-labelledby") == f"{svg_id}-title"
    assert root.get("aria-describedby") == f"{svg_id}-desc"
    assert text_of(root, "title") == "Flowchart"
    assert text_of(root, "desc") == (
        "Hook to Daemon; Daemon to Shorten; Shorten to Speak; Speak to Play."
    )
    # Edited as text: the label HTML keeps plain tag names (no html: prefix).
    assert "html:" not in out
    assert out.count("<svg") == 1


def test_edge_labels_and_line_breaks_read_as_words(m):
    svg, svg_id = fixture("pharos-flowchart.svg")
    desc = text_of(ET.fromstring(m.accessible(svg, svg_id)), "desc")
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
    assert child(root, "title").get("id") == f"{svg_id}-title"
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
    # The wide drawing and its top-to-bottom twin, each drawn once.
    assert len(calls) == 2
    assert first.startswith('<figure class="mermaid-svg" data-motion="pulse" style="--fig-step:')
    # The same diagram twice on a page gets its own ids the second time.
    ids = [svg_id_of(h) for h in (first, second)]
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


@pytest.mark.parametrize(
    ("toml", "font"),
    [
        ('[project.theme.font]\ntext = "Fira Sans"\n', "Fira Sans"),
        ("[project.theme]\nfont = false\n", None),
        ('[project.theme]\nvariant = "classic"\n', "Roboto"),
        ("[project]\n", "Inter"),
        (None, "Inter"),
    ],
    ids=["named", "off", "classic", "default", "no-file"],
)
def test_the_site_font_is_read_as_zensical_resolves_it(m, monkeypatch, tmp_path, toml, font):
    monkeypatch.chdir(tmp_path)
    if toml is not None:
        (tmp_path / "zensical.toml").write_text(toml)
    m.site_font.cache_clear()
    assert m.site_font() == font


def test_the_render_page_gets_the_site_font_and_its_variable(m):
    sheets = m._font_css("Fira Sans")
    assert sheets[0].startswith("https://fonts.googleapis.com/css?family=Fira+Sans:")
    rule = urllib.parse.unquote(sheets[1].removeprefix("data:text/css,"))
    assert rule == f':root{{--md-mermaid-font-family:"Fira Sans",{m.SYSTEM_FONTS}}}'
    # font = false: no web font, the system stack alone.
    assert [s[:13] for s in m._font_css(None)] == ["data:text/css"]


def test_the_cache_key_follows_the_font(m, monkeypatch):
    base = m._key(KERYX)
    monkeypatch.setattr(m, "site_font", lambda: "Fira Sans")
    assert m._key(KERYX) != base


FAKE_RENDERER = r"""
import { createInterface } from "node:readline";
const say = (o) => process.stdout.write(JSON.stringify(o) + "\n");
if (process.env.FAKE_NO_START) {
  say({ error: "Chrome would not start", kind: "unavailable" });
  process.exit(3);
}
if (process.env.FAKE_START_NOISE) {
  process.stdout.write("notice: starting chrome\n");
}
say({ ready: true });
const rl = createInterface({ input: process.stdin });
for await (const line of rl) {
  const { source, svgId } = JSON.parse(line);
  if (source.includes("BAD")) say({ error: "Parse error on line 1", kind: "mermaid" });
  else if (source.includes("FONT"))
    say({ error: "Failed to load stylesheet", kind: "unavailable" });
  else if (source.includes("DIE")) process.exit(1);
  else if (source.includes("NOISE")) process.stdout.write("debug: renderer stdout noise\n");
  else if (source.includes("LIST_JSON")) process.stdout.write("[1, 2, 3]\n");
  else if (source.includes("SLOW")) {
    const t = setTimeout(() => say({ svg: `<svg id="${svgId}">slow</svg>` }), 5000);
    rl.once("close", () => {
      clearTimeout(t);
      process.exit(0);
    });
  } else if (source.includes("CRASH")) {
    say({ error: "Chrome stopped: Connection closed.", kind: "unavailable" });
    process.exit(4);
  }
  else say({ svg: `<svg id="${svgId}">${process.pid}</svg>` });
}
"""


@pytest.fixture
def fake(m, monkeypatch, tmp_path):
    if not shutil.which("node"):
        pytest.skip("node not installed")
    script = tmp_path / "render.mjs"
    script.write_text(FAKE_RENDERER)
    monkeypatch.setattr(m, "RENDERER", script)
    monkeypatch.setattr(m, "_chrome", lambda: "/no/chrome")
    monkeypatch.setattr(m, "_install", lambda: None)
    monkeypatch.chdir(tmp_path)
    renderer = m._Renderer()
    yield renderer
    renderer.close()


def test_one_renderer_process_draws_every_diagram(m, fake):
    first = fake.draw("graph LR\n A-->B\n", "d1")
    second = fake.draw("graph LR\n B-->C\n", "d2")
    assert first.startswith('<svg id="d1">') and second.startswith('<svg id="d2">')
    assert first.split(">")[1] == second.split(">")[1]  # the same process (pid) drew both


def test_renderer_errors_map_to_a_bad_diagram_or_an_unusable_renderer(m, fake):
    with pytest.raises(m.MermaidError, match="Parse error"):
        fake.draw("BAD", "d1")
    pid = fake.draw("ok", "d2").split(">")[1]  # a bad diagram keeps the renderer
    with pytest.raises(m.Unavailable, match="stylesheet"):
        fake.draw("FONT", "d3")
    after = fake.draw("graph LR\n A-->B\n", "d4")
    assert after.startswith('<svg id="d4">')
    assert after.split(">")[1] != pid  # an unusable renderer is replaced, not reused


def test_a_renderer_that_dies_is_reported_and_restarted(m, fake):
    pid = fake.draw("ok", "d1").split(">")[1]
    with pytest.raises(m.Unavailable, match="stopped"):
        fake.draw("DIE", "d2")
    assert fake.draw("ok", "d3").split(">")[1] != pid


def test_a_renderer_that_cannot_start_is_unavailable(m, fake, monkeypatch):
    monkeypatch.setenv("FAKE_NO_START", "1")
    with pytest.raises(m.Unavailable, match="Chrome would not start"):
        fake.draw("ok", "d1")


def test_a_chrome_crash_is_unavailable_and_the_next_diagram_gets_a_fresh_renderer(m, fake):
    pid = fake.draw("ok", "d1").split(">")[1]
    with pytest.raises(m.Unavailable, match="Chrome stopped"):
        fake.draw("CRASH", "d2")
    assert fake.draw("ok", "d3").split(">")[1] != pid


def test_a_lockfile_bump_reinstalls_the_renderer(m, monkeypatch, tmp_path):
    lock = tmp_path / "package-lock.json"
    lock.write_text('{"v": 1}')
    installed = tmp_path / "node_modules" / "cli" / "package.json"
    monkeypatch.setattr(m, "LOCK", lock)
    monkeypatch.setattr(m, "INSTALLED", installed)
    monkeypatch.setattr(m, "STAMP", tmp_path / "node_modules" / ".stamp")
    monkeypatch.setattr(m.shutil, "which", lambda name: "/usr/bin/npm")
    runs = []

    def npm_ci(*args, **kwargs):
        runs.append(args[0])
        installed.parent.mkdir(parents=True, exist_ok=True)
        installed.write_text("{}")
        return subprocess.CompletedProcess(args[0], 0, "", "")

    monkeypatch.setattr(m.subprocess, "run", npm_ci)
    m._install()
    m._install()
    assert len(runs) == 1  # an unchanged lockfile installs once
    lock.write_text('{"v": 2}')
    m._install()
    assert len(runs) == 2  # a bumped lockfile installs again


def test_the_cache_key_follows_the_font_stylesheets(m, monkeypatch):
    keys = {m._key("graph LR\n A-->B\n")}
    monkeypatch.setattr(m, "SYSTEM_FONTS", "Georgia,serif")
    keys.add(m._key("graph LR\n A-->B\n"))
    monkeypatch.setattr(m, "GOOGLE_FONTS", m.GOOGLE_FONTS.replace("300,", ""))
    keys.add(m._key("graph LR\n A-->B\n"))
    assert len(keys) == 3


def test_after_the_renderer_fails_the_rest_of_the_build_falls_back_at_once(m, monkeypatch):
    calls = []

    def draw(source, svg_id):
        calls.append(svg_id)
        raise m.Unavailable("the site font did not load")

    monkeypatch.setattr(m, "_draw", draw)
    first = m.fence("graph LR\n A-->B\n", "mermaid", "mermaid", {}, None)
    second = m.fence("graph LR\n B-->C\n", "mermaid", "mermaid", {}, None)
    assert len(calls) == 1  # the second diagram never waits on the renderer
    assert 'class="mermaid mermaid-pending"' in first and "mermaid-pending" in second


# A folder holding `npm ci` of docs_hooks/package-lock.json, outside the repo: installed in
# the template, its packages would meet every tool that walks the repo. validate.yml sets it.
CLI_DIR = os.environ.get("MERMAID_SVG_CLI_DIR")


def need_real_renderer(m) -> None:
    """Skip without node, the Mermaid CLI or Chrome locally; on CI (which installs them in
    validate.yml) fail instead, so the real render.mjs is always exercised there."""
    missing = [
        what
        for what, ok in (
            ("node", shutil.which("node")),
            ("the Mermaid CLI (MERMAID_SVG_CLI_DIR)", m.INSTALLED.exists()),
            ("Chrome", m._chrome()),
        )
        if not ok
    ]
    if missing:
        if os.environ.get("CI"):
            pytest.fail(f"CI must run the real renderer; missing {', '.join(missing)}")
        pytest.skip(f"needs {', '.join(missing)}")


@pytest.fixture
def real(monkeypatch, tmp_path):
    """The real render.mjs and Chrome, from a copy of docs_hooks linked to the installed CLI;
    no web font (no network), in an empty site dir."""
    hooks = tmp_path / "docs_hooks"
    hooks.mkdir()
    for name in ("mermaid_svg.py", "render.mjs", "mermaid.css", "package.json"):
        shutil.copy(HOOKS / name, hooks / name)
    shutil.copy(HOOKS / "package-lock.json", hooks / "package-lock.json")
    if CLI_DIR:
        (hooks / "node_modules").symlink_to(Path(CLI_DIR).resolve() / "node_modules")
    module = load(hooks)
    need_real_renderer(module)
    monkeypatch.setenv("MERMAID_SVG_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("MERMAID_SVG_REQUIRED", raising=False)
    monkeypatch.setattr(module, "_install", lambda: None)
    site = tmp_path / "site"
    site.mkdir()
    monkeypatch.chdir(site)
    (site / "zensical.toml").write_text("[project.theme]\nfont = false\n")
    yield module
    atexit.unregister(module._finish)
    module._renderer.close()


BAD_DIAGRAMS = {
    # A syntax error Mermaid throws.
    "flowchart parse error": "graph LR\n  a --> --> b",
    # Semantic errors whose messages name no parse error.
    "gantt invalid date": "gantt\n  dateFormat YYYY-MM-DD\n  section S\n  t1 :a1, notadate, 3d",
    "gitGraph unknown branch": "gitGraph\n  commit\n  merge nosuchbranch",
    # Answered with Mermaid's error picture instead of an exception.
    "pie syntax error": 'pie title P\n  "a" 1 2 3',
}


@pytest.mark.parametrize("source", BAD_DIAGRAMS.values(), ids=BAD_DIAGRAMS.keys())
def test_a_bad_diagram_fails_as_the_diagrams_and_is_never_cached(real, source):
    with pytest.raises(real.MermaidError):
        real.render(source)
    cache = real._cache_dir()
    assert not cache.exists() or not list(cache.glob("*.svg"))


def test_the_renderer_survives_bad_diagrams_and_draws_the_next_good_one(real):
    good = "graph LR\n  A --> B"
    assert "<svg" in real.render(good)
    pid = real._renderer.proc.pid
    for source in BAD_DIAGRAMS.values():
        with pytest.raises(real.MermaidError):
            real.render(source)
    assert "<svg" in real.render("graph LR\n  B --> C")
    assert real._renderer.proc.pid == pid  # one renderer throughout


def test_a_label_naming_the_error_attribute_is_still_a_drawing(real):
    svg = real.render('graph LR\n  A["aria-roledescription=#quot;error#quot;"] --> B')
    assert 'aria-roledescription="flowchart-v2"' in svg


def test_a_font_that_will_not_load_is_the_renderer_not_the_diagram(real, monkeypatch):
    # Port 9 (discard) refuses connections, the way a blocked font host does.
    monkeypatch.setattr(real, "_font_css", lambda font: ["http://127.0.0.1:9/font.css"])
    renderer = real._Renderer()
    try:
        with pytest.raises(real.Unavailable):
            renderer.draw("graph LR\n A-->B\n", "d1")
    finally:
        renderer.close()


def test_a_hung_install_trips_the_breaker_and_drawing_is_retried_after_a_minute(m, monkeypatch):
    calls = []
    clock = [1000.0]

    def draw(source, svg_id):
        calls.append(svg_id)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired("npm ci", 600)
        return f'<svg id="{svg_id}" xmlns="http://www.w3.org/2000/svg"></svg>'

    monkeypatch.setattr(m, "_draw", draw)
    monkeypatch.setattr(m.time, "monotonic", lambda: clock[0])
    m.fence("graph LR\n A-->B\n", "mermaid", "mermaid", {}, None)
    m.fence("graph LR\n B-->C\n", "mermaid", "mermaid", {}, None)
    assert len(calls) == 1  # a timeout trips the breaker like any fallback error
    clock[0] += m.RETRY_AFTER + 1
    out = m.fence("graph LR\n C-->D\n", "mermaid", "mermaid", {}, None)
    assert len(calls) == 2 and "mermaid-pending" not in out  # a minute on, drawing resumes


# ---- Figures: role shapes, the narrow twin, the pulse, slimming ----

ROLES_SOURCE = """flowchart LR
    S["EMG sensor"]:::device --> F["Bandpass filter"]:::process
    F --> C["Classifier"]:::model
    C --> L[("Gesture log")]:::data
    C --> P["Speakers"]:::output
"""


def drawing_of(m, monkeypatch, name: str):
    """Make every draw return this fixture (its ids renamed to the asked-for id); a source
    turned top to bottom draws at half the width, as a left-to-right chain does."""
    svg, drawn_id = fixture(name)
    width = float(found(r"max-width: ([\d.]+)px", svg))
    turned = re.sub(r"max-width: [\d.]+px", f"max-width: {width / 2:.0f}px", svg, count=1)
    calls = []

    def draw(source, svg_id):
        calls.append(source)
        first = source.lstrip().splitlines()[0]
        return (turned if first.endswith(("TB", "BT")) else svg).replace(drawn_id, svg_id)

    monkeypatch.setattr(m, "_draw", draw)
    return calls


def test_role_nodes_get_their_shape_unless_the_author_chose_one(m):
    nodes = {
        "S": ("EMG sensor", {"node", "default", "device"}),
        "C": ("Classifier", {"node", "default", "model"}),
        "L": ("Gesture log", {"node", "default", "data"}),
        "X": ("Plain", {"node", "default"}),
    }
    roles = m.roles_of(nodes, ROLES_SOURCE)
    assert roles == {"S": "device", "C": "model", "L": "data"}
    # L was drawn as its author's cylinder, not the plain rectangle.
    plain = {"S", "C", "X"}
    out = m.with_shapes(ROLES_SOURCE + "  X[Plain]\n", roles, plain)
    assert "  S@{ shape: notch-rect }" in out
    assert "  C@{ shape: fr-rect }" in out
    assert "L@{" not in out  # [( )] is the author's own shape
    assert "X@{" not in out  # no role
    assert m.with_shapes(ROLES_SOURCE + "  C@{ shape: diam }\n", roles, plain).count("C@{") == 1
    assert m.with_shapes("flowchart LR\n  A[a]", {}) == "flowchart LR\n  A[a]"


def test_a_class_the_author_styles_is_not_a_role(m):
    nodes = {"A": ("a", {"node", "warning"}), "B": ("b", {"node", "data"})}
    source = "flowchart LR\n  classDef warning,other fill:#ffd\n  A:::warning --> B:::data\n"
    assert m.roles_of(nodes, source) == {"B": "data"}


def test_role_nodes_are_marked_for_the_figure_styles(m):
    svg, svg_id = fixture("roles-flowchart.svg")
    out = m.tag_roles(svg, svg_id, {"S": "device", "C": "model"})
    classes = {
        g.get("id"): g.get("class") or ""
        for g in ET.fromstring(out).iter("{http://www.w3.org/2000/svg}g")
        if "node" in (g.get("class") or "").split()
    }
    assert classes[f"{svg_id}-flowchart-S-0"].endswith(" fig-device")
    assert sum("fig-" in c for c in classes.values()) == 2


def test_a_diagram_that_is_not_a_flowchart_gets_no_roles_or_pulse(m, monkeypatch):
    svg, drawn_id = fixture("keryx-flowchart.svg")
    state = svg.replace(
        'aria-roledescription="flowchart-v2"', 'aria-roledescription="stateDiagram"'
    )
    calls = []

    def draw(source, svg_id):
        calls.append(source)
        return state.replace(drawn_id, svg_id)

    monkeypatch.setattr(m, "_draw", draw)
    out = m.figure(
        "stateDiagram-v2\n  classDef warning fill:#f96\n  [*] --> Busy\n  class Busy warning\n"
    )
    assert len(calls) == 1  # no second draw with shapes added
    assert "@{" not in calls[0]
    assert "data-motion" not in out and "fig-legend" not in out
    assert 'class="fig-pulse"' not in out


def test_a_turned_drawing_that_comes_out_wider_is_not_used(m, monkeypatch):
    wide, wide_id = fixture("keryx-flowchart.svg")
    width = float(found(r"max-width: ([\d.]+)px", wide))
    wider = re.sub(r"max-width: [\d.]+px", f"max-width: {width * 1.5:.0f}px", wide, count=1)

    def draw(source, svg_id):
        return (wider if source.startswith("graph TB") else wide).replace(wide_id, svg_id)

    monkeypatch.setattr(m, "_draw", draw)
    out = m.figure(KERYX)
    assert "fig-narrow" not in out and "fig-only" in out and "@container" not in out


def test_a_flowchart_with_no_direction_still_pulses(m):
    edges = [("L_A_B_0", "A", "B", "")]
    assert m.steps("flowchart\n  A --> B\n", edges) == {"L_A_B_0": 0}
    assert m.steps("graph\n  A --> B\n", edges) == {"L_A_B_0": 0}
    assert m.flipped("flowchart\n  A --> B\n") is None


def test_a_state_diagram_with_a_role_named_class_still_builds(real):
    svg = real.figure(
        "stateDiagram-v2\n  classDef warning fill:#f96\n  [*] --> Busy\n  class Busy warning\n"
    )
    assert "<svg" in svg and "@{" not in svg and "fig-warning" not in svg


def test_every_role_shape_draws_as_a_small_primitive(m):
    # Mermaid draws stadium, doc and delay as 20-40 KB hand-drawn paths; the legend's
    # swatches name the same shapes.
    assert {shape for shape, _ in m.ROLES.values()} <= {
        "notch-rect",
        "rect",
        "fr-rect",
        "cyl",
        "lean-r",
        "rounded",
    }
    assert {shape for shape, _ in m.ROLES.values()} <= set(m.SWATCHES)


def test_a_left_to_right_part_turns_top_to_bottom(m):
    assert m.flipped("graph LR\n  a --> b") == "graph TB\n  a --> b"
    assert m.flipped("flowchart RL\n  a --> b") == "flowchart BT\n  a --> b"
    nested = "flowchart TD\n  subgraph s\n    direction LR\n    a --> b\n  end"
    assert m.flipped(nested) == nested.replace("direction LR", "direction TB")
    assert m.flipped("flowchart TD\n  a --> b") is None
    assert m.flipped("sequenceDiagram\n  A->>B: hi") is None


def test_the_pulse_runs_link_by_link_in_flow_order(m):
    edges = [
        ("L_A_B_0", "A", "B", ""),
        ("L_B_C_0", "B", "C", ""),
        ("L_B_D_0", "B", "D", ""),
        ("L_D_E_0", "D", "E", ""),
        ("L_E_B_0", "E", "B", ""),  # a loop back
    ]
    head = "flowchart TD\n"
    assert m.steps(head, edges) == {
        "L_A_B_0": 0,
        "L_B_C_0": 1,
        "L_B_D_0": 1,
        "L_D_E_0": 2,
        "L_E_B_0": 3,
    }
    routed = m.steps(head + "%% motion: A B D E\n", edges)
    assert routed == {"L_A_B_0": 0, "L_B_D_0": 1, "L_D_E_0": 2}
    # A pair with no link (here D to B) is passed over and leaves no empty step.
    assert m.steps(head + "%% motion: A B C D B\n", edges) == {"L_A_B_0": 0, "L_B_C_0": 1}
    assert m.steps(head + "%% motion: none\n", edges) == {}
    assert m.steps("sequenceDiagram\n", edges) == {}
    # A cycle with no start node still runs.
    ring = [("L_X_Y_0", "X", "Y", ""), ("L_Y_X_0", "Y", "X", "")]
    assert sorted(m.steps(head, ring).values()) == [0, 1]


def test_a_route_that_follows_no_link_warns_and_runs_nothing(m, capsys):
    assert m.steps("flowchart TD\n%% motion: Q R\n", [("L_A_B_0", "A", "B", "")]) == {}
    assert "follows no link" in capsys.readouterr().err


@pytest.mark.parametrize("count", [1, 2, 5, 8, 9, 20, 60])
def test_the_whole_pulse_ends_inside_five_seconds(m, count):
    step = m.step_seconds(count)
    assert step <= m.STEP_MAX
    assert step * count <= m.MOTION_BUDGET < 5  # WCAG 2.2.2: moving content over 5 s needs a pause


def test_each_moving_link_gets_one_pulse_path_on_its_own_line(m):
    svg, _ = fixture("keryx-flowchart.svg")
    out = m.with_pulse(svg, {"L_A_B_0": 0, "L_C_D_0": 2})
    root = ET.fromstring(out)
    ns = "{http://www.w3.org/2000/svg}"
    pulses = [p for p in root.iter(f"{ns}path") if p.get("class") == "fig-pulse"]
    assert [p.get("style") for p in pulses] == ["--fig-i:0", "--fig-i:2"]
    links = {p.get("data-id"): p.get("d") for p in root.iter(f"{ns}path") if p.get("data-id")}
    assert [p.get("d") for p in pulses] == [links["L_A_B_0"], links["L_C_D_0"]]
    assert all(p.get("pathLength") == "1" for p in pulses)
    assert m.with_pulse(svg, {}) == svg


def test_slim_drops_what_the_drawing_never_uses(m):
    svg, _ = fixture("pharos-flowchart.svg")
    out = m.slim(svg)
    assert len(out) < len(svg) * 0.75
    style = found(r"<style>(.*?)</style>", out, re.S)
    assert ".flowchart-link" in style and ".nodeLabel" in style
    assert "classGroup" not in style and "messageLine0" not in style
    assert "data-points=" not in out
    used = set(re.findall(r"url\(#([^)]+)\)", out))
    markers = set(re.findall(r'<marker\b[^>]*\bid="([^"]+)"', out))
    assert used and used <= markers and markers <= used
    ET.fromstring(out)  # still one well-formed SVG


def test_a_role_figure_names_each_role_in_its_legend_and_description(m, monkeypatch):
    drawing_of(m, monkeypatch, "roles-flowchart.svg")
    out = m.figure(ROLES_SOURCE)
    legend = found(r'<figcaption class="fig-legend">(.*?)</figcaption>', out)
    assert re.findall(r"</svg>([^<]+)</li>", legend) == [
        "Device",
        "Process",
        "Model",
        "Data",
        "Output",
    ]
    desc = found(r"<desc[^>]*>([^<]*)</desc>", out)
    assert "EMG sensor (device) to Bandpass filter;" in desc
    assert "Classifier (model) to Gesture log (data)" in desc
    assert out.count('class="fig-pulse"') == 8  # four links, in the wide and narrow drawings
    assert f"--fig-step: {m.step_seconds(3)}s" in out


def test_one_role_needs_no_legend(m):
    assert m._legend({"process"}) == ""
    assert m._legend({"good", "critical"}) == ""
    assert m._legend({"device", "process"}).count("<li") == 2


def test_a_wide_left_to_right_figure_swaps_to_its_narrow_twin_by_width(m, monkeypatch):
    calls = drawing_of(m, monkeypatch, "keryx-flowchart.svg")
    out = m.figure(KERYX)
    assert [c.splitlines()[0] for c in calls] == ["graph LR", "graph TB"]
    wide, narrow = re.findall(r'<svg id="([^"]+)"[^>]*class="(fig-\w+)', out)
    assert [wide[1], narrow[1]] == ["fig-wide", "fig-narrow"]
    width = float(found(r"--mermaid-width: (\d+)", out))
    threshold = int(width * m.MIN_SCALE + 0.999)
    assert f"#{narrow[0]}{{display:none}}" in out
    assert (
        f"@container (width < {threshold}px){{#{wide[0]}{{display:none}}"
        f"#{narrow[0]}{{display:block}}}}"
    ) in out
    assert "container-type:inline-size" in out


def test_a_figure_that_fits_a_phone_is_drawn_once(m, monkeypatch):
    calls = drawing_of(m, monkeypatch, "pharos-flowchart.svg")
    out = m.figure("flowchart TB\n  a --> b\n")
    assert len(calls) == 1 and "fig-narrow" not in out and "fig-only" in out


def test_a_figure_too_wide_for_a_phone_warns(m, monkeypatch, capsys):
    drawing_of(m, monkeypatch, "keryx-flowchart.svg")
    m.figure("flowchart TB\n  a --> b\n")  # cannot turn, and the drawing is wide
    assert "scrolls sideways on a 390 px phone" in capsys.readouterr().err


def test_a_role_shape_draws_small_with_the_real_renderer(real):
    svg = real.render("flowchart LR\n  A[a]:::output --> B[b]\n  A@{ shape: lean-r }\n")
    node = found(r'<g class="node default output".*?</g>', svg, re.S, group=0)
    assert len(node) < 2000


def test_the_nodes_drawn_plain_are_read_from_the_drawing(m):
    svg, svg_id = fixture("roles-flowchart.svg")
    # F has the explicit plain shape; S, C and P were given role shapes, L its author's [( )].
    assert m.plain_nodes(ET.fromstring(svg), svg_id) == {"F"}
    svg, svg_id = fixture("keryx-flowchart.svg")
    assert m.plain_nodes(ET.fromstring(svg), svg_id) == {"A", "B", "C", "D", "E"}


def test_a_node_id_inside_a_label_is_not_an_authors_shape(m):
    source = 'flowchart LR\n  A["call RF(x)"] --> RF[Forest]:::model\n'
    assert "  RF@{ shape: fr-rect }" in m.with_shapes(source, {"RF": "model"}, {"A", "RF"})


@pytest.mark.parametrize(
    ("source", "direction"),
    [
        ("flowchart LR\n  A --> B", "LR"),
        ("graph LR;\n  A --> B", "LR"),
        ("graph LR; A --> B", "LR"),
        ("flowchart\n  A --> B", None),
        ("flowchart-elk TD\n  A --> B", "TD"),
        ("%% a comment\n\nflowchart RL\n  A --> B", "RL"),
        ("%%{init: {'flowchart': {'curve': 'basis'}}}%%\nflowchart LR\n  A --> B", "LR"),
        ("%%{init: {\n  'theme': 'base'\n}}%%\nflowchart LR\n  A --> B", "LR"),
        ("---\nconfig:\n  flowchart:\n    curve: basis\n---\nflowchart LR\n  A --> B", "LR"),
        ("---\ntitle: Pipeline\n---\ngraph TB\n  A --> B", "TB"),
        ("graph >\n  A --> B", ">"),
        ("graph <\n  A --> B", "<"),
        ("graph v\n  A --> B", "v"),
        ("graph ^\n  A --> B", "^"),
    ],
)
def test_the_flowchart_header_is_read_where_mermaid_reads_it(m, source, direction):
    head = m.header(source)
    assert head is not None and head.group(1) == direction
    turned = m.flipped(source)
    if direction in m.TURN:
        assert turned is not None
        assert m.header(turned).group(1) == m.TURN[direction]
        assert turned.count("curve") == source.count("curve")  # front matter untouched


@pytest.mark.parametrize(
    "source",
    [
        "stateDiagram-v2\n  [*] --> A",
        "sequenceDiagram\n  A->>B: flowchart LR",
        "---\nconfig:\n  flowchart:\n    curve: basis\n---\nstateDiagram-v2\n  [*] --> A",
        "classDiagram\n  class graph",
    ],
)
def test_other_diagrams_have_no_flowchart_header(m, source):
    assert m.header(source) is None and m.flipped(source) is None


STAGES = """flowchart TD
    subgraph capture ["Signal capture"]
        direction LR
        BR["BioRadio"] -->|raw EMG| GUI["GUI (hackathon_gui.py)"]
    end
    subgraph bridge ["Real-time bridge"]
        direction LR
        CR --> SP --> PP --> RF
    end
    subgraph audio ["Audio output"]
        direction LR
        MC --> FS --> SPK
    end
    capture -->|"LSL stream"| bridge
    bridge -->|"gesture"| audio
"""


SUBGRAPH_SVG = """<svg xmlns="http://www.w3.org/2000/svg" id="s">
<g class="cluster" id="s-outer"><rect x="0" y="0" width="400" height="300"/></g>
<g transform="translate(10, 10)"><g class="cluster" id="s-inner">
<rect x="10" y="10" width="150" height="120"/></g></g>
<g class="node default" id="s-flowchart-X-0" transform="translate(80, 70)"/>
<g class="node default" id="s-flowchart-Z-1" transform="translate(300, 200)"/>
<g class="node default" id="s-flowchart-OUT-2" transform="translate(600, 50)"/>
</svg>"""


def test_a_subgraph_holds_the_nodes_drawn_inside_its_box(m):
    found = m.members(ET.fromstring(SUBGRAPH_SVG), "s")
    assert found == {"outer": {"inner", "X", "Z"}, "inner": {"X"}}


def test_links_between_subgraphs_pulse_after_the_links_inside_them(m):
    pairs = [
        ("BR", "GUI"),
        ("CR", "SP"),
        ("SP", "PP"),
        ("PP", "RF"),
        ("MC", "FS"),
        ("FS", "SPK"),
        ("capture", "bridge"),
        ("bridge", "audio"),
    ]
    edges = [(f"L_{a}_{b}_0", a, b, "") for a, b in pairs]
    inside = {
        "capture": {"BR", "GUI"},
        "bridge": {"CR", "SP", "PP", "RF"},
        "audio": {"MC", "FS", "SPK"},
    }
    at = m.steps(STAGES, edges, inside)
    order = [f"{a}-{b}" for a, b in sorted(pairs, key=lambda p: at[f"L_{p[0]}_{p[1]}_0"])]
    assert order == [
        "BR-GUI",
        "capture-bridge",
        "CR-SP",
        "SP-PP",
        "PP-RF",
        "bridge-audio",
        "MC-FS",
        "FS-SPK",
    ]
    assert sorted(set(at.values())) == list(range(8))


def test_the_turned_twin_reuses_the_roles_already_read(m, monkeypatch):
    calls = drawing_of(m, monkeypatch, "roles-flowchart.svg")
    out = m.figure(ROLES_SOURCE)
    # The first draw reads roles; every role node here already has its shape (F is the
    # plain rectangle a process draws), so the only other draw is the turned twin.
    assert len(calls) == 2 and calls[1].startswith("flowchart TB")
    assert "@{" not in calls[1]
    assert out.count(m.FIGURE_CSS) == 1  # the twin does not repeat the page-wide rules


def test_figure_css_keeps_an_unstyled_pulse_unseen_and_follows_the_shrink_floor(m):
    assert ".fig-pulse{fill:none;opacity:0}" in m.FIGURE_CSS
    assert f"*{m.MIN_SCALE}px)" in m.FIGURE_CSS


def test_an_inline_shape_the_author_wrote_is_kept(m):
    source = 'flowchart LR\n  IN --> BR@{ shape: rect }\n  class BR device\n  X["say BR@{ hi }"]\n'
    assert m.with_shapes(source, {"BR": "device"}, {"IN", "BR", "X"}) == source
    quoted = 'flowchart LR\n  X["say BR@{ hi }"] --> BR\n'
    assert "BR@{ shape: notch-rect }" in m.with_shapes(quoted, {"BR": "device"}, {"X", "BR"})


def test_a_process_node_drawn_plain_needs_no_second_draw(m):
    source = "flowchart LR\n  A:::process --> B\n"
    assert m.with_shapes(source, {"A": "process"}, {"A", "B"}) == source


def test_only_a_figure_with_a_twin_is_a_size_container(m, monkeypatch):
    drawing_of(m, monkeypatch, "keryx-flowchart.svg")
    assert m.figure(KERYX).startswith('<figure class="mermaid-svg fig-twin"')
    drawing_of(m, monkeypatch, "pharos-flowchart.svg")
    assert m.figure("flowchart TB\n  a --> b\n").startswith('<figure class="mermaid-svg"')
    assert "container-type" not in m.FIGURE_CSS.split("fig-twin")[0]


@pytest.mark.parametrize("token", ["LR", "RL", "TB", "TD", "BT", ">", "<", "v", "^"])
def test_the_header_reads_each_direction_as_mermaid_draws_it(real, token):
    """Differential: Mermaid's own drawing says whether a direction runs across the page."""
    source = f"graph {token}\n  A[one] --> B[two] --> C[three] --> D[four]\n"
    head = real.header(source)
    assert head is not None and head.group(1) == token
    view = found(r'viewBox="([^"]+)"', real.render(source)).split()
    across = float(view[2]) > float(view[3])
    assert across == (token in real.TURN), f"graph {token} drew {view}"
    turned = real.flipped(source)
    if across:
        view = found(r'viewBox="([^"]+)"', real.render(turned)).split()
        assert float(view[2]) < float(view[3]), f"turned graph {token} drew {view}"


def test_subgraph_members_come_from_the_real_drawing(real):
    svg = real.render(STAGES)
    found_members = real.members(ET.fromstring(svg), svg_id_of(svg))
    assert found_members == {
        "capture": {"BR", "GUI"},
        "bridge": {"CR", "SP", "PP", "RF"},
        "audio": {"MC", "FS", "SPK"},
    }


NESTED_SVG = """<svg xmlns="http://www.w3.org/2000/svg" id="n">
<g class="cluster" id="n-outer"><rect x="0" y="0" width="400" height="400"/></g>
<g class="cluster" id="n-inner"><rect x="150" y="150" width="120" height="120"/></g>
<g class="node default" id="n-flowchart-A-0" transform="translate(200, 200)"/>
</svg>"""


def test_a_subgraph_holds_another_only_when_its_whole_box_is_inside(m):
    # The outer box's centre (200, 200) lies inside the inner box; that is not containment.
    assert m.members(ET.fromstring(NESTED_SVG), "n") == {"outer": {"inner", "A"}, "inner": {"A"}}


def acyclic(found: dict[str, set[str]]) -> bool:
    seen: set[str] = set()

    def walk(node: str, path: set[str]) -> bool:
        if node in path:
            return False
        if node in seen:
            return True
        seen.add(node)
        return all(walk(n, path | {node}) for n in found.get(node, ()) if n in found)

    return all(walk(n, set()) for n in found)


def test_nested_subgraphs_from_the_real_drawing_hold_each_other_one_way(real):
    source = (
        "flowchart TB\n  subgraph outer\n    subgraph inner\n      A --> B\n    end\n"
        "    C\n  end\n  outer --> Y\n  inner --> W\n"
    )
    svg = real.render(source)
    found_members = real.members(ET.fromstring(svg), svg_id_of(svg))
    assert acyclic(found_members), found_members
    assert found_members["outer"] >= {"inner", "A", "B", "C"}
    assert found_members["inner"] == {"A", "B"}


def test_a_hand_drawn_flowchart_is_left_as_drawn_with_a_warning(real, capsys):
    source = (
        "---\nconfig:\n  look: handDrawn\n---\nflowchart LR\n  A[a]:::device --> B[b] --> C[c]\n"
    )
    out = real.figure(source)
    assert "fig-device" not in out and "data-motion" not in out and "fig-legend" not in out
    assert "look: handDrawn keeps its own drawing" in capsys.readouterr().err


def test_a_hand_drawn_state_diagram_gets_no_flowchart_warning(m, monkeypatch, capsys):
    svg, drawn_id = fixture("keryx-flowchart.svg")
    rough_state = svg.replace(
        'aria-roledescription="flowchart-v2"', 'aria-roledescription="stateDiagram"'
    ).replace('class="node default"', 'class="rough-node default"')
    monkeypatch.setattr(m, "_draw", lambda source, svg_id: rough_state.replace(drawn_id, svg_id))
    out = m.figure("---\nconfig:\n  look: handDrawn\n---\nstateDiagram-v2\n  [*] --> Busy\n")
    assert "data-motion" not in out and "fig-legend" not in out
    assert "look: handDrawn" not in capsys.readouterr().err


def test_a_hand_drawn_state_diagram_gets_no_flowchart_warning_real(real, capsys):
    source = (
        "---\nconfig:\n  look: handDrawn\n---\n"
        "stateDiagram-v2\n  [*] --> Active\n  Active --> Done\n"
    )
    out = real.figure(source)
    assert "<svg" in out and "data-motion" not in out
    assert "look: handDrawn" not in capsys.readouterr().err


def test_an_inline_classdef_is_the_authors_own(m):
    nodes = {"A": ("x", {"node", "data"})}
    assert m.roles_of(nodes, "graph LR; classDef data fill:#f00; A:::data --> B") == {}


def test_a_cycle_is_entered_where_the_flow_reaches_it(m):
    # Drawn C->D first, but the flow enters at A, then B, so B->C runs before C->D.
    edges = [
        ("L_C_D_0", "C", "D", ""),
        ("L_A_B_0", "A", "B", ""),
        ("L_B_C_0", "B", "C", ""),
        ("L_C_B_0", "C", "B", ""),
    ]
    at = m.steps("flowchart TD\n", edges)
    assert at["L_A_B_0"] < at["L_B_C_0"] < at["L_C_D_0"]


def test_slim_splits_selector_lists_only_at_top_level_commas(m):
    assert m._selectors("#i :is(.a,.b) rect,#i .c") == ["#i :is(.a,.b) rect", "#i .c"]
    assert m._needs('#i [stroke-width="1.5"].node rect') == {"node"}
    assert m._needs("#i :not(.x).node") == {"node"}
    svg = (
        '<svg id="i"><style>#i :is(.a,.b) rect{fill:red}#i .gone{fill:blue}</style>'
        '<g class="a"/></svg>'
    )
    out = m.slim(svg)
    assert "#i :is(.a,.b) rect{fill:red}" in out and ".gone" not in out


def test_needs_ignores_dots_inside_attribute_values(m):
    assert m._needs('a[href$=".svg"]') == set()
    assert m._needs('#i a[href$=".svg"].node') == {"node"}
    svg = (
        '<svg id="i"><style>#i a[href$=".svg"]{fill:red}#i .gone{fill:blue}</style>'
        '<a href="diagram.svg"/></svg>'
    )
    out = m.slim(svg)
    assert '#i a[href$=".svg"]{fill:red}' in out and ".gone" not in out


def test_a_wide_hand_drawn_flowchart_warns_once(m, monkeypatch, capsys):
    svg, drawn_id = fixture("keryx-flowchart.svg")
    rough = svg.replace('class="node default"', 'class="rough-node default"')

    def draw(source, svg_id):
        return rough.replace(drawn_id, svg_id)

    monkeypatch.setattr(m, "_draw", draw)
    m.figure(KERYX)
    assert capsys.readouterr().err.count("look: handDrawn") == 1


# ---- Cache manifest and pruning ----


def test_render_records_fresh_draws_and_cache_hits_in_manifest(m, monkeypatch, tmp_path):
    s1 = "graph LR\n  A --> B\n"
    s2 = "graph LR\n  B --> C\n"
    monkeypatch.setattr(m, "_draw", lambda source, svg_id: f'<svg id="{svg_id}"/>')
    m.render(s1)
    m.render(s2)
    m.render(s1)
    m._finish()

    cache = tmp_path / "cache"
    manifest = tmp_path / "cache.used"
    assert manifest.is_file()
    assert not (cache / "cache.used").exists()
    assert set(manifest.read_text(encoding="utf-8").splitlines()) == {m._key(s1), m._key(s2)}

    # A second build starts fresh with the warm cache and uses only s1: cache hits still get
    # recorded, and s2 is dropped from the new manifest.
    second = load()
    try:
        monkeypatch.setattr(
            second, "_draw", lambda source, svg_id: pytest.fail("cache hit should not draw")
        )
        second.render(s1)
        second._finish()
        assert manifest.read_text(encoding="utf-8").splitlines() == [second._key(s1)]
    finally:
        atexit.unregister(second._finish)
        second._renderer.close()


def test_failed_draw_is_not_recorded_in_manifest(m, monkeypatch, tmp_path):
    def draw(source, svg_id):
        if "BAD" in source:
            raise m.MermaidError("Parse error")
        return f'<svg id="{svg_id}"/>'

    monkeypatch.setattr(m, "_draw", draw)
    with pytest.raises(m.MermaidError):
        m.render("graph LR\n  BAD --> B\n")
    good = "graph LR\n  A --> B\n"
    m.render(good)
    with pytest.raises(m.MermaidError):
        m.render("graph LR\n  BAD --> C\n")
    m._finish()
    assert (tmp_path / "cache.used").read_text(encoding="utf-8").splitlines() == [m._key(good)]


def test_build_that_renders_nothing_writes_an_empty_manifest_and_prunes_stale_svgs(tmp_path):
    site = tmp_path / "site"
    (site / "docs").mkdir(parents=True)
    (site / "docs" / "index.md").write_text("# Empty\n")
    hooks = site / "docs_hooks"
    hooks.mkdir()
    (hooks / "__init__.py").write_text("")
    for name in ("mermaid_svg.py", "prune_cache.py", "mermaid.css", "render.mjs", "package.json"):
        shutil.copy(HOOKS / name, hooks / name)
    shutil.copy(HOOKS / "package-lock.json", hooks / "package-lock.json")
    (site / "zensical.toml").write_text(
        '[project]\nsite_name = "empty"\n'
        "[project.markdown_extensions.pymdownx.superfences]\n"
        'custom_fences = [{ name = "mermaid", class = "mermaid", '
        'format = "docs_hooks.mermaid_svg.fence" }]\n'
    )
    cache = site / ".cache" / "mermaid-svg"
    cache.mkdir(parents=True)
    stale = cache / f"{KEY_A}.svg"
    stale.write_text("<svg/>")
    manifest = site / ".cache" / "mermaid-svg.used"
    manifest.write_text(f"{KEY_A}\n")
    # Never inherit a real cache path: this build writes an empty manifest and prunes.
    env = {k: v for k, v in os.environ.items() if not k.startswith("MERMAID_SVG_")}

    build = subprocess.run(
        [sys.executable, "-m", "zensical", "build", "--clean"],
        cwd=site,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    assert build.returncode == 0, build.stderr
    assert manifest.is_file()
    assert manifest.read_text(encoding="utf-8") == ""

    pruned = subprocess.run(
        [sys.executable, str(hooks / "prune_cache.py")],
        cwd=site,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert pruned.returncode == 0, pruned.stderr
    assert not stale.exists()


KEY_A, KEY_B, KEY_C, KEY_D = (f"{n:064x}" for n in range(1, 5))


def test_prune_keeps_used_drops_unused_and_handles_empty_manifest(tmp_path):
    prune_mod = load(name="prune_cache")
    cache = tmp_path / "cache"
    cache.mkdir()
    for name in (f"{KEY_A}.svg", f"{KEY_B}.svg", f"{KEY_C}.svg", "notes.txt"):
        (cache / name).write_text("x")
    manifest = tmp_path / "cache.used"
    manifest.write_text(f"{KEY_A}\n{KEY_B}\n")

    assert prune_mod.prune(cache, manifest) == (2, 1)
    assert (cache / f"{KEY_A}.svg").is_file()
    assert (cache / f"{KEY_B}.svg").is_file()
    assert (cache / "notes.txt").is_file()
    assert not (cache / f"{KEY_C}.svg").exists()

    manifest.write_text("")
    assert prune_mod.prune(cache, manifest) == (0, 2)
    assert not (cache / f"{KEY_A}.svg").exists()
    assert not (cache / f"{KEY_B}.svg").exists()
    assert (cache / "notes.txt").is_file()


@pytest.mark.parametrize(
    "name", ["logo.svg", "deadbeef.svg", f"{'AB' * 32}.svg", f"{KEY_A}0.svg", f"x{KEY_A}.svg"]
)
def test_prune_never_deletes_an_svg_that_is_not_a_drawing_key(tmp_path, name):
    # MERMAID_SVG_CACHE can point anywhere; only the renderer's own key-named files may go.
    prune_mod = load(name="prune_cache")
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / name).write_text("<svg/>")
    (cache / f"{KEY_D}.svg").write_text("<svg/>")
    manifest = tmp_path / "cache.used"
    manifest.write_text("")

    assert prune_mod.prune(cache, manifest) == (0, 1)
    assert (cache / name).is_file()
    assert not (cache / f"{KEY_D}.svg").exists()


def test_prune_deletes_nothing_when_manifest_is_missing(tmp_path):
    prune_mod = load(name="prune_cache")
    cache = tmp_path / "cache"
    cache.mkdir()
    for name in (f"{KEY_A}.svg", f"{KEY_B}.svg"):
        (cache / name).write_text("<svg/>")

    assert prune_mod.prune(cache, tmp_path / "cache.used") == (0, 0)
    assert (cache / f"{KEY_A}.svg").is_file()
    assert (cache / f"{KEY_B}.svg").is_file()


def test_a_manifest_that_cannot_be_written_never_fails_a_render_and_is_removed(
    m, monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr(m, "_draw", lambda source, svg_id: f'<svg id="{svg_id}"/>')
    manifest = tmp_path / "cache.used"
    manifest.write_text(f"{KEY_A}\n")  # an older build's list must not survive
    good = "graph LR\n  A --> B\n"
    assert "<svg" in m.render(good)

    def refuse(*args, **kwargs):
        raise PermissionError("read-only")

    monkeypatch.setattr(m.tempfile, "mkstemp", refuse)
    m._finish()
    assert not manifest.exists()
    assert "the cache is not pruned" in capsys.readouterr().err
    assert load(name="prune_cache").prune(tmp_path / "cache", manifest) == (0, 0)


@pytest.mark.parametrize("cache", ["", "rel/cache", "/abs/dir/cache", "rel/cache/"])
def test_renderer_and_prune_agree_on_the_manifest_path(monkeypatch, tmp_path, cache):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MERMAID_SVG_CACHE", cache)
    renderer = load()
    try:
        prune_mod = load(name="prune_cache")
        assert renderer._manifest_path() == prune_mod.manifest_path(prune_mod.cache_dir())
        assert renderer._cache_dir() == prune_mod.cache_dir()
    finally:
        atexit.unregister(renderer._finish)
        renderer._renderer.close()


def test_prune_cli_uses_env_var_and_flags(tmp_path):
    script = str(HOOKS / "prune_cache.py")
    cache = tmp_path / "cache"
    env = {**os.environ, "MERMAID_SVG_CACHE": str(cache)}

    missing = subprocess.run([sys.executable, script], env=env, capture_output=True, text=True)
    assert missing.returncode == 0
    assert "no manifest, skipped" in missing.stdout

    cache.mkdir()
    (cache / f"{KEY_A}.svg").write_text("<svg/>")
    (cache / f"{KEY_B}.svg").write_text("<svg/>")
    manifest = tmp_path / "cache.used"
    manifest.write_text(f"{KEY_A}\n")

    ran = subprocess.run([sys.executable, script], env=env, capture_output=True, text=True)
    assert ran.returncode == 0
    assert "kept 1, pruned 1" in ran.stdout
    assert (cache / f"{KEY_A}.svg").is_file()
    assert not (cache / f"{KEY_B}.svg").exists()

    (cache / f"{KEY_C}.svg").write_text("<svg/>")
    flagged = subprocess.run(
        [sys.executable, script, "--cache", str(cache), "--manifest", str(manifest)],
        capture_output=True,
        text=True,
    )
    assert flagged.returncode == 0
    assert "kept 1, pruned 1" in flagged.stdout
    assert (cache / f"{KEY_A}.svg").is_file()
    assert not (cache / f"{KEY_C}.svg").exists()


# ---- #531 edge cases: stdout noise, Windows queue reader, per-page ids, underscore edges ----


@pytest.mark.parametrize(
    ("trigger", "env_var", "detail"),
    [
        ("NOISE", None, "non-JSON output"),
        ("LIST_JSON", None, "expected a JSON object"),
        ("ok", "FAKE_START_NOISE", "non-JSON output"),
    ],
    ids=["draw-noise", "non-dict-json", "start-noise"],
)
def test_non_json_renderer_reply_falls_back_and_fails_when_required(
    m, fake, monkeypatch, capsys, trigger, env_var, detail
):
    monkeypatch.setattr(m, "_renderer", fake)
    if env_var:
        monkeypatch.setenv(env_var, "1")
    source = f"graph LR\n  {trigger} --> B\n"
    out = m.fence(source, "mermaid", "mermaid", {}, None)
    assert out == f'<pre class="mermaid mermaid-pending"><code>{html.escape(source)}</code></pre>'
    assert "drawn in the browser instead" in capsys.readouterr().err
    assert fake.proc is None  # a noisy or desynced renderer is closed, not reused

    monkeypatch.setattr(m, "_broken", None)
    monkeypatch.setenv("MERMAID_SVG_REQUIRED", "1")
    with pytest.raises(m.Unavailable, match=detail):
        m.fence(source, "mermaid", "mermaid", {}, None)
    assert fake.proc is None


def test_windows_queue_reader_draws_without_select_and_respects_timeout(m, fake, monkeypatch):
    monkeypatch.setattr(m, "_USE_QUEUE", True)
    monkeypatch.setattr(
        m.select, "select", lambda *a, **kw: pytest.fail("select called on the queue path")
    )
    first = fake.draw("graph LR\n  A --> B\n", "d1")
    second = fake.draw("graph LR\n  B --> C\n", "d2")
    assert first.split(">")[1] == second.split(">")[1]
    assert fake._reader is not None and fake._lines is not None

    monkeypatch.setattr(m, "RENDER_TIMEOUT", 0.05)
    with pytest.raises(m.Unavailable, match="stopped or timed out"):
        fake.draw("SLOW", "d3")
    assert fake.proc is None and fake._reader is None and fake._lines is None

    monkeypatch.setattr(m, "RENDER_TIMEOUT", 180)
    third = fake.draw("graph LR\n  C --> D\n", "d4")
    assert third.startswith('<svg id="d4">')
    with pytest.raises(m.Unavailable, match="stopped"):
        fake.draw("DIE", "d5")


def test_linux_select_timeout_preserves_existing_behaviour(m, fake, monkeypatch):
    monkeypatch.setattr(m, "_USE_QUEUE", False)
    assert fake.draw("graph LR\n  A --> B\n", "d1").startswith('<svg id="d1">')
    monkeypatch.setattr(m, "RENDER_TIMEOUT", 0.05)
    with pytest.raises(m.Unavailable, match="stopped or timed out"):
        fake.draw("SLOW", "d2")
    assert fake.proc is None


def test_windows_queue_reader_works_with_the_real_renderer(real, monkeypatch):
    monkeypatch.setattr(real, "_USE_QUEUE", True)
    monkeypatch.setattr(
        real.select, "select", lambda *a, **kw: pytest.fail("select called on the queue path")
    )
    svg = real.render("graph LR\n  A --> B\n")
    assert "<svg" in svg
    assert real._renderer._reader is not None


def test_repeated_diagrams_are_unique_per_page_and_stable_across_rebuilds(m, monkeypatch):
    import markdown

    drawing_of(m, monkeypatch, "keryx-flowchart.svg")

    page_with_two = f"# One\n\n```mermaid\n{KERYX}```\n\n```mermaid\n{KERYX}```\n"
    page_with_one = f"# Two\n\n```mermaid\n{KERYX}```\n"

    # Markdown instance reused across pages (reset or not): each convert() gets fresh page ids.
    md = markdown.Markdown(
        extensions=["pymdownx.superfences"],
        extension_configs={
            "pymdownx.superfences": {
                "custom_fences": [
                    {
                        "name": "mermaid",
                        "class": "mermaid",
                        "format": m.fence,
                    }
                ]
            }
        },
    )
    html1 = md.convert(page_with_two)
    md.reset()
    html2 = md.convert(page_with_one)
    html1_rebuild = md.convert(page_with_two)

    ids1 = re.findall(r'<svg id="([^"]+)"', html1)
    ids2 = re.findall(r'<svg id="([^"]+)"', html2)
    ids1_rebuild = re.findall(r'<svg id="([^"]+)"', html1_rebuild)
    assert len(ids1) == 4  # wide + narrow twin for each of the two diagrams on page 1
    assert ids1[2] == f"{ids1[0]}-1"
    assert ids1[3] == f"{ids1[1]}-1"
    assert ids2 == ids1[:2]  # page 2 starts at the base id, not -2
    assert ids1_rebuild == ids1  # rebuilding page 1 keeps the exact same ids


def test_zensical_build_gives_two_pages_the_same_base_id_and_stable_rebuilds(tmp_path):
    """Real Zensical render pipeline across pages and repeated page rebuilds."""
    pytest.importorskip("zensical")

    site = tmp_path / "site"
    (site / "docs").mkdir(parents=True)
    hooks = site / "docs_hooks"
    hooks.mkdir()
    (hooks / "__init__.py").write_text("")
    names = ("mermaid_svg.py", "mermaid.css", "render.mjs", "package.json", "package-lock.json")
    for name in names:
        shutil.copy(HOOKS / name, hooks / name)
    if CLI_DIR:
        (hooks / "node_modules").symlink_to(Path(CLI_DIR).resolve() / "node_modules")

    config_toml = (
        '[project]\nsite_name = "repeat-test"\n'
        "[project.theme]\nfont = false\n"
        "[project.markdown_extensions.pymdownx.superfences]\n"
        'custom_fences = [{ name = "mermaid", class = "mermaid", '
        'format = "docs_hooks.mermaid_svg.fence" }]\n'
    )
    (site / "zensical.toml").write_text(config_toml)

    # Check whether Node, the Mermaid CLI, and Chrome are available before running real renders.
    mod = load(hooks)
    try:
        need_real_renderer(mod)
    finally:
        atexit.unregister(mod._finish)
        mod._renderer.close()

    diagram = "flowchart TB\n  A[Start] --> B[End]\n"
    p1 = f"# Page 1\n\n```mermaid\n{diagram}```\n\n```mermaid\n{diagram}```\n"
    p2 = f"# Page 2\n\n```mermaid\n{diagram}```\n"
    (site / "docs" / "p1.md").write_text(p1)
    (site / "docs" / "p2.md").write_text(p2)

    # Run inside a subprocess so zensical's global config/module import stays isolated.
    # _install is disabled just like in the real fixture: node_modules links to the shared CLI_DIR.
    probe = (
        "import json, re\n"
        "import docs_hooks.mermaid_svg as ms\n"
        "from zensical.config import parse_config\n"
        "from zensical.markdown.render import render\n"
        "ms._install = lambda: None\n"
        "parse_config('zensical.toml')\n"
        "p1 = open('docs/p1.md').read()\n"
        "p2 = open('docs/p2.md').read()\n"
        "r1 = render(p1, 'p1.md', 'p1/')\n"
        "r2 = render(p2, 'p2.md', 'p2/')\n"
        "r1b = render(p1, 'p1.md', 'p1/')\n"
        'ids = lambda h: re.findall(r\'<svg id="([^"]+)"\', h)\n'
        "print(json.dumps([ids(r1['content']), ids(r2['content']), ids(r1b['content'])]))\n"
    )
    env = {
        **os.environ,
        "MERMAID_SVG_CACHE": str(tmp_path / "cache"),
        "MERMAID_SVG_REQUIRED": "1",
        "PYTHONPATH": str(site),
    }
    res = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=site,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    assert res.returncode == 0, res.stderr
    ids_p1, ids_p2, ids_p1_rebuild = json.loads(res.stdout.strip().splitlines()[-1])
    assert len(ids_p1) == 2
    assert ids_p1[1] == f"{ids_p1[0]}-1"
    assert ids_p2 == [ids_p1[0]]
    assert ids_p1_rebuild == ids_p1


def test_underscore_link_ids_pick_the_edge_present_in_source(m):
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" id="m">'
        '<g class="node default" id="m-flowchart-a-0"><text>Alpha</text></g>'
        '<g class="node default" id="m-flowchart-b_c-1"><text>Bravo Charlie</text></g>'
        '<g class="node default" id="m-flowchart-a_b-2"><text>Alpha Bravo</text></g>'
        '<g class="node default" id="m-flowchart-c-3"><text>Charlie</text></g>'
        '<path data-id="L_a_b_c_0" d="M0,0 L10,10"/>'
        "</svg>"
    )
    root = ET.fromstring(svg)
    nodes = m._nodes(root, "m")

    src_ab_c = "flowchart LR\n  a\n  b_c\n  a_b --> c\n"
    assert m._edges(root, nodes, src_ab_c) == [("L_a_b_c_0", "a_b", "c", "")]
    desc = text_of(ET.fromstring(m.accessible(svg, "m", source=src_ab_c)), "desc")
    assert desc == "Alpha Bravo to Charlie."

    src_a_bc = "flowchart LR\n  a --> b_c\n  a_b\n  c\n"
    assert m._edges(root, nodes, src_a_bc) == [("L_a_b_c_0", "a", "b_c", "")]
    desc2 = text_of(ET.fromstring(m.accessible(svg, "m", source=src_a_bc)), "desc")
    assert desc2 == "Alpha to Bravo Charlie."


@pytest.mark.parametrize(
    "source",
    [
        (
            'flowchart LR\n  %% a --> b_c\n  x["a --> b_c"] --> a\n'
            "  y[a --> b_c] --> b_c\n  a_b --> c\n"
        ),
        "flowchart LR\n  a --> x\n  y --> b_c\n  a_b:::device -->|go| c:::data\n",
        "flowchart LR\n  a --> x\n  y --> b_c\n  a_b -- go --> c\n",
        "flowchart LR\n  a --> x\n  y --> b_c\n  a_b -. go .-> c\n",
        "flowchart LR\n  a --> x\n  y --> b_c\n  a_b == go ==> c\n",
        "flowchart LR\n  a --> x\n  y --> b_c\n  x & a_b --> c & y\n",
        "flowchart LR\n  a --> x\n  y --> b_c\n  a_b@{ shape: rect } --> c\n",
    ],
    ids=[
        "comments-and-labels",
        "roles-and-pipe",
        "inline-dash",
        "dotted",
        "thick",
        "ampersand",
        "shape-attr",
    ],
)
def test_underscore_link_ids_handle_mermaid_edge_variants(m, source):
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" id="m">'
        '<g class="node default" id="m-flowchart-a-0"><text>A</text></g>'
        '<g class="node default" id="m-flowchart-b_c-1"><text>BC</text></g>'
        '<g class="node default" id="m-flowchart-a_b-2"><text>AB</text></g>'
        '<g class="node default" id="m-flowchart-c-3"><text>C</text></g>'
        '<g class="node default" id="m-flowchart-x-4"><text>X</text></g>'
        '<g class="node default" id="m-flowchart-y-5"><text>Y</text></g>'
        '<path data-id="L_a_b_c_0" d="M0,0 L10,10"/>'
        "</svg>"
    )
    edges = m._edges(ET.fromstring(svg), m._nodes(ET.fromstring(svg), "m"), source)
    assert edges == [("L_a_b_c_0", "a_b", "c", "")]


def test_underscore_link_ids_end_to_end_description_and_pulse_with_real_renderer(real):
    # a --> a_b --> c beside b_c --> d: L_a_b_c_0 is a_b --> c (step 1), not a --> b_c (step 0).
    source = (
        "flowchart TB\n"
        '  a["Alpha"] --> a_b["Alpha Bravo"] --> c["Charlie"]\n'
        '  b_c["Bravo Charlie"] --> d["Delta"]\n'
    )
    out = real.figure(source)
    desc = found(r"<desc[^>]*>([^<]*)</desc>", out)
    assert "Alpha Bravo to Charlie" in desc
    assert "Alpha to Bravo Charlie" not in desc

    svg = real.render(source)
    root = ET.fromstring(svg)
    svg_id = svg_id_of(svg)
    edges = real._edges(root, real._nodes(root, svg_id), source)
    at = real.steps(source, edges, real.members(root, svg_id))
    assert at["L_a_a_b_0"] == 0
    assert at["L_a_b_c_0"] == 1
    assert at["L_b_c_d_0"] == 0


# Link syntaxes with the (from, to) pair real Mermaid 11 links them by (its L_<from>_<to>_<n>
# ids, read from a render of each line); the differential test below re-asks Mermaid itself.
LINK_SYNTAX = {
    "A --> B": {("A", "B")},
    "A ---> B": {("A", "B")},
    "A ----> B": {("A", "B")},
    "A ===> B": {("A", "B")},
    "A ====> B": {("A", "B")},
    "A --- B": {("A", "B")},
    "A -.-> B": {("A", "B")},
    "A --o B": {("A", "B")},
    "A o--o B": {("A", "B")},
    "A <--> B": {("A", "B")},
    "A --text--> B": {("A", "B")},
    "A-- text -->B": {("A", "B")},
    "A ==text==> B": {("A", "B")},
    "A -.text.-> B": {("A", "B")},
    "A -- t --- B": {("A", "B")},
    "box-->bee": {("box", "bee")},
    "A>flag] --> B": {("A", "B")},
    "A --> B --> C": {("A", "B"), ("B", "C")},
    "A --- B --> C": {("A", "B"), ("B", "C")},
    "A & B --> C & D": {("A", "C"), ("A", "D"), ("B", "C"), ("B", "D")},
    "A -->|a b| B -->|c| C": {("A", "B"), ("B", "C")},
}


@pytest.mark.parametrize("line", list(LINK_SYNTAX))
def test_source_edges_read_each_link_syntax_as_mermaid_does(m, line):
    assert m._source_edges(f"flowchart LR\n  {line}\n") == LINK_SYNTAX[line]


def test_source_edges_agree_with_the_link_ids_real_mermaid_emits(real):
    for line, pairs in LINK_SYNTAX.items():
        svg = real.render(f"flowchart LR\n  {line}\n")
        emitted = {tuple(e.split("_")[1:3]) for e in re.findall(r'data-id="(L_[^"]+)"', svg)}
        assert emitted == pairs, line


def test_close_leaves_a_pipe_that_a_live_reader_still_blocks_on(m):
    """A reader thread stuck in readline() holds the stream's lock; close() must not wait on it."""
    import threading

    read_fd, write_fd = os.pipe()
    stdout = open(read_fd, encoding="utf-8")
    lines, reader = m._start_reader(stdout)

    class Dead:
        stdin = None

        def __init__(self):
            self.stdout = stdout

        def poll(self):
            return 0

    r = m._Renderer()
    r.proc, r._lines, r._reader = Dead(), lines, reader
    done = threading.Event()
    threading.Thread(target=lambda: (r.close(), done.set()), daemon=True).start()
    try:
        assert done.wait(5), "close() hung on a stream its reader thread still holds"
        assert r.proc is None and r._reader is None and r._lines is None
    finally:
        os.close(write_fd)  # EOF: the reader ends and the stream can be closed
        reader.join(5)
        stdout.close()
