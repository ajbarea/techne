"""Draw ```mermaid fences as inline SVG while a Zensical site builds.

Shared by every sister docs site. The canonical copy is in techne
(plugins/techne/skills/docs-site/templates/shared/); edit it there and run the docs-site
sync, never in a site.

zensical.toml names fence() as the mermaid fence's format, and the site builds with
`python -m zensical build` so this directory imports. Diagrams are drawn by render.mjs, one
Node process and one Chrome for the whole build, with the Mermaid CLI pinned in
package-lock.json (the Mermaid release Zensical loads in the browser) and Zensical's own
diagram styles (mermaid.css), so a diagram looks as it did when the browser drew it and
follows the site's light and dark colours through CSS variables. The site's text font is
loaded before Mermaid measures a label, so each label fits the font the page paints.
Drawings are cached under .cache/mermaid-svg/ by a hash of the source, the styles, the
renderer, the font and the lockfile, so an unchanged diagram never starts a browser. Each
build records every key it reads or draws in .cache/mermaid-svg.used beside the cache when
it exits (empty when nothing was drawn), so CI can prune old drawings after a --clean build
and before saving the cache.

When Node or Chrome is missing the fence falls back to Zensical's browser rendering, with a
warning; MERMAID_SVG_REQUIRED=1 (set in CI) turns that into a build error. A diagram
Mermaid cannot parse is always a build error.

Figures. In a flowchart, a node tagged with a role class (`A:::device`, or `class A,B
model`) gets that role's shape, unless the author gave it one, and the role's colour from
the site's --md-figure-* tokens (figures.css); a legend under the figure names the roles
drawn. A class the author styles with its own classDef is theirs, not a role. A flowchart
with a left-to-right part that would shrink its labels below 12 px on a phone is drawn a
second time all top to bottom, and the figure shows whichever fits its width. Each flowchart
with links carries one motion: a pulse that runs along its links in the order they flow,
once each time the figure comes into view and within five seconds (WCAG 2.2.2). A
`%% motion: A B C` line routes the pulse along those nodes only; `%% motion: none` turns it
off. Reduced motion shows the finished figure with no pulse.
"""

from __future__ import annotations

import atexit
import functools
import glob
import hashlib
import html
import itertools
import json
import os
import queue
import re
import select
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import IO, Any

HERE = Path(__file__).resolve().parent
STYLES = HERE / "mermaid.css"
LOCK = HERE / "package-lock.json"
RENDERER = HERE / "render.mjs"
INSTALLED = HERE / "node_modules" / "@mermaid-js" / "mermaid-cli" / "package.json"
# The lockfile's hash, written after npm ci: a lockfile bump reinstalls instead of reusing
# the old Mermaid (and caching its drawings under the new lockfile's key).
STAMP = HERE / "node_modules" / ".mermaid-svg-lock"
RENDER_TIMEOUT = 180
GOOGLE_FONTS = "https://fonts.googleapis.com/css?family={family}:300,400,500,700&display=block"
# Zensical's fallbacks after the text font (--md-text-font-family).
SYSTEM_FONTS = "-apple-system,BlinkMacSystemFont,Helvetica,Arial,sans-serif"
# Zensical's browser config (its bundle's mermaid.initialize call), plus its styles.
CONFIG = {
    "startOnLoad": False,
    "theme": "default",
    "themeVariables": {"dropShadow": "none"},
    "sequence": {"actorFontSize": "16px", "messageFontSize": "16px", "noteFontSize": "16px"},
}
# The figure's layout, carried in each SVG's own <style> so the renderer needs no site CSS.
# The SVG is sized from its viewBox before first paint, so nothing moves as the page
# loads. A wide diagram shrinks to fit only down to MIN_SCALE of its drawn size; past that
# its figure scrolls sideways. Zensical's figure rule (centred, fit-content) would collapse a
# 100%-wide SVG. Only a figure with a twin is a size container: containment would collapse
# a figure in a shrink-to-fit box (a table cell, a card) to no width. The pulse paths stay
# unfilled and unseen here even when the site has not loaded figures.css, which runs them.
# A diagram shrinks to fit its column down to this share of its drawn size, so a 16 px
# label stays 12 px; past that the figure scrolls sideways.
MIN_SCALE = 0.75
FIGURE_CSS = (
    ".md-typeset figure.mermaid-svg{display:block;width:auto;max-width:none;margin:1em 0;"
    "overflow-x:auto;line-height:normal}"
    ".md-typeset figure.mermaid-svg.fig-twin{container-type:inline-size}"
    ".md-typeset figure.mermaid-svg>svg{display:block;height:auto;margin-inline:auto;"
    f"min-width:calc(var(--mermaid-width,0)*{MIN_SCALE}px)}}"
    ".md-typeset figure.mermaid-svg:focus-visible{outline:.1rem solid var(--md-accent-fg-color);"
    "outline-offset:.1rem}"
    ".fig-pulse{fill:none;opacity:0}"
)
# The text column on a 390 px phone: 343 to 350 px on the sister sites (measured), so 340.
PHONE_COLUMN = 340
# Role classes, the shape each draws as (Mermaid's flowchart shape names), and the word the
# legend shows. Each shape draws as one small SVG primitive: Mermaid draws others (stadium,
# doc, delay) as hand-drawn paths of 20 to 40 KB each. Process is the plain step and keeps
# the site's own node colours; the status roles are outcomes, coloured as the dataviz status
# palette and never alone (their label names the outcome).
ROLES = {
    "device": ("notch-rect", "Device"),
    "process": ("rect", "Process"),
    "model": ("fr-rect", "Model"),
    "data": ("cyl", "Data"),
    "output": ("lean-r", "Output"),
    # Outcomes name themselves in their label, so they have no legend word.
    "good": ("rounded", ""),
    "warning": ("rounded", ""),
    "critical": ("rounded", ""),
}
# The legend's small drawing of each shape, in a 24 x 16 box.
SWATCHES = {
    "notch-rect": "M7 2H22V14H2V7Z",
    "rect": "M2 2H22V14H2Z",
    "fr-rect": "M2 2H22V14H2ZM5 2V14M19 2V14",
    "cyl": "M2 4.5C2 1.5 22 1.5 22 4.5V11.5C22 14.5 2 14.5 2 11.5ZM2 4.5C2 7.5 22 7.5 22 4.5",
    "lean-r": "M6 2H22L18 14H2Z",
    "rounded": "M5 2H19A3 3 0 0 1 22 5V11A3 3 0 0 1 19 14H5A3 3 0 0 1 2 11V5A3 3 0 0 1 5 2Z",
}
# The pulse's time budget: every step together stays under WCAG 2.2.2's five seconds, and
# one step never drags past STEP_MAX.
MOTION_BUDGET = 4.5
STEP_MAX = 0.6
# A flowchart's header, read where Mermaid reads it: past any front matter, blank lines,
# %% comments and %%{ }%% directives. Its direction is optional (top to bottom when left out).
FRONT_MATTER = re.compile(r"\A[ \t]*---[ \t]*\n.*?\n[ \t]*---[ \t]*(?:\n|\Z)", re.S)
SKIP = re.compile(r"\s+|%%\{.*?\}%%|%%[^\n]*", re.S)
HEADER = re.compile(r"(?:flowchart|graph)(?:-elk)?(?:[ \t]+(LR|RL|TB|TD|BT|>|<|\^|v))?(?=[\s;]|\Z)")
# Each left-to-right direction and the one that runs down the page instead (Mermaid's
# arrow tokens: > left to right, < right to left, v top to bottom, ^ bottom to top).
TURN = {"LR": "TB", "RL": "BT", ">": "v", "<": "^"}
TRANSLATE = re.compile(r"\s*translate\(\s*([-\d.e]+)[\s,]+([-\d.e]+)\s*\)")
DIRECTION = re.compile(r"^([ \t]*direction[ \t]+)(LR|RL)\b", re.M)
MOTION = re.compile(r"^[ \t]*%%[ \t]*motion:[ \t]*(.*?)[ \t]*$", re.M)
# Flowchart link operators (with optional edge-id prefix and |label| suffix) for splitting
# ambiguous L_<from>_<to>_<n> edge ids. An o or x opens a link (o--o) only after a space,
# so `box-->b` keeps its x; an arrow head is tried before a bare run of dashes, so `--->`
# keeps its >; a label may sit flush against its dashes (`--text-->`).
ARROW_RE = re.compile(
    r"(?:[A-Za-z0-9_-]+@)?(?:<|(?<!\S)[ox])?"
    r"(?:"
    r"-+\.-+[>ox]?|"
    r"-\.[^\n]*?\.-+[>ox]?|"
    r"--(?![->ox])[^\n]*?-{2,}[->ox]?|"
    r"-{2,}[>ox]|-{3,}|"
    r"==(?![=>ox])[^\n]*?={2,}[=>ox]?|"
    r"={2,}[>ox]|={3,}|"
    r"~{3,}"
    r")"
    r"(?:[ \t]*\|[^|\n]*\|)?"
)
SVG_NS = "http://www.w3.org/2000/svg"
XHTML_NS = "http://www.w3.org/1999/xhtml"
WORD_TAGS = {f"{{{SVG_NS}}}text", f"{{{XHTML_NS}}}p"}
KINDS = {
    "flowchart": "Flowchart",
    "stateDiagram": "State diagram",
    "sequence": "Sequence diagram",
    "classDiagram": "Class diagram",
    "er": "Entity relationship diagram",
}

