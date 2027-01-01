"""Copy the shared docs-site files into a Zensical site, or check that its copies match.

    python3 sync_shared.py <repo> [<repo> ...]           # write
    python3 sync_shared.py --check <repo> [<repo> ...]   # report drift, exit 1

Standard library only, so it runs with any python3 >= 3.10 without the repo's environment.
The canonical files live in ../templates/shared/, laid out as they sit in a site. The nav
test goes to tests/unit/ when that holds files git does not ignore, else tests/ (a leftover
folder of caches is no suite); it is skipped in a repo with no pytest suite, and in one whose build
prunes unlisted pages (scripts/prune_site.py), where an unlisted page never deploys. The
Mermaid renderer (docs_hooks/) and the figure stylesheet and script (figures.css, figures.js)
go only to a site whose docs/ has a ```mermaid block or whose zensical.toml already names the
renderer; --check also reports such a site whose zensical.toml does not point the mermaid
fence at it or does not load the figure files, and one whose ruff config would lint
docs_hooks/ under the site's own rules (techne lints the canonical copy). It also reports a
site whose theme fonts are not Inter and JetBrains Mono, the fonts shared.css's
metric-matched fallback faces are computed for. It reports override files without
custom_dir = "overrides", reveal.js without an extra_javascript entry, and prune_cache.py
without a prune step in the docs workflow.

Every shared file names techne as its canonical home, and a sync only replaces a file that
does: a site's own hand-written version is refused unless --force is given, so its
features are moved into config (extra.og_image) or its own files first.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

try:
    import tomllib
except ImportError:  # Python 3.10: the checks that read TOML are skipped
    tomllib = None

sys.dont_write_bytecode = True  # the plugin cache stays as installed
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "_shared"))
from git_env import without_repo_overrides  # noqa: E402  # ty: ignore[import-not-found]
from synced_copy import names_techne, sync_file  # noqa: E402  # ty: ignore[import-not-found]

SHARED = Path(__file__).resolve().parents[1] / "templates" / "shared"
NAV_TEST = Path("tests") / "test_docs_nav.py"
HOOKS = Path("docs_hooks")
FORMAT = "docs_hooks.mermaid_svg.fence"
# The figure stylesheet and script, needed only where diagrams are drawn: the zensical.toml
# list that must load each.
FIGURES = {
    Path("docs") / "stylesheets" / "figures.css": "extra_css",
    Path("docs") / "javascripts" / "figures.js": "extra_javascript",
}
# A ruff exclude pattern naming docs_hooks itself: docs_hooks, ./docs_hooks/, **/docs_hooks.
EXCLUDES_HOOKS = re.compile(r"(\./|\*\*/)?docs_hooks(/\*{1,2})?/?")
FILES = (
    Path("overrides") / "main.html",
    Path("overrides") / "partials" / "copyright.html",
    Path("docs") / "javascripts" / "reveal.js",
    Path("docs") / "javascripts" / "shared.js",
    Path("docs") / "stylesheets" / "shared.css",
    *FIGURES,
    NAV_TEST,
    HOOKS / "mermaid_svg.py",
    HOOKS / "prune_cache.py",
    HOOKS / "mermaid.css",
    HOOKS / "render.mjs",
    HOOKS / "package.json",
    HOOKS / "package-lock.json",
)


OVERRIDE_FILES = (
    Path("overrides") / "main.html",
    Path("overrides") / "partials" / "copyright.html",
    Path("docs") / "stylesheets" / "shared.css",
    Path("docs") / "javascripts" / "shared.js",
)


def read_project(repo: Path) -> dict | None:
    """Read zensical.toml as TOML, or None when it is absent or invalid."""
    if tomllib is None:
        return None
    try:
        return tomllib.loads((repo / "zensical.toml").read_text(errors="replace"))
    except tomllib.TOMLDecodeError:
        return None


def configured_custom_dir(repo: Path) -> str | None:
    project = read_project(repo)
    if project is None:
        return None
    return project.get("project", {}).get("theme", {}).get("custom_dir")


def configured_extra(repo: Path, key: str) -> list[str]:
    project = read_project(repo)
    if project is None:
        return []
    entries = project.get("project", {}).get(key, [])
    return [
        entry.get("path") if isinstance(entry, dict) else entry
        for entry in entries
        if isinstance(entry, (dict, str))
    ]


def configured_mermaid_renderer(repo: Path) -> bool:
    project = read_project(repo)
    if project is None:  # not readable as TOML here: the text is all there is to go by
        return FORMAT in (repo / "zensical.toml").read_text(errors="replace")
    extensions = project.get("project", {}).get("markdown_extensions", {})
    if not isinstance(extensions, dict):
        return False
    pymdownx = extensions.get("pymdownx", {})
    if not isinstance(pymdownx, dict):
        return False
    superfences = pymdownx.get("superfences", {})
    custom = superfences.get("custom_fences", []) if isinstance(superfences, dict) else []
    return any(isinstance(entry, dict) and entry.get("format") == FORMAT for entry in custom)


def uses_mermaid(repo: Path) -> bool:
    """The site draws Mermaid diagrams, or is already set up to."""
    if configured_mermaid_renderer(repo):
        return True
    fence = re.compile(r"^\s*(```|~~~)\s*mermaid\b", re.M)
    return any(fence.search(md.read_text(errors="replace")) for md in (repo / "docs").rglob("*.md"))


def lints_hooks(repo: Path) -> str | None:
    """The ruff config that would lint the synced docs_hooks/, or None."""
    if tomllib is None:
        return None
    for name in (".ruff.toml", "ruff.toml", "pyproject.toml"):  # ruff's precedence
        path = repo / name
        if not path.is_file():
            continue
        try:
            data = tomllib.loads(path.read_text(errors="replace"))
        except tomllib.TOMLDecodeError:
            return f"{name} (does not parse)"
        ruff = data.get("tool", {}).get("ruff") if name == "pyproject.toml" else data
        if ruff is None:
            continue
        # Top-level exclude only: lint.exclude would still let ruff format the copy.
        patterns = [*ruff.get("exclude", []), *ruff.get("extend-exclude", [])]
        return None if any(EXCLUDES_HOOKS.fullmatch(str(p)) for p in patterns) else name
    return None


def unloaded_figures(repo: Path) -> list[str]:
    """The figure files a Mermaid site's zensical.toml does not load, as "list: path"."""
    if tomllib is None:
        return []
    try:
        project = tomllib.loads((repo / "zensical.toml").read_text(errors="replace"))
    except tomllib.TOMLDecodeError:
        return ["its figure files (zensical.toml does not parse)"]
    project = project.get("project", {})
    missing = []
    for rel, key in FIGURES.items():
        want = rel.relative_to("docs").as_posix()
        # An entry is a path, or a table with one ({ path = "...", defer = true }).
        listed = [e.get("path") if isinstance(e, dict) else e for e in project.get(key, [])]
        if want not in listed:
            missing.append(f'{key} entry "{want}"')
    return missing


