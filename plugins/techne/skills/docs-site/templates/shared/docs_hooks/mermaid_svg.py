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
renderer, the font and the lockfile, so an unchanged diagram never starts a browser.

When Node or Chrome is missing the fence falls back to Zensical's browser rendering, with a
warning; MERMAID_SVG_REQUIRED=1 (set in CI) turns that into a build error. A diagram
Mermaid cannot parse is always a build error.
"""

from __future__ import annotations

import atexit
import functools
import glob
import hashlib
import html
import json
import os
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
# loads. A wide diagram shrinks to fit only down to 70% of its drawn size (16px labels
# stay about 11px); past that its figure scrolls sideways. Zensical's figure rule (centred,
# fit-content) would collapse a 100%-wide SVG.
FIGURE_CSS = (
    ".md-typeset figure.mermaid-svg{display:block;width:auto;max-width:none;margin:1em 0;"
    "overflow-x:auto;line-height:normal}"
    ".md-typeset figure.mermaid-svg>svg{display:block;height:auto;margin-inline:auto;"
    "min-width:calc(var(--mermaid-width,0)*.7px)}"
    ".md-typeset figure.mermaid-svg:focus-visible{outline:.1rem solid var(--md-accent-fg-color);"
    "outline-offset:.1rem}"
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

_render_lock = threading.Lock()
_install_lock = threading.Lock()
_page_ids = threading.local()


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


def _key(source: str) -> str:
    digest = hashlib.sha256()
    for part in (
        LOCK.read_bytes(),
        STYLES.read_bytes(),
        RENDERER.read_bytes(),
        json.dumps(_font_css(site_font())).encode(),
        json.dumps(CONFIG).encode(),
        source.encode(),
    ):
        digest.update(hashlib.sha256(part).digest())
    return digest.hexdigest()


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


class _Renderer:
    """One Node process, and so one Chrome, that draws every diagram of the build."""

    def __init__(self) -> None:
        self.proc: subprocess.Popen[str] | None = None
        self.log = None
        self.tmp: tempfile.TemporaryDirectory[str] | None = None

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
        hello = self._read()
        if not hello.get("ready"):
            self.close()
            raise Unavailable(hello.get("error") or "the renderer did not start")

    def _read(self) -> dict:
        assert self.proc and self.proc.stdout
        ready, _, _ = select.select([self.proc.stdout], [], [], RENDER_TIMEOUT)
        line = self.proc.stdout.readline() if ready else ""
        if not line:
            tail = self._log_tail()
            self.close()
            raise Unavailable(f"the renderer stopped or timed out{': ' + tail if tail else ''}")
        return json.loads(line)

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
        self.proc = None
        if self.log:
            self.log.close()
            self.log = None
        if self.tmp:
            self.tmp.cleanup()
            self.tmp = None


_renderer = _Renderer()
atexit.register(_renderer.close)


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
        return hit.read_text(encoding="utf-8")
    with _render_lock:
        if hit.is_file():
            return hit.read_text(encoding="utf-8")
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
        return svg


def _text(el: ET.Element) -> str:
    """The words in an element; a line break (<br>) counts as a space."""
    return " ".join(" ".join(el.itertext()).split())


def _summary(root: ET.Element, svg_id: str) -> tuple[str, str]:
    """A title and a text description of the drawing, for readers who cannot see it.

    A flowchart or state diagram is described link by link ("A to B (label)"); any other
    kind lists the words drawn in it.
    """
    role = (root.get("aria-roledescription") or "diagram").replace("-v2", "")
    kind = KINDS.get(role, role[:1].upper() + role[1:])
    nodes: dict[str, str] = {}
    pattern = re.compile(rf"^{re.escape(svg_id)}-(?:flowchart-|state-)?(.+)-\d+$")
    for g in root.iter(f"{{{SVG_NS}}}g"):
        if "node" in (g.get("class") or "").split():
            m = pattern.match(g.get("id") or "")
            if m and _text(g):
                nodes[m.group(1)] = _text(g)
    labels = {
        g.get("data-id"): _text(g)
        for g in root.iter(f"{{{SVG_NS}}}g")
        if "label" in (g.get("class") or "").split() and g.get("data-id")
    }
    links = []
    for path in root.iter(f"{{{SVG_NS}}}path"):
        edge = path.get("data-id") or ""
        body = re.sub(r"_\d+$", "", edge[2:]) if edge.startswith("L_") else ""
        for i, ch in enumerate(body):
            if ch == "_" and body[:i] in nodes and body[i + 1 :] in nodes:
                link = f"{nodes[body[:i]]} to {nodes[body[i + 1 :]]}"
                links.append(f"{link} ({labels[edge]})" if labels.get(edge) else link)
                break
    if links:
        return kind, "; ".join(links) + "."
    words = [_text(e) for e in root.iter() if e.tag in WORD_TAGS]
    seen = list(dict.fromkeys(w for w in words if w))
    return kind, ", ".join(seen) + "." if seen else kind


def accessible(svg: str, svg_id: str) -> str:
    """Name the drawing as one image: role img, with a title and a description.

    A title or description the author gave (accTitle, accDescr) is kept; otherwise one
    is made from the drawing. Mermaid's aria-roledescription goes, since it names a
    document role the image no longer has. The SVG is edited as text, never
    re-serialised, so the HTML inside its labels keeps its plain tag names.
    """
    root = ET.fromstring(svg)
    kind, made = _summary(root, svg_id)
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


def _unique(svg: str, svg_id: str) -> tuple[str, str]:
    """Give a repeat of the same diagram on one page its own ids."""
    seen = getattr(_page_ids, "seen", None)
    if seen is None:
        seen = _page_ids.seen = {}
    n = seen.get(svg_id, 0)
    seen[svg_id] = n + 1
    if not n:
        return svg, svg_id
    new = f"{svg_id}-{n}"
    return re.sub(rf"\b{re.escape(svg_id)}\b", new, svg), new


def figure(source: str) -> str:
    """The HTML for one diagram: a figure holding the inline SVG."""
    svg = render(source)
    svg_id = f"mermaid-{_key(source)[:12]}"
    svg, svg_id = _unique(svg, svg_id)
    svg = accessible(svg, svg_id)
    width = re.search(r"max-width:\s*([\d.]+)px", svg)
    style = f' style="--mermaid-width: {float(width.group(1)):.0f}"' if width else ""
    return f'<figure class="mermaid-svg"{style}>{svg}</figure>'


def fence(source, language, class_name, options, md, **kwargs):
    """pymdownx.superfences format function for ```mermaid."""
    try:
        return figure(source)
    except FALLBACK_ERRORS as exc:
        if _required():
            raise
        _warn(f"{exc.__class__.__name__}: {exc}; this diagram is drawn in the browser instead")
    return f'<pre class="mermaid mermaid-pending"><code>{html.escape(source)}</code></pre>'