# select.select() raises on pipes on Windows, so read stdout via a daemon thread and queue there.
_USE_QUEUE = sys.platform == "win32"

_render_lock = threading.Lock()
_install_lock = threading.Lock()
_manifest_lock = threading.Lock()
_page_ids = threading.local()
_used_keys: set[str] = set()


class MermaidError(RuntimeError):
    """Mermaid could not draw a diagram: its source is wrong."""


class Unavailable(RuntimeError):
    """The renderer cannot run here: Node, npm or Chrome is missing or will not start."""


def _warn(message: str) -> None:
    print(f"WARNING -  mermaid_svg: {message}", file=sys.stderr, flush=True)


def _required() -> bool:
    return os.environ.get("MERMAID_SVG_REQUIRED", "") not in ("", "0", "false")


def _cache_dir() -> Path:
    return Path(os.environ.get("MERMAID_SVG_CACHE") or ".cache/mermaid-svg")


def _manifest_path() -> Path:
    cache = _cache_dir().resolve()
    return cache.parent / f"{cache.name}.used"


def _write_manifest() -> None:
    """Write the keys this build used, once, at exit.

    A manifest that could not be written in full is removed, so prune_cache.py skips the
    cache rather than pruning on a partial or older list.
    """
    manifest = _manifest_path()
    tmp = None
    try:
        manifest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=manifest.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.writelines(key + "\n" for key in sorted(_used_keys))
        os.replace(tmp, manifest)
    except OSError as exc:
        if tmp:
            Path(tmp).unlink(missing_ok=True)
        try:
            manifest.unlink(missing_ok=True)
        except OSError:
            pass
        _warn(f"could not write the cache manifest {manifest} ({exc}); the cache is not pruned")


def _record_used(key: str) -> None:
    with _manifest_lock:
        _used_keys.add(key)


def _key(source: str) -> str:
    digest = hashlib.sha256(_static_digest())
    digest.update(hashlib.sha256(source.encode()).digest())
    return digest.hexdigest()


def _static_digest() -> bytes:
    """What every drawing's key shares: the lockfile, styles, renderer, font and config.

    Hashed once per change of those files (path, size and mtime), not once per diagram.
    """
    stats = [(p, p.stat()) for p in (LOCK, STYLES, RENDERER)]
    files = tuple((str(p), st.st_size, st.st_mtime_ns) for p, st in stats)
    return _static_for(files, json.dumps(_font_css(site_font())), json.dumps(CONFIG))


@functools.lru_cache(maxsize=8)
def _static_for(files: tuple, font: str, config: str) -> bytes:
    digest = hashlib.sha256()
    for path, _, _ in files:
        digest.update(hashlib.sha256(Path(path).read_bytes()).digest())
    for part in (font, config):
        digest.update(hashlib.sha256(part.encode()).digest())
    return digest.digest()