# shared.css carries fallback faces metric-matched to these web fonts (font_fallbacks.py).
# On a site with other fonts they would be wrong, and with font = false they would replace
# the system fonts for good, so --check reports such a site.
FONTS = {"text": "Inter", "code": "JetBrains Mono"}


def font_mismatch(repo: Path) -> str | None:
    """How the site's theme font differs from the one shared.css's fallbacks match, or None."""
    if tomllib is None:
        return None
    try:
        project = tomllib.loads((repo / "zensical.toml").read_text(errors="replace"))
    except tomllib.TOMLDecodeError:
        return "zensical.toml does not parse"
    theme = project.get("project", {}).get("theme", {})
    font = theme.get("font", {})
    if font is False:
        return "font = false"
    font = font if isinstance(font, dict) else {}
    # Zensical fills each unset key from the variant: modern (its default) gives Inter and
    # JetBrains Mono, classic gives Roboto and Roboto Mono (zensical config.py).
    variant = theme.get("variant", "modern")
    default = FONTS if variant == "modern" else {"text": "Roboto", "code": "Roboto Mono"}
    used = {k: font.get(k, default[k]) for k in FONTS}
    wrong = [f"font.{k} = {used[k]!r}" for k, want in FONTS.items() if used[k] != want]
    if wrong and variant != "modern":
        wrong.append(f"variant = {variant!r}")
    return ", ".join(wrong) or None


def unused_overrides(repo: Path) -> list[Path]:
    """Shared override assets that custom_dir does not load; none if it cannot be read."""
    if read_project(repo) is None or configured_custom_dir(repo) == "overrides":
        return []
    return [rel for rel in OVERRIDE_FILES if (repo / rel).is_file()]


def reveal_unused(repo: Path) -> bool:
    """Whether extra_javascript lacks a synced reveal.js; False if it cannot be read."""
    if read_project(repo) is None or not (repo / "docs" / "javascripts" / "reveal.js").is_file():
        return False
    return "javascripts/reveal.js" not in configured_extra(repo, "extra_javascript")


def uncommented(text: str) -> str:
    """Drop YAML comment-only lines without treating a value in prose as YAML."""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def docs_workflows(repo: Path) -> list[Path]:
    """Find workflow files that build or deploy this Zensical docs site."""
    found = []
    folder = repo / ".github" / "workflows"
    if not folder.is_dir():
        return found
    paths = sorted((*folder.glob("*.yml"), *folder.glob("*.yaml")))
    named = [path for path in paths if path.stem.lower() in {"docs", "documentation", "pages"}]
    if named:
        return named
    for path in paths:
        text = uncommented(path.read_text(errors="replace"))
        lower = text.lower()
        if "zensical" in lower or "docs_hooks" in lower or "prune mermaid" in lower:
            found.append(path)
    return found


