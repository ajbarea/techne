"""Drop unused Mermaid SVG drawings from .cache/mermaid-svg/ before CI saves the cache.

Shared by every sister docs site. The canonical copy is in techne
(plugins/techne/skills/docs-site/templates/shared/); edit it there and run the docs-site
sync, never in a site.

mermaid_svg.py writes the keys it read or drew to .cache/mermaid-svg.used beside the cache.
When that manifest is missing (for instance, an older renderer), this script deletes nothing
so the cache is left intact. Only files named like a drawing's key (64 hex digits, .svg) are
ever deleted, so a cache path pointed at a folder of other SVGs loses none of them. Run it
after a `zensical build --clean`: an incremental build skips unchanged pages, so their keys
are missing from the manifest and their drawings would be drawn again next time.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path


KEY = re.compile(r"[0-9a-f]{64}")


def cache_dir() -> Path:
    return Path(os.environ.get("MERMAID_SVG_CACHE") or ".cache/mermaid-svg")


def manifest_path(cache: Path) -> Path:
    resolved = cache.resolve()
    return resolved.parent / f"{resolved.name}.used"


def prune(cache: Path | None = None, manifest: Path | None = None) -> tuple[int, int]:
    """Delete cached .svg files absent from the manifest; return (kept, pruned)."""
    target = cache if cache is not None else cache_dir()
    used_file = manifest if manifest is not None else manifest_path(target)
    if not used_file.is_file() or not target.is_dir():
        return 0, 0
    used = {
        line.strip()
        for line in used_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    kept = 0
    pruned = 0
    for svg in sorted(target.glob("*.svg")):
        if not svg.is_file() or not KEY.fullmatch(svg.stem):
            continue
        if svg.stem in used:
            kept += 1
        else:
            svg.unlink()
            pruned += 1
    return kept, pruned


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--cache",
        type=Path,
        default=None,
        help="cache directory (default: $MERMAID_SVG_CACHE or .cache/mermaid-svg)",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="manifest of used keys (default: <cache>.used beside the cache)",
    )
    args = parser.parse_args(argv)
    target = args.cache if args.cache is not None else cache_dir()
    used_file = args.manifest if args.manifest is not None else manifest_path(target)
    if not used_file.is_file():
        print("mermaid-svg cache: no manifest, skipped")
        return 0
    kept, pruned = prune(target, used_file)
    print(f"mermaid-svg cache: kept {kept}, pruned {pruned}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