def _chrome() -> str | None:
    """A Chrome or Chromium binary: $MERMAID_SVG_CHROME, the system one, or Playwright's."""
    explicit = os.environ.get("MERMAID_SVG_CHROME")
    if explicit:
        return explicit
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    mac = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if os.path.isfile(mac):
        return mac
    builds = sorted(
        [
            *glob.glob(str(Path.home() / ".cache/ms-playwright/chromium-*/chrome-linux*/chrome")),
            *glob.glob(
                str(
                    Path.home() / "Library/Caches/ms-playwright/chromium-*/chrome-mac*/"
                    "Chromium.app/Contents/MacOS/Chromium"
                )
            ),
        ],
        key=lambda p: int(re.sub(r"\D", "", p.split("chromium-")[1].split("/")[0]) or 0),
    )
    return builds[-1] if builds else None


def _lock_digest() -> str:
    return hashlib.sha256(LOCK.read_bytes()).hexdigest()


def _installed() -> bool:
    try:
        return INSTALLED.exists() and STAMP.read_text().strip() == _lock_digest()
    except OSError:
        return False


def _install() -> None:
    """npm ci the pinned Mermaid CLI beside this file, once per lockfile."""
    with _install_lock:
        if _installed():
            return
        npm = shutil.which("npm")
        if not npm:
            raise Unavailable("npm not found (Node.js 22.13 or later is needed)")
        env = {**os.environ, "PUPPETEER_SKIP_DOWNLOAD": "1"}
        result = subprocess.run(
            [npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund", "--loglevel=error"],
            cwd=HERE,
            env=env,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
        if result.returncode != 0 or not INSTALLED.exists():
            raise Unavailable(f"npm ci failed in {HERE}: {result.stderr.strip()[-400:]}")
        STAMP.write_text(_lock_digest() + "\n")


@functools.cache
def site_font() -> str | None:
    """The site's text font from zensical.toml, as Zensical resolves it; None for font = false."""
    try:
        theme = tomllib.loads(Path("zensical.toml").read_text(encoding="utf-8"))["project"]
        theme = theme.get("theme", {})
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        theme = {}
    font = theme.get("font", {})
    if font is False:
        return None
    default = "Inter" if theme.get("variant", "modern") == "modern" else "Roboto"
    return (font.get("text") if isinstance(font, dict) else None) or default


def _font_css(font: str | None) -> list[str]:
    """Stylesheets that give the render page the font the site paints labels in.

    The web font comes from the same Google Fonts URL Zensical links, and the
    --md-mermaid-font-family variable mermaid.css uses gets Zensical's stack.
    """
    stack = (f'"{font}",' if font else "") + SYSTEM_FONTS
    sheets = [] if not font else [GOOGLE_FONTS.format(family=urllib.parse.quote_plus(font))]
    rule = f":root{{--md-mermaid-font-family:{stack}}}"
    return [*sheets, "data:text/css," + urllib.parse.quote(rule)]


def _start_reader(stdout: IO[str]) -> tuple[queue.Queue[str], threading.Thread]:
    """Read lines from a child stdout pipe into a queue, ending with an empty string on EOF."""
    lines: queue.Queue[str] = queue.Queue()

    def pump() -> None:
        try:
            while line := stdout.readline():
                lines.put(line)
        except (OSError, ValueError):
            pass
        finally:
            lines.put("")

    thread = threading.Thread(target=pump, daemon=True)
    thread.start()
    return lines, thread


class _Renderer:
    """One Node process, and so one Chrome, that draws every diagram of the build."""

    def __init__(self) -> None:
        self.proc: subprocess.Popen[str] | None = None
        self.log = None
        self.tmp: tempfile.TemporaryDirectory[str] | None = None
        self._lines: queue.Queue[str] | None = None
        self._reader: threading.Thread | None = None

    def _start(self) -> None:
        node = shutil.which("node")
        if not node:
            raise Unavailable("node not found (Node.js 22.13 or later is needed)")
        chrome = _chrome()
        if not chrome:
            raise Unavailable("no Chrome or Chromium found (set MERMAID_SVG_CHROME)")
        _install()
        self.tmp = tempfile.TemporaryDirectory(prefix="mermaid-svg-")
        init = Path(self.tmp.name) / "init.json"
        config = {**CONFIG, "themeCSS": STYLES.read_text(encoding="utf-8")}
        fonts = _font_css(site_font())
        init.write_text(json.dumps({"chrome": chrome, "mermaidConfig": config, "fontCss": fonts}))
        self.log = open(Path(self.tmp.name) / "node.log", "w+", encoding="utf-8")
        self.proc = subprocess.Popen(
            [node, str(RENDERER), str(init)],
            cwd=HERE,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.log,
            text=True,
            encoding="utf-8",
        )
        if _USE_QUEUE:
            assert self.proc.stdout
            self._lines, self._reader = _start_reader(self.proc.stdout)
        hello = self._read()
        if not hello.get("ready"):
            self.close()
            raise Unavailable(hello.get("error") or "the renderer did not start")

    def _read_line(self) -> str:
        assert self.proc and self.proc.stdout
        if self._lines is not None:
            try:
                return self._lines.get(timeout=RENDER_TIMEOUT)
            except queue.Empty:
                return ""
        ready, _, _ = select.select([self.proc.stdout], [], [], RENDER_TIMEOUT)
        return self.proc.stdout.readline() if ready else ""

    def _read(self) -> dict:
        line = self._read_line()
        if not line:
            tail = self._log_tail()
            self.close()
            raise Unavailable(f"the renderer stopped or timed out{': ' + tail if tail else ''}")
        try:
            reply = json.loads(line)
        except json.JSONDecodeError as exc:
            tail = self._log_tail()
            self.close()
            preview = line.strip()[:120]
            raise Unavailable(
                f"the renderer sent non-JSON output ({preview!r}): {exc}"
                f"{': ' + tail if tail else ''}"
            ) from exc
        if not isinstance(reply, dict):
            tail = self._log_tail()
            self.close()
            raise Unavailable(
                f"the renderer sent a {type(reply).__name__}, expected a JSON object"
                f"{': ' + tail if tail else ''}"
            )
        return reply

    def _log_tail(self) -> str:
        if not self.log:
            return ""
        self.log.flush()
        self.log.seek(0)
        return "; ".join(self.log.read().strip().splitlines()[-4:])

    def draw(self, source: str, svg_id: str) -> str:
        if self.proc is None or self.proc.poll() is not None:
            self._start()
        assert self.proc and self.proc.stdin
        self.proc.stdin.write(json.dumps({"source": source, "svgId": svg_id}) + "\n")
        self.proc.stdin.flush()
        reply = self._read()
        if "svg" in reply:
            return reply["svg"]
        if reply.get("kind") == "unavailable":
            self.close()  # the next diagram starts a fresh renderer and Chrome
            raise Unavailable(reply["error"])
        raise MermaidError(reply.get("error") or "Mermaid returned nothing")

    def close(self) -> None:
        if self.proc and self.proc.poll() is None:
            if self.proc.stdin:
                self.proc.stdin.close()
            try:
                self.proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                # SIGTERM lets puppeteer close its Chrome; SIGKILL would orphan it.
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    try:
                        self.proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
        reading = False
        if self._reader is not None:
            self._reader.join(timeout=1)
            # A reader still blocked in readline() holds the stream's lock, and closing the
            # stream would wait on it; leave that pipe to the daemon thread.
            reading = self._reader.is_alive()
            self._reader = None
        self._lines = None
        if self.proc:
            for stream in (self.proc.stdin, None if reading else self.proc.stdout):
                if stream:
                    try:
                        stream.close()
                    except OSError:
                        pass
        self.proc = None
        if self.log:
            self.log.close()
            self.log = None
        if self.tmp:
            self.tmp.cleanup()
            self.tmp = None


def _finish() -> None:
    _renderer.close()
    with _manifest_lock:
        _write_manifest()


_renderer = _Renderer()
atexit.register(_finish)


def _draw(source: str, svg_id: str) -> str:
    return _renderer.draw(source, svg_id)


# When and why the renderer last failed. For a minute after, a diagram falls back at once
# rather than paying another start-up and timeout; then drawing is tried again, so a
# long-running `zensical serve` recovers once the cause is fixed.
RETRY_AFTER = 60
_broken: tuple[float, str] | None = None
# The errors fence() turns into the browser fallback; each one also trips the breaker.
FALLBACK_ERRORS = (Unavailable, OSError, subprocess.TimeoutExpired)


def render(source: str) -> str:
    """The SVG for one diagram, from the cache or freshly drawn.

    Raises MermaidError for a diagram Mermaid rejects, Unavailable when it cannot run.
    """
    key = _key(source)
    cache = _cache_dir()
    hit = cache / f"{key}.svg"
    if hit.is_file():
        svg = hit.read_text(encoding="utf-8")
        _record_used(key)
        return svg
    with _render_lock:
        if hit.is_file():
            svg = hit.read_text(encoding="utf-8")
            _record_used(key)
            return svg
        global _broken
        if _broken and time.monotonic() - _broken[0] < RETRY_AFTER:
            raise Unavailable(f"skipped, the renderer failed under a minute ago ({_broken[1]})")
        try:
            svg = _draw(source, f"mermaid-{key[:12]}")
        except FALLBACK_ERRORS as exc:
            _broken = (time.monotonic(), f"{exc.__class__.__name__}: {exc}")
            raise
        _broken = None
        cache.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=cache, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(svg)
        os.replace(tmp, hit)
        _record_used(key)
        return svg


def _text(el: ET.Element) -> str:
    """The words in an element; a line break (<br>) counts as a space."""
    return " ".join(" ".join(el.itertext()).split())


def _node_id(gid: str, svg_id: str, flowchart: bool = True) -> str | None:
    """A node group's source id from its element id (`<svg>-flowchart-<id>-<n>`; a state
    diagram's `<svg>-state-<id>-<n>` too when flowchart is False)."""
    kinds = "flowchart-" if flowchart else "(?:flowchart-|state-)?"
    m = re.match(rf"^{re.escape(svg_id)}-{kinds}(.+)-\d+$", gid)
    return m.group(1) if m else None


def _node_groups(root: ET.Element, svg_id: str, flowchart: bool = True):
    """Each node group of the drawing: (source id, group, classes)."""
    for g in root.iter(f"{{{SVG_NS}}}g"):
        classes = set((g.get("class") or "").split())
        if "node" in classes and (nid := _node_id(g.get("id") or "", svg_id, flowchart)):
            yield nid, g, classes


def _nodes(root: ET.Element, svg_id: str) -> dict[str, tuple[str, set[str]]]:
    """Each node of a flowchart or state diagram, by its source id: its words and classes."""
    return {nid: (_text(g), c) for nid, g, c in _node_groups(root, svg_id, flowchart=False)}


def _clusters(root: ET.Element, svg_id: str) -> dict[str, str]:
    """Each subgraph of a flowchart, by its source id: its title."""
    found = {}
    prefix = f"{svg_id}-"
    for g in root.iter(f"{{{SVG_NS}}}g"):
        gid = g.get("id") or ""
        if "cluster" in (g.get("class") or "").split() and gid.startswith(prefix):
            found[gid[len(prefix) :]] = _text(g)
    return found


def _source_edges(source: str) -> set[tuple[str, str]]:
    """Node pairs connected by a link in Mermaid flowchart source."""
    front = FRONT_MATTER.match(source)
    text = source[front.end() :] if front else source
    text = re.sub(r'%%\{.*?\}%%|%%[^\n]*|"[^"]*"', "", text, flags=re.S)
    text = re.sub(r"@\{[^{}]*\}", "", text)
    while True:
        nxt = re.sub(r"\[[^\[\]\n]*\]|\([^()\n]*\)|\{[^{}\n]*\}", "", text)
        if nxt == text:
            break
        text = nxt
    text = re.sub(r"(?<=[A-Za-z0-9_])>[^\[\]\n]*\]", "", text)  # the asymmetric shape A>text]
    text = re.sub(r":::[A-Za-z0-9_-]+", "", text)
    edges: set[tuple[str, str]] = set()
    for stmt in re.split(r"[;\n]+", text):
        parts = ARROW_RE.split(stmt)
        if len(parts) < 2:
            continue
        groups = [[tok.strip() for tok in p.split("&") if tok.strip()] for p in parts]
        for left, right in zip(groups, groups[1:]):
            for u in left:
                for v in right:
                    edges.add((u, v))
    return edges


def _edges(root: ET.Element, nodes: dict, source: str = "") -> list[tuple[str, str, str, str]]:
    """Each link as (its data-id, from, to, its label), in drawing order."""
    labels = {
        g.get("data-id"): _text(g)
        for g in root.iter(f"{{{SVG_NS}}}g")
        if "label" in (g.get("class") or "").split() and g.get("data-id")
    }
    in_source = _source_edges(source) if source else set()
    edges = []
    for path in root.iter(f"{{{SVG_NS}}}path"):
        edge = path.get("data-id") or ""
        body = re.sub(r"_\d+$", "", edge[2:]) if edge.startswith("L_") else ""
        splits = [
            (body[:i], body[i + 1 :])
            for i, ch in enumerate(body)
            if ch == "_" and body[:i] in nodes and body[i + 1 :] in nodes
        ]
        if not splits:
            continue
        pair = next((p for p in splits if p in in_source), splits[0])
        edges.append((edge, *pair, labels.get(edge, "")))
    return edges


def _is_flowchart(root: ET.Element) -> bool:
    return (root.get("aria-roledescription") or "").startswith("flowchart")


def roles_of(nodes: dict[str, tuple[str, set[str]]], source: str) -> dict[str, str]:
    """Each flowchart node's role, by node id. A class the source styles with its own
    classDef belongs to the author, so it is never read as a role."""
    own = {
        name
        for names in re.findall(r"(?:^|;)[ \t]*classDef[ \t]+([\w,-]+)", source, re.M)
        for name in names.split(",")
    }
    found = {}
    for nid, (_, classes) in nodes.items():
        role = next((r for r in ROLES if r in classes and r not in own), None)
        if role:
            found[nid] = role
    return found


def tag_roles(svg: str, svg_id: str, roles: dict[str, str]) -> str:
    """Mark each role node's group with fig-<role>, the class mermaid.css colours by, so
    the figure styles touch only nodes this build read as roles."""

    def mark(m: re.Match[str]) -> str:
        tag = m.group(0)
        gid = re.search(r'\sid="([^"]+)"', tag)
        nid = _node_id(gid.group(1), svg_id) if gid else None
        role = roles.get(nid) if nid else None
        if not role:
            return tag
        return re.sub(r'\sclass="([^"]*)"', rf' class="\1 fig-{role}"', tag, count=1)

    return re.sub(r'<g\b[^>]*\bclass="[^"]*\bnode\b[^"]*"[^>]*>', mark, svg)


def _summary(
    root: ET.Element, svg_id: str, roles: dict[str, str] | None = None, source: str = ""
) -> tuple[str, str]:
    """A title and a text description of the drawing, for readers who cannot see it.

    A flowchart or state diagram is described link by link ("A to B (label)"), a node with
    a role naming it ("BioRadio (device)"); any other kind lists the words drawn in it.
    """
    role = (root.get("aria-roledescription") or "diagram").replace("-v2", "")
    kind = KINDS.get(role, role[:1].upper() + role[1:])
    nodes = _nodes(root, svg_id)
    names = {cid: words for cid, words in _clusters(root, svg_id).items() if words}
    for nid, (words, _) in nodes.items():
        if words:
            tag = (roles or {}).get(nid)
            if tag in ("device", "model", "data", "output"):
                words = f"{words} ({ROLES[tag][1].lower()})"
            names[nid] = words
    links = []
    for _, a, b, label in _edges(root, names, source):
        link = f"{names[a]} to {names[b]}"
        links.append(f"{link} ({label})" if label else link)
    if links:
        return kind, "; ".join(links) + "."
    words = [_text(e) for e in root.iter() if e.tag in WORD_TAGS]
    seen = list(dict.fromkeys(w for w in words if w))
    return kind, ", ".join(seen) + "." if seen else kind


def accessible(svg: str, svg_id: str, roles: dict[str, str] | None = None, source: str = "") -> str:
    """Name the drawing as one image: role img, with a title and a description.

    A title or description the author gave (accTitle, accDescr) is kept; otherwise one
    is made from the drawing. Mermaid's aria-roledescription goes, since it names a
    document role the image no longer has. The SVG is edited as text, never
    re-serialised, so the HTML inside its labels keeps its plain tag names.
    """
    root = ET.fromstring(svg)
    kind, made = _summary(root, svg_id, roles, source)
    start = re.match(r"\s*(<svg\b[^>]*>)", svg)
    if not start:
        raise MermaidError("Mermaid returned no <svg> element")
    tag = re.sub(
        r'\s(?:role|aria-roledescription|aria-labelledby|aria-describedby)="[^"]*"',
        "",
        start.group(1),
    )
    tag = tag[:-1].rstrip() + (
        f' role="img" aria-labelledby="{svg_id}-title" aria-describedby="{svg_id}-desc">'
    )
    rest = svg[start.end() :]
    extra = ""
    if root.find(f"{{{SVG_NS}}}title") is None:
        extra += f'<title id="{svg_id}-title">{html.escape(kind)}</title>'
    else:
        rest = re.sub(r"<title\b[^>]*>", f'<title id="{svg_id}-title">', rest, count=1)
    if root.find(f"{{{SVG_NS}}}desc") is None:
        extra += f'<desc id="{svg_id}-desc">{html.escape(made)}</desc>'
    else:
        rest = re.sub(r"<desc\b[^>]*>", f'<desc id="{svg_id}-desc">', rest, count=1)
    if "</style>" in rest:
        rest = rest.replace("</style>", FIGURE_CSS + "</style>", 1)
    else:
        extra += f"<style>{FIGURE_CSS}</style>"
    return tag + extra + rest


def plain_nodes(root: ET.Element, svg_id: str) -> set[str]:
    """The nodes Mermaid drew as its plain rectangle, the [label] default: any other drawing
    is a shape the author chose."""
    plain = set()
    for nid, g, _ in _node_groups(root, svg_id):
        shape = next((c for c in g if c.tag != f"{{{SVG_NS}}}g"), None)
        if (
            shape is not None
            and shape.tag == f"{{{SVG_NS}}}rect"
            and "label-container" in (shape.get("class") or "")
            and float(shape.get("rx") or 0) == 0
        ):
            plain.add(nid)
    return plain


def with_shapes(source: str, roles: dict[str, str], plain: set[str] | None = None) -> str:
    """The flowchart source with each role node given its role's shape, unless the author
    chose one: an `A@{ ... }` line, or a drawing other than the plain rectangle (`plain`,
    when known, lists the nodes drawn plain)."""
    unquoted = re.sub(r'"[^"]*"', '""', source)
    lines = []
    for nid, role in roles.items():
        shape = ROLES[role][0]
        if plain is not None and (nid not in plain or shape == "rect"):
            continue  # the author's own shape, or already the rectangle the role draws
        if re.search(rf"(?<![\w-]){re.escape(nid)}[ \t]*@\{{", unquoted):
            continue
        lines.append(f"  {nid}@{{ shape: {shape} }}")
    return source.rstrip("\n") + "\n" + "\n".join(lines) + "\n" if lines else source


def header(source: str) -> re.Match[str] | None:
    """The flowchart header (group 1 its direction, if any), or None for another diagram."""
    front = FRONT_MATTER.match(source)
    pos = front.end() if front else 0
    while (skip := SKIP.match(source, pos)) and skip.end() > pos:
        pos = skip.end()
    return HEADER.match(source, pos)


def flipped(source: str) -> str | None:
    """A flowchart with any left-to-right part turned to run down the page, else None.

    The header's direction and each subgraph's `direction` line turn: LR to TB, RL to BT.
    """
    head = header(source)
    if not head:
        return None
    out = source
    if head.group(1) in TURN:
        out = source[: head.start(1)] + TURN[head.group(1)] + source[head.end(1) :]
    out = DIRECTION.sub(lambda m: m.group(1) + TURN[m.group(2)], out)
    return out if out != source else None


def steps(
    source: str,
    edges: list[tuple[str, str, str, str]],
    inside: dict[str, set[str]] | None = None,
) -> dict[str, int]:
    """When the pulse runs along each link: link data-id to its step, counted from 0.

    By default every link runs at the depth of the node it leaves (the longest path from a
    start node), so a branch's links run together; a link into a subgraph runs before the
    links inside it, and a link out of one after them. `%% motion: A B C` runs only the
    links A to B and B to C, one after another; a subgraph id there stands for the subgraph
    as one end of a subgraph-to-subgraph link, and a pair with no link between them is
    passed over. `%% motion: none` runs none. `inside` is each subgraph's members, read from
    the drawing (members()).
    """
    if not header(source) or not edges:
        return {}
    m = MOTION.search(source)
    if m and m.group(1).lower() == "none":
        return {}
    if m and m.group(1):
        route = m.group(1).split()
        order: dict[tuple[str, str], int] = {}
        for i, pair in enumerate(itertools.pairwise(route)):
            order.setdefault(pair, i)
        found = {e: order[(a, b)] for e, a, b, _ in edges if (a, b) in order}
        if not found:
            _warn(f"motion route {' '.join(route)} follows no link; that figure has no pulse")
        return _consecutive(found)
    inside = inside or {}
    # A subgraph that is a link's end splits in two: its way in comes before its members,
    # its way out after them.
    entered = {b for _, _, b, _ in edges if b in inside}
    left = {a for _, a, _, _ in edges if a in inside}

    def way_in(n: str) -> str:
        return f"{n}\0in" if n in inside else n

    def way_out(n: str) -> str:
        return f"{n}\0out" if n in inside else n

    links = [(e, way_out(a), way_in(b)) for e, a, b, _ in edges]
    implied = []
    for sub, members in inside.items():
        for member in members:
            if sub in entered:
                implied.append((f"{sub}\0in", way_in(member)))
            if sub in left:
                implied.append((way_out(member), f"{sub}\0out"))
    succ: dict[str, list[str]] = {}
    indeg: dict[str, int] = {}
    for a, b in [(a, b) for _, a, b in links] + implied:
        indeg.setdefault(a, 0)
        indeg.setdefault(b, 0)
        if a != b:
            succ.setdefault(a, []).append(b)
            indeg[b] += 1
    depth = dict.fromkeys(indeg, 0)
    queue = [n for n, d in indeg.items() if d == 0]
    done: set[str] = set()
    while queue or len(done) < len(indeg):
        if not queue:  # a cycle: enter where the flow already reaches, else at the start
            pending = [n for n in indeg if n not in done]
            reached = [n for n in pending if any(n in succ.get(d, []) for d in done)]
            queue = [min(reached or pending, key=lambda n: indeg[n])]
        node = queue.pop(0)
        if node in done:
            continue
        done.add(node)
        for nxt in succ.get(node, []):
            if nxt in done:
                continue
            depth[nxt] = max(depth[nxt], depth[node] + 1)
            indeg[nxt] -= 1
            if indeg[nxt] <= 0:
                queue.append(nxt)
    return _consecutive({e: depth[a] for e, a, _ in links})


def _offset(element: ET.Element, parent: dict[ET.Element, ET.Element]) -> tuple[float, float]:
    """Where an element's own origin sits in the drawing: its and its ancestors' translates."""
    x = y = 0.0
    node: ET.Element | None = element
    while node is not None:
        m = TRANSLATE.match(node.get("transform") or "")
        if m:
            x, y = x + float(m.group(1)), y + float(m.group(2))
        node = parent.get(node)
    return x, y


def members(root: ET.Element, svg_id: str) -> dict[str, set[str]]:
    """Each subgraph's members, read from the drawing: the nodes whose centre lies inside its
    box, and the subgraphs whose whole box does. Mermaid placed them; no reading of its
    grammar is needed."""
    parent = {child: el for el in root.iter() for child in el}
    prefix = f"{svg_id}-"
    boxes: dict[str, tuple[float, float, float, float]] = {}
    centres: dict[str, tuple[float, float]] = {}
    for g in root.iter(f"{{{SVG_NS}}}g"):
        classes = (g.get("class") or "").split()
        gid = g.get("id") or ""
        if "cluster" in classes and gid.startswith(prefix):
            rect = g.find(f"{{{SVG_NS}}}rect")
            if rect is None:
                continue
            ox, oy = _offset(g, parent)
            x, y = ox + float(rect.get("x") or 0), oy + float(rect.get("y") or 0)
            w, h = float(rect.get("width") or 0), float(rect.get("height") or 0)
            boxes[gid[len(prefix) :]] = (x, y, x + w, y + h)
    for nid, g, _ in _node_groups(root, svg_id):
        centres[nid] = _offset(g, parent)
    found = {}
    for cid, (x0, y0, x1, y1) in boxes.items():
        nodes_in = {n for n, (cx, cy) in centres.items() if x0 < cx < x1 and y0 < cy < y1}
        # A subgraph holds another only when the other's whole box lies inside its own.
        subs_in = {
            other
            for other, (a0, b0, a1, b1) in boxes.items()
            if other != cid
            and x0 <= a0
            and y0 <= b0
            and a1 <= x1
            and b1 <= y1
            and (a1 - a0) * (b1 - b0) < (x1 - x0) * (y1 - y0)
        }
        found[cid] = nodes_in | subs_in
    return found


def _consecutive(found: dict[str, int]) -> dict[str, int]:
    """Steps renumbered 0, 1, 2 ... so the pulse never waits through an empty step."""
    rank = {s: i for i, s in enumerate(sorted(set(found.values())))}
    return {e: rank[s] for e, s in found.items()}


def step_seconds(count: int) -> float:
    """How long one step of the pulse takes, so all of them fit the time budget."""
    return round(min(STEP_MAX, MOTION_BUDGET / max(count, 1)), 3)


def with_pulse(svg: str, at: dict[str, int]) -> str:
    """Lay a pulse path over each link that moves, right after the link it follows."""

    def add(m: re.Match[str]) -> str:
        tag = m.group(0)
        edge = re.search(r'\bdata-id="([^"]+)"', tag)
        d = re.search(r'\sd="([^"]+)"', tag)
        if not edge or not d or edge.group(1) not in at:
            return tag
        return (
            f'{tag}<path class="fig-pulse" d="{d.group(1)}" pathLength="1" '
            f'style="--fig-i:{at[edge.group(1)]}"/>'
        )

    return re.sub(r'<path\b[^>]*\bdata-id="L_[^"]*"[^>]*?(?:/>|>\s*</path>)', add, svg)


def _split_rules(css: str) -> list[str]:
    """Top-level CSS rules, each at-rule block kept whole."""
    rules, depth, start = [], 0, 0
    for i, ch in enumerate(css):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                rules.append(css[start : i + 1])
                start = i + 1
    return rules


def _needs(selector: str) -> set[str]:
    """The classes an element must have for this selector to match it. Attribute values and
    pseudo-class arguments (:not(), :is()) demand nothing for sure, so they are left out."""
    bare = re.sub(r"\[[^\]]*\]|\([^()]*\)", "", selector)
    return set(re.findall(r"\.(-?[A-Za-z_][\w-]*)", bare))


def _selectors(group: str) -> list[str]:
    """A selector list split at its top-level commas, never inside (...) or [...]."""
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(group):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(group[start:i])
            start = i + 1
    return [*parts, group[start:]]


def slim(svg: str) -> str:
    """Drop what the drawing never uses: style rules for classes it lacks, markers nothing
    points at, and Mermaid's data-points (its own layout record, read by no browser).

    Mermaid's style carries every diagram type's rules; a selector that needs a class no
    element has cannot match, as no script adds classes inside a figure.
    """
    svg = re.sub(r'\sdata-points="[^"]*"', "", svg)
    used = set(re.findall(r"url\(#([^)]+)\)", svg))
    svg = re.sub(
        r'<marker\b[^>]*\bid="([^"]+)"[^>]*>.*?</marker>',
        lambda m: m.group(0) if m.group(1) in used else "",
        svg,
        flags=re.S,
    )
    classes = {c for v in re.findall(r'\bclass="([^"]*)"', svg) for c in v.split()}
    style = re.search(r"<style>(.*?)</style>", svg, re.S)
    if not style:
        return svg
    kept = []
    for rule in _split_rules(style.group(1)):
        if rule.lstrip().startswith("@"):
            kept.append(rule)
            continue
        selectors, body = rule.split("{", 1)
        live = [one for one in _selectors(selectors) if _needs(one) <= classes]
        if live:
            kept.append(",".join(live) + "{" + body)
    return svg[: style.start(1)] + "".join(kept) + svg[style.end(1) :]


def _width(svg: str) -> float | None:
    m = re.search(r"max-width:\s*([\d.]+)px", svg)
    return float(m.group(1)) if m else None


def _sized(svg: str, width: float | None, name: str) -> str:
    """The root tag carries its drawn width (FIGURE_CSS's shrink floor) and its class."""
    start = re.match(r"\s*<svg\b[^>]*>", svg)
    assert start
    tag = start.group(0)
    if width:
        tag = re.sub(r'\sstyle="', f' style="--mermaid-width: {width:.0f}; ', tag, count=1)
    tag = re.sub(r'\sclass="', f' class="{name} ', tag, count=1)
    return tag + svg[start.end() :]


Drawing = tuple[str, str, float | None, dict[str, str], dict[str, int], str]


def _drawing(
    source: str,
    known: dict[str, str] | None = None,
    seen: dict[str, int] | None = None,
) -> Drawing:
    """One drawing: role shapes, ids of its own, a name, and its pulse.

    `known` is a flowchart's roles already read, with their shapes already in `source` (the
    turned twin of a drawing), which saves the draw that reads them. Returns the SVG, its
    id, its drawn width, the roles drawn, each link's step and the source drawn.
    """
    svg = render(source)
    svg_id = f"mermaid-{_key(source)[:12]}"
    first = ET.fromstring(svg)
    rough = 'class="rough-node' in svg
    if rough and known is None and _is_flowchart(first):
        _warn(
            "a flowchart drawn with look: handDrawn keeps its own drawing; role shapes, "
            "colours, the legend and the pulse need the classic or neo look"
        )
    if rough or not _is_flowchart(first):
        svg, svg_id = _unique(slim(svg), svg_id, seen)
        return accessible(svg, svg_id, source=source), svg_id, _width(svg), {}, {}, source
    roles = known
    if roles is None:
        roles = roles_of(_nodes(first, svg_id), source)
        shaped = with_shapes(source, roles, plain_nodes(first, svg_id))
        if shaped != source:
            source, svg = shaped, render(shaped)
            svg_id = f"mermaid-{_key(source)[:12]}"
    # Tagged before slim(), which keeps only the style rules whose classes appear.
    svg, svg_id = _unique(slim(tag_roles(svg, svg_id, roles)), svg_id, seen)
    root = ET.fromstring(svg)
    at = steps(
        source,
        _edges(root, {**_clusters(root, svg_id), **_nodes(root, svg_id)}, source),
        members(root, svg_id),
    )
    svg = accessible(svg, svg_id, roles, source)
    if at:
        svg = with_pulse(svg, at)
    return svg, svg_id, _width(svg), roles, at, source


def _legend(roles: set[str]) -> str:
    """A key to the roles drawn, when there are two or more; status nodes name themselves."""
    shown = [r for r in ("device", "process", "model", "data", "output") if r in roles]
    if len(shown) < 2:
        return ""
    keys = "".join(
        f'<li class="fig-key fig-key--{r}"><svg viewBox="0 0 24 16" aria-hidden="true" '
        f'focusable="false"><path d="{SWATCHES[ROLES[r][0]]}"/></svg>{ROLES[r][1]}</li>'
        for r in shown
    )
    return f'<figcaption class="fig-legend"><ul>{keys}</ul></figcaption>'


def _page_seen(md: Any) -> dict[str, int] | None:
    """The per-page id table for Markdown `md`, resetting across pages and rebuilds."""
    if md is None:
        return None
    for prep in getattr(md, "preprocessors", ()):
        if getattr(prep, "name", None) == "rendering_context" and hasattr(prep, "page"):
            page = prep.page
            seen: dict[str, int] | None = getattr(page, "_mermaid_svg_seen", None)
            if seen is None:
                seen = {}
                setattr(page, "_mermaid_svg_seen", seen)
            return seen
    lines = getattr(md, "lines", None)
    if lines is not None:
        if getattr(md, "_mermaid_svg_lines", None) is not lines:
            setattr(md, "_mermaid_svg_lines", lines)
            setattr(md, "_mermaid_svg_seen", {})
        return getattr(md, "_mermaid_svg_seen")
    seen = getattr(md, "_mermaid_svg_seen", None)
    if seen is None:
        seen = {}
        setattr(md, "_mermaid_svg_seen", seen)
    return seen


def _unique(svg: str, svg_id: str, seen: dict[str, int] | None = None) -> tuple[str, str]:
    """Give a repeat of the same diagram on one page its own ids."""
    if seen is None:
        seen = getattr(_page_ids, "seen", None)
        if seen is None:
            seen = _page_ids.seen = {}
    n = seen.get(svg_id, 0)
    seen[svg_id] = n + 1
    if not n:
        return svg, svg_id
    new = f"{svg_id}-{n}"
    return re.sub(rf"\b{re.escape(svg_id)}\b", new, svg), new


def figure(source: str, seen: dict[str, int] | None = None) -> str:
    """The HTML for one diagram: a figure holding the inline SVG, and its legend.

    A flowchart with a left-to-right part too wide for a phone is drawn twice; the figure
    shows the drawing turned down the page whenever its width would shrink the wide one's
    labels below 12 px (a container query, so it holds before any script runs and moves
    nothing).
    """
    svg, svg_id, width, roles, at, drawn = _drawing(source, seen=seen)
    narrow = None
    turned = flipped(drawn)
    if turned and width and width * MIN_SCALE > PHONE_COLUMN:
        narrow = _drawing(turned, roles, seen=seen)
        # A fan-out turned top to bottom can come out wider; then the original serves all.
        if not narrow[2] or narrow[2] >= width:
            narrow = None
    smallest = narrow[2] if narrow else width
    if smallest and smallest * MIN_SCALE > PHONE_COLUMN:
        _warn(
            f"a diagram {smallest:.0f} px wide scrolls sideways on a 390 px phone, or its "
            f"labels shrink below 12 px; draw it top to bottom or shorten its labels"
        )
    body = _sized(svg, width, "fig-wide" if narrow else "fig-only")
    count = len(set(at.values()))
    if narrow and width:
        n_svg, n_id, n_width, _, n_at, _ = narrow
        threshold = int(width * MIN_SCALE + 0.999)
        swap = (
            f"#{n_id}{{display:none}}"
            f"@container (width < {threshold}px){{#{svg_id}{{display:none}}"
            f"#{n_id}{{display:block}}}}"
        )
        # Its own <style> right after the wide drawing's opening tag: placed, not patched in.
        start = re.match(r"\s*<svg\b[^>]*>", body)
        assert start, "a drawing always opens with <svg>"
        body = body[: start.end()] + f"<style>{swap}</style>" + body[start.end() :]
        # The wide drawing's style already carries FIGURE_CSS for the whole page.
        body += _sized(n_svg.replace(FIGURE_CSS, "", 1), n_width, "fig-narrow")
        count = max(count, len(set(n_at.values())))
    motion = f' data-motion="pulse" style="--fig-step: {step_seconds(count)}s"' if count else ""
    kind = "mermaid-svg fig-twin" if narrow else "mermaid-svg"
    return f'<figure class="{kind}"{motion}>{body}{_legend(set(roles.values()))}</figure>'


def fence(source, language, class_name, options, md, **kwargs):
    """pymdownx.superfences format function for ```mermaid."""
    try:
        return figure(source, seen=_page_seen(md))
    except FALLBACK_ERRORS as exc:
        if _required():
            raise
        _warn(f"{exc.__class__.__name__}: {exc}; this diagram is drawn in the browser instead")
    return f'<pre class="mermaid mermaid-pending"><code>{html.escape(source)}</code></pre>'
