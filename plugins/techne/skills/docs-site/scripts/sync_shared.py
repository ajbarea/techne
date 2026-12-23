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
metric-matched fallback faces are computed for.

Every shared file names techne as its canonical home, and a sync only replaces a file that
does: a site's own hand-written version is refused unless --force is given, so its
features are moved into config (extra.og_image) or its own files first.
"""

from __future__ import annotations

import argparse
import filecmp
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import tomllib
except ImportError:  # Python 3.10: the ruff check is skipped
    tomllib = None

sys.dont_write_bytecode = True  # the plugin cache stays as installed
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "_shared"))
from git_env import without_repo_overrides  # noqa: E402  # ty: ignore[import-not-found]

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
MARKER = "canonical copy is in techne"


def uses_mermaid(repo: Path) -> bool:
    """The site draws Mermaid diagrams, or is already set up to."""
    if FORMAT in (repo / "zensical.toml").read_text(errors="replace"):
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
    return MARKER in " ".join(path.read_text(errors="replace").lower().split())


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
            rel = dest.relative_to(repo)
            if dest.is_symlink():
                drift += 1
                print(f"{repo.name}: {rel} is a symlink, refused")
                continue
            if dest.is_file() and filecmp.cmp(src, dest, shallow=False):
                continue
            state = "differs" if dest.is_file() else "missing"
            if args.check:
                drift += 1
                print(f"{repo.name}: {rel} {state}")
            elif state == "differs" and not args.force and not is_synced_copy(dest):
                drift += 1
                print(
                    f"{repo.name}: {rel} is the site's own version, refused (--force replaces it)"
                )
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dest)
                print(f"{repo.name}: {rel} {'updated' if state == 'differs' else 'added'}")
        if uses_mermaid(repo) and FORMAT not in (repo / "zensical.toml").read_text():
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