def prune_unused(repo: Path) -> tuple[str | None, list[Path]]:
    """Report the docs workflow state for a synced prune_cache.py."""
    if not (repo / "docs_hooks" / "prune_cache.py").is_file():
        return None, []
    workflows = docs_workflows(repo)
    if not workflows:
        return "no docs workflow", []
    missing = []
    for path in workflows:
        text = uncommented(path.read_text(errors="replace"))
        if "prune_cache.py" not in text:
            missing.append(path)
    if missing:
        return "missing prune step", missing
    return None, []


def in_use(repo: Path, folder: str) -> bool:
    """The repo's folder holds files git tracks or would add. Outside git, it exists."""
    if not (repo / folder).is_dir():
        return False
    try:
        done = subprocess.run(
            ["git", "-C", str(repo), "ls-files", "-co", "--exclude-standard", "--", folder],
            capture_output=True,
            text=True,
            errors="replace",
            env=without_repo_overrides(),
            check=False,
        )
    except OSError:  # no git
        return True
    return done.returncode != 0 or bool(done.stdout.strip())


def destination(repo: Path, rel: Path) -> Path | None:
    """Where a shared file goes in this repo, or None when it does not apply."""
    if rel.parts[0] == HOOKS.name or rel in FIGURES:
        return repo / rel if uses_mermaid(repo) else None
    if rel != NAV_TEST:
        return repo / rel
    if not in_use(repo, "tests") or (repo / "scripts" / "prune_site.py").is_file():
        return None
    pyproject = repo / "pyproject.toml"
    if not pyproject.is_file() or "pytest" not in pyproject.read_text():
        return None
    return repo / ("tests/unit" if in_use(repo, "tests/unit") else "tests") / rel.name


def plan(repo: Path) -> list[tuple[Path, Path]]:
    pairs = []
    for rel in FILES:
        dest = destination(repo, rel)
        if dest is not None:
            pairs.append((SHARED / rel, dest))
    return pairs


def is_synced_copy(path: Path) -> bool:
    if path.name == "package-lock.json":  # a lockfile has no room for the marker
        try:
            return json.loads(path.read_text()).get("name") == "docs-hooks"
        except ValueError:
            return False
    return names_techne(path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repos", nargs="+", type=Path)
    parser.add_argument("--check", action="store_true", help="report drift, write nothing")
    parser.add_argument(
        "--force", action="store_true", help="also replace a site's own hand-written version"
    )
    args = parser.parse_args()

    drift = 0
    for repo in (r.resolve() for r in args.repos):
        if not (repo / "zensical.toml").is_file():
            print(f"{repo}: no zensical.toml, skipped")
            continue
        for src, dest in plan(repo):
            drift += sync_file(
                repo,
                src,
                dest,
                check=args.check,
                force=args.force,
                is_copy=is_synced_copy,
                own="the site's own version",
            )
        for rel in unused_overrides(repo):
            drift += 1
            print(
                f"{repo.name}: {rel.as_posix()} is unused; zensical.toml does not set "
                'custom_dir = "overrides"; add it under [project.theme] '
                "(see the docs-site skill, Shared files)"
            )
        if reveal_unused(repo):
            drift += 1
            print(
                f"{repo.name}: docs/javascripts/reveal.js is unused; zensical.toml does not list "
                '"javascripts/reveal.js" in extra_javascript; add it under [project] '
                "(see the docs-site skill, Shared files)"
            )
        prune_state, prune_workflows = prune_unused(repo)
        if prune_state == "no docs workflow":
            drift += 1
            print(
                f"{repo.name}: docs_hooks/prune_cache.py is unused; no docs workflow was found; "
                "add a docs workflow with a Prune Mermaid cache step "
                "(see the docs-site skill, Mermaid diagrams)"
            )
        elif prune_state == "missing prune step":
            drift += 1
            names = ", ".join(path.name for path in prune_workflows)
            print(
                f"{repo.name}: docs_hooks/prune_cache.py is unused; {names} has no prune step "
                "for python3 docs_hooks/prune_cache.py; add a Prune Mermaid cache step "
                "(see the docs-site skill, Mermaid diagrams)"
            )
        if uses_mermaid(repo) and not configured_mermaid_renderer(repo):
            drift += 1
            print(
                f"{repo.name}: zensical.toml does not point the mermaid fence at {FORMAT} "
                "(see the docs-site skill, Mermaid diagrams)"
            )
        for missing in unloaded_figures(repo) if uses_mermaid(repo) else []:
            drift += 1
            print(f"{repo.name}: zensical.toml does not list {missing}")
        mismatch = font_mismatch(repo)
        if mismatch:
            drift += 1
            print(
                f"{repo.name}: zensical.toml theme has {mismatch}, but shared.css's fallback "
                'faces match font.text = "Inter" and font.code = "JetBrains Mono" '
                "(see the docs-site skill, shared files)"
            )
        config = lints_hooks(repo) if uses_mermaid(repo) else None
        if config:
            drift += 1
            print(
                f'{repo.name}: {config} lints docs_hooks/; add extend-exclude = ["docs_hooks"] '
                "to its ruff config (techne lints the canonical copy)"
            )
    if args.check and not drift:
        print("shared docs-site files match")
    return 1 if drift else 0


if __name__ == "__main__":
    sys.exit(main())
