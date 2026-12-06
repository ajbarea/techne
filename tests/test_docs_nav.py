"""Every page under docs/ is in the zensical.toml nav, and Mermaid is drawn at build time.

A page the nav leaves out still deploys, unreachable from the site. Zensical
0.0.70+ can hold pages back (exclude_docs, not_in_nav); this check does not read
those settings, so working notes belong outside docs/.

A ```mermaid block left to Zensical's browser renderer shows its source until the
library loads, then the page jumps; docs_hooks/mermaid_svg.py draws it while the
site builds instead. Pointing the fence there means restating Zensical's default
extension list, so the restated list is held to the installed Zensical's defaults.

Shared by every sister docs site; the canonical copy is in techne
(plugins/techne/skills/docs-site/templates/shared/).
"""

import re
import tomllib
import types
from pathlib import Path

import pytest

HERE = Path(__file__).resolve()
ROOT = next(p for p in HERE.parents if (p / "zensical.toml").is_file())
UNLISTED = "published but not in the nav; list it or move it out of docs/"
MISSING = "in the nav but missing from docs/"
FORMAT = "docs_hooks.mermaid_svg.fence"
SAME_FORMAT = {FORMAT, "pymdownx.superfences.fence_code_format"}
MERMAID = re.compile(r"^\s*(```|~~~)\s*mermaid\b", re.MULTILINE)


def nav_pages(entries: object) -> set[str]:
    if isinstance(entries, list):
        return {page for entry in entries for page in nav_pages(entry)}
    if isinstance(entries, dict):
        return {page for v in entries.values() for page in nav_pages(v)}
    # External links, and static pages the build generates, are not sources.
    if isinstance(entries, str) and entries.endswith(".md"):
        return {entries}
    return set()


def test_every_docs_page_is_in_the_nav() -> None:
    config = tomllib.loads((ROOT / "zensical.toml").read_text())
    listed = nav_pages(config["project"]["nav"])
    docs = ROOT / "docs"
    sources = {p.relative_to(docs).as_posix() for p in docs.rglob("*.md")}
    assert sources - listed == set(), UNLISTED
    assert listed - sources == set(), MISSING


def test_mermaid_is_drawn_at_build() -> None:
    docs = ROOT / "docs"
    if not any(MERMAID.search(p.read_text(errors="replace")) for p in docs.rglob("*.md")):
        return
    project = tomllib.loads((ROOT / "zensical.toml").read_text())["project"]
    superfences = project.get("markdown_extensions", {}).get("pymdownx", {}).get("superfences")
    fences = (superfences or {}).get("custom_fences", [])
    assert any(f.get("name") == "mermaid" and f.get("format") == FORMAT for f in fences), (
        f"docs/ has a mermaid block, but zensical.toml does not draw it with {FORMAT}"
    )
    assert (ROOT / "docs_hooks" / "mermaid_svg.py").is_file(), "docs_hooks/ is not synced"


def _dotted(value: object) -> object:
    """A function in Zensical's defaults is written in zensical.toml as its dotted path."""
    if isinstance(value, types.FunctionType):
        return f"{value.__module__}.{value.__name__}"
    return value


def test_restated_extensions_keep_zensicals_defaults() -> None:
    project = tomllib.loads((ROOT / "zensical.toml").read_text())["project"]
    restated = project.get("markdown_extensions")
    if not restated:
        return  # Zensical's own defaults apply
    defaults = pytest.importorskip("zensical.config").DEFAULT_MARKDOWN_EXTENSIONS
    flat = {k: v for k, v in restated.items() if k != "pymdownx"}
    flat |= {f"pymdownx.{k}": v for k, v in restated.get("pymdownx", {}).items()}
    for name, config in defaults.items():
        assert name in flat, f"zensical.toml drops Zensical's default extension {name}"
        mine = dict(flat[name] or {})
        if name == "pymdownx.superfences":
            # superfences reads a missing format as fence_code_format, so naming that
            # formatter (or this renderer) is the default, and any other one is a change.
            mine["custom_fences"] = [
                {k: v for k, v in f.items() if not (k == "format" and v in SAME_FORMAT)}
                for f in mine.get("custom_fences", [])
            ]
        expected = {k: _dotted(v) for k, v in (config or {}).items()}
        assert mine == expected, f"zensical.toml changes Zensical's default {name}"
