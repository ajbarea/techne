"""Compute metric-matched @font-face fallback overrides and verify shared.css.

    python3 font_fallbacks.py             # print generated CSS block
    python3 font_fallbacks.py --check     # verify shared.css matches, exit 1 on drift
    uv run --with 'fonttools[woff]' python3 font_fallbacks.py --measure
        # recompute metrics from Google Fonts + local fonts; woff2 needs brotli, local
        # fonts need fc-match; exit 1 on drift, 2 when a probe could not be measured

Implements the Chrome / Fontaine metric-override method:
- Chrome, "Improved font fallbacks": https://developer.chrome.com/blog/font-fallbacks
- Chrome, "Framework tools for font fallbacks": https://developer.chrome.com/blog/framework-tools-font-fallback
- Fontaine / Capsize Latin glyph frequency weighting (xWidthAvg) and override equations:
  size-adjust       = (web.x_width_avg / web.units_per_em) / (fb.x_width_avg / fb.units_per_em)
  ascent-override   = web.ascent / (web.units_per_em * size_adjust)
  descent-override  = abs(web.descent) / (web.units_per_em * size_adjust)
  line-gap-override = web.line_gap / (web.units_per_em * size_adjust)
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SHARED_CSS = (
    Path(__file__).resolve().parents[1]
    / "templates"
    / "shared"
    / "docs"
    / "stylesheets"
    / "shared.css"
)

# Capsize Latin character frequency table (enwikinews corpus), matching Fontaine & next/font.
LATIN_WEIGHTS: dict[str, float] = {
    "0": 0.0053,
    "1": 0.0023,
    "2": 0.0026,
    "3": 0.001,
    "4": 0.0008,
    "5": 0.0015,
    "6": 0.0007,
    "7": 0.0005,
    "8": 0.0007,
    "9": 0.0006,
    ",": 0.0083,
    " ": 0.154,
    "t": 0.0672,
    "h": 0.0351,
    "e": 0.0922,
    "o": 0.0571,
    "f": 0.017,
    "P": 0.0023,
    "p": 0.0163,
    "l": 0.0304,
    "'": 0.0014,
    "s": 0.0469,
    "R": 0.0015,
    "u": 0.0207,
    "b": 0.0114,
    "i": 0.0588,
    "c": 0.0232,
    "C": 0.0031,
    "n": 0.0578,
    "a": 0.0668,
    "d": 0.0298,
    "y": 0.0123,
    "w": 0.011,
    "B": 0.002,
    "r": 0.0526,
    "z": 0.0011,
    "G": 0.0011,
    "j": 0.0009,
    "T": 0.0041,
    ".": 0.0079,
    "L": 0.0012,
    "k": 0.0046,
    "m": 0.0181,
    "]": 0.0007,
    "J": 0.0009,
    "F": 0.0015,
    "v": 0.0076,
    "g": 0.0155,
    "A": 0.004,
    "N": 0.0014,
    "-": 0.0018,
    "H": 0.0013,
    "D": 0.0013,
    "M": 0.0025,
    "I": 0.0022,
    "E": 0.0011,
    '"': 0.0012,
    "S": 0.0041,
    "(": 0.001,
    ")": 0.001,
    "x": 0.0025,
    "W": 0.0012,
    "Q": 0.0001,
    "Y": 0.0003,
    "q": 0.0008,
    "V": 0.0005,
    "\u00e1": 0.0001,
    "K": 0.0007,
    "U": 0.0016,
    "=": 0.0007,
    "[": 0.0021,
    "O": 0.0009,
    "\u00e9": 0.0001,
    "$": 0.0002,
    ":": 0.0008,
    "|": 0.0038,
    "/": 0.0001,
    "%": 0.0001,
    "Z": 0.0002,
    ";": 0.0001,
    "X": 0.0001,
}

GOOGLE_FONTS_CSS_URL = "https://fonts.googleapis.com/css?family=Inter:400,700%7CJetBrains+Mono:400,700&display=fallback"


@dataclass(frozen=True)
class FontMetrics:
    units_per_em: int
    ascent: int
    descent: int
    line_gap: int
    x_width_avg: int


@dataclass(frozen=True)
class FallbackOverrides:
    size_adjust: str
    ascent_override: str
    descent_override: str
    line_gap_override: str


@dataclass(frozen=True)
class FallbackSpec:
    family: str
    web_key: str
    fallback_key: str
    local_names: tuple[str, ...]
    font_weight: str


# Measured from the Google Fonts woff2 files (Inter v21, JetBrains Mono v24) via fontTools.
WEB_FONT_METRICS: dict[str, FontMetrics] = {
    "inter-400": FontMetrics(
        units_per_em=2048, ascent=1984, descent=-494, line_gap=0, x_width_avg=978
    ),
    "inter-700": FontMetrics(
        units_per_em=2048, ascent=1984, descent=-494, line_gap=0, x_width_avg=1008
    ),
    "jetbrains-mono-400": FontMetrics(
        units_per_em=1000, ascent=1020, descent=-300, line_gap=0, x_width_avg=600
    ),
    "jetbrains-mono-700": FontMetrics(
        units_per_em=1000, ascent=1020, descent=-300, line_gap=0, x_width_avg=600
    ),
}

# Measured from local font files via fontTools (and matching Capsize system font metrics for Arial,
# Helvetica, and Courier New, which share exact advance widths with Arimo/Liberation Sans and
# Cousine/Liberation Mono).
FALLBACK_METRICS: dict[str, FontMetrics] = {
    "arial-400": FontMetrics(
        units_per_em=2048, ascent=1854, descent=-434, line_gap=67, x_width_avg=913
    ),
    "arial-700": FontMetrics(
        units_per_em=2048, ascent=1854, descent=-434, line_gap=67, x_width_avg=983
    ),
    "dejavu-sans-400": FontMetrics(
        units_per_em=2048, ascent=1901, descent=-483, line_gap=0, x_width_avg=1041
    ),
    "dejavu-sans-700": FontMetrics(
        units_per_em=2048, ascent=1901, descent=-483, line_gap=0, x_width_avg=1176
    ),
    "roboto-400": FontMetrics(
        units_per_em=2048, ascent=1900, descent=-500, line_gap=0, x_width_avg=911
    ),
    "roboto-700": FontMetrics(
        units_per_em=2048, ascent=1900, descent=-500, line_gap=0, x_width_avg=927
    ),
    "courier-400": FontMetrics(
        units_per_em=2048, ascent=1705, descent=-615, line_gap=0, x_width_avg=1229
    ),
    "courier-700": FontMetrics(
        units_per_em=2048, ascent=1705, descent=-615, line_gap=0, x_width_avg=1229
    ),
    "dejavu-mono-400": FontMetrics(
        units_per_em=2048, ascent=1901, descent=-483, line_gap=0, x_width_avg=1233
    ),
    "dejavu-mono-700": FontMetrics(
        units_per_em=2048, ascent=1901, descent=-483, line_gap=0, x_width_avg=1233
    ),
}

FALLBACK_SPECS: tuple[FallbackSpec, ...] = (
    FallbackSpec(
        family="Inter Fallback",
        web_key="inter-400",
        fallback_key="arial-400",
        local_names=("Arial", "Helvetica", "Arimo", "Liberation Sans"),
        font_weight="100 599",
    ),
    FallbackSpec(
        family="Inter Fallback",
        web_key="inter-700",
        fallback_key="arial-700",
        local_names=("Arial Bold", "Helvetica Bold", "Arimo Bold", "Liberation Sans Bold"),
        font_weight="600 900",
    ),
    FallbackSpec(
        family="Inter Fallback DejaVu",
        web_key="inter-400",
        fallback_key="dejavu-sans-400",
        local_names=("DejaVu Sans",),
        font_weight="100 599",
    ),
    FallbackSpec(
        family="Inter Fallback DejaVu",
        web_key="inter-700",
        fallback_key="dejavu-sans-700",
        local_names=("DejaVu Sans Bold",),
        font_weight="600 900",
    ),
    FallbackSpec(
        family="Inter Fallback Roboto",
        web_key="inter-400",
        fallback_key="roboto-400",
        local_names=("Roboto",),
        font_weight="100 599",
    ),
    FallbackSpec(
        family="Inter Fallback Roboto",
        web_key="inter-700",
        fallback_key="roboto-700",
        local_names=("Roboto Bold",),
        font_weight="600 900",
    ),
    FallbackSpec(
        family="JetBrains Mono Fallback",
        web_key="jetbrains-mono-400",
        fallback_key="courier-400",
        local_names=("Courier New", "Cousine", "Liberation Mono", "Noto Mono"),
        font_weight="100 599",
    ),
    FallbackSpec(
        family="JetBrains Mono Fallback",
        web_key="jetbrains-mono-700",
        fallback_key="courier-700",
        local_names=("Courier New Bold", "Cousine Bold", "Liberation Mono Bold"),
        font_weight="600 900",
    ),
    FallbackSpec(
        family="JetBrains Mono Fallback DejaVu",
        web_key="jetbrains-mono-400",
        fallback_key="dejavu-mono-400",
        local_names=("DejaVu Sans Mono",),
        font_weight="100 599",
    ),
    FallbackSpec(
        family="JetBrains Mono Fallback DejaVu",
        web_key="jetbrains-mono-700",
        fallback_key="dejavu-mono-700",
        local_names=("DejaVu Sans Mono Bold",),
        font_weight="600 900",
    ),
)

TEXT_FALLBACK_STACK = (
    'var(--md-text-font, _), "Inter Fallback", "Inter Fallback DejaVu", '
    '"Inter Fallback Roboto", -apple-system, BlinkMacSystemFont, Helvetica, Arial, sans-serif'
)
CODE_FALLBACK_STACK = (
    'var(--md-code-font, _), "JetBrains Mono Fallback", "JetBrains Mono Fallback DejaVu", '
    "SFMono-Regular, Consolas, Menlo, monospace"
)


def to_percentage(value: float, digits: int = 4) -> str:
    """Format a ratio as a CSS percentage, dropping trailing zeroes like Fontaine."""
    pct = round(value * 100, digits)
    text = f"{pct:.{digits}f}".rstrip("0").rstrip(".")
    return f"{text}%"


def compute_overrides(web: FontMetrics, fallback: FontMetrics) -> FallbackOverrides:
    """Compute @font-face metric overrides for fallback to match web."""
    preferred_ratio = web.x_width_avg / web.units_per_em
    fallback_ratio = fallback.x_width_avg / fallback.units_per_em
    size_adjust = preferred_ratio / fallback_ratio
    adjusted_em = web.units_per_em * size_adjust
    return FallbackOverrides(
        size_adjust=to_percentage(size_adjust),
        ascent_override=to_percentage(web.ascent / adjusted_em),
        descent_override=to_percentage(abs(web.descent) / adjusted_em),
        line_gap_override=to_percentage(web.line_gap / adjusted_em),
    )


def extract_metrics(font_path: Path, wght: int | None = None) -> FontMetrics:
    """Extract OpenType metrics and Capsize Latin xWidthAvg from a real font file."""
    from fontTools.ttLib import TTFont  # ty: ignore[import-not-found]
    from fontTools.varLib.instancer import instantiateVariableFont  # ty: ignore[import-not-found]

    tt: Any = TTFont(str(font_path))
    if wght is not None and "fvar" in tt:
        tt = instantiateVariableFont(tt, {"wght": wght})
    cmap = tt.getBestCmap()
    hmtx = tt["hmtx"]
    os2 = tt["OS/2"]
    hhea = tt["hhea"]
    x_avg = os2.xAvgCharWidth
    weighted = sum(
        (hmtx[cmap[ord(ch)]][0] if cmap.get(ord(ch)) else x_avg) * weight
        for ch, weight in LATIN_WEIGHTS.items()
    )
    return FontMetrics(
        units_per_em=int(tt["head"].unitsPerEm),
        ascent=int(hhea.ascent),
        descent=int(hhea.descent),
        line_gap=int(hhea.lineGap),
        x_width_avg=round(weighted),
    )


def render_font_face(spec: FallbackSpec, overrides: FallbackOverrides) -> str:
    """Render one @font-face rule for a FallbackSpec."""
    src = ", ".join(f'local("{name}")' for name in spec.local_names)
    return "\n".join(
        [
            "@font-face {",
            f'  font-family: "{spec.family}";',
            f"  src: {src};",
            f"  font-weight: {spec.font_weight};",
            f"  size-adjust: {overrides.size_adjust};",
            f"  ascent-override: {overrides.ascent_override};",
            f"  descent-override: {overrides.descent_override};",
            f"  line-gap-override: {overrides.line_gap_override};",
            "}",
        ]
    )


def render_css() -> str:
    """Render the full fallback @font-face rules and body font-family stack."""
    blocks = [
        render_font_face(
            spec,
            compute_overrides(WEB_FONT_METRICS[spec.web_key], FALLBACK_METRICS[spec.fallback_key]),
        )
        for spec in FALLBACK_SPECS
    ]
    blocks.append(
        "\n".join(
            [
                "body {",
                f"  --md-text-font-family: {TEXT_FALLBACK_STACK};",
                f"  --md-code-font-family: {CODE_FALLBACK_STACK};",
                "}",
            ]
        )
    )
    return "\n\n".join(blocks) + "\n"


def _normalize_ws(text: str) -> str:
    return " ".join(text.split())


def check_css(css_path: Path = SHARED_CSS) -> list[str]:
    """Return a list of drift descriptions between css_path and the generated fallback CSS."""
    css = css_path.read_text()
    # Strip CSS comments before matching rules so commented-out blocks never satisfy the check.
    stripped = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    errors: list[str] = []

    face_blocks = [
        _normalize_ws(m.group(0)) for m in re.finditer(r"@font-face\s*\{[^}]*\}", stripped)
    ]
    for spec in FALLBACK_SPECS:
        overrides = compute_overrides(
            WEB_FONT_METRICS[spec.web_key], FALLBACK_METRICS[spec.fallback_key]
        )
        expected = _normalize_ws(render_font_face(spec, overrides))
        if expected not in face_blocks:
            errors.append(
                f'missing or drifted @font-face "{spec.family}" (font-weight: {spec.font_weight})'
            )
        # A second face for the same family and weights would win over the matched one.
        family, weight = f'font-family: "{spec.family}";', f"font-weight: {spec.font_weight};"
        if sum(family in block and weight in block for block in face_blocks) > 1:
            errors.append(f'duplicate @font-face "{spec.family}" (font-weight: {spec.font_weight})')

    # Anchored so "tbody {" or ".body {" never stands in for the body rule.
    body_blocks = [
        _normalize_ws(m.group(0)) for m in re.finditer(r"(?<![\w.#-])body\s*\{[^}]*\}", stripped)
    ]
    for prop, stack in (
        ("--md-text-font-family", TEXT_FALLBACK_STACK),
        ("--md-code-font-family", CODE_FALLBACK_STACK),
    ):
        want = _normalize_ws(f"{prop}: {stack};")
        declaring = [block for block in body_blocks if f"{prop}:" in block]
        # Every body rule that sets the stack must set this one, or a later rule overrides it.
        if not declaring or any(want not in block for block in declaring):
            errors.append(f"missing or drifted {prop} declaration on body")

    return errors


def _fetch_google_font_urls() -> dict[str, str]:
    req = urllib.request.Request(
        GOOGLE_FONTS_CSS_URL,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
        },
    )
    css = urllib.request.urlopen(req, timeout=20).read().decode()
    out: dict[str, str] = {}
    for family, key in (("Inter", "inter"), ("JetBrains Mono", "jetbrains-mono")):
        pattern = (
            rf"/\* latin \*/\s*@font-face\s*\{{[^}}]*font-family:\s*'{re.escape(family)}'"
            r"[^}]*src:\s*url\(([^)]+)\)"
        )
        m = re.search(pattern, css)
        if not m:
            raise RuntimeError(f"Could not locate latin woff2 URL for {family}")
        out[key] = m.group(1)
    return out


def measure_live() -> int:
    """Re-measure Google Fonts and local fonts via fontTools against recorded tables."""
    try:
        import brotli  # noqa: F401  # ty: ignore[import-not-found]
    except ImportError:
        try:
            import brotlicffi  # noqa: F401  # ty: ignore[import-not-found]
        except ImportError:
            print(
                "--measure reads woff2 files, which needs brotli: "
                "uv run --with 'fonttools[woff]' python3 font_fallbacks.py --measure",
                file=sys.stderr,
            )
            return 2
    urls = _fetch_google_font_urls()
    mismatches = 0
    skipped = 0
    for key_prefix, url in urls.items():
        raw = urllib.request.urlopen(url, timeout=20).read()
        with tempfile.NamedTemporaryFile(suffix=".woff2") as tmp:
            tmp.write(raw)
            tmp.flush()
            for wght in (400, 700):
                key = f"{key_prefix}-{wght}"
                measured = extract_metrics(Path(tmp.name), wght=wght)
                recorded = WEB_FONT_METRICS[key]
                status = "ok" if measured == recorded else "DIFFERS"
                if measured != recorded:
                    mismatches += 1
                print(f"{key:22s} {status} measured={measured} recorded={recorded}")

    local_probes = {
        "arial-400": "Arimo:regular",
        "arial-700": "Arimo:bold",
        "dejavu-sans-400": "DejaVu Sans:regular",
        "dejavu-sans-700": "DejaVu Sans:bold",
        "roboto-400": "Roboto:regular",
        "roboto-700": "Roboto:bold",
        "courier-400": "Cousine:regular",
        "courier-700": "Cousine:bold",
        "dejavu-mono-400": "DejaVu Sans Mono:regular",
        "dejavu-mono-700": "DejaVu Sans Mono:bold",
    }
    for key, pattern in local_probes.items():
        matched = subprocess.check_output(["fc-match", "-f", "%{family[0]}|%{file}", pattern])
        family, _, file = matched.decode().strip().partition("|")
        path = Path(file)
        # fc-match substitutes another font for a missing one; measuring that is no evidence.
        if family != pattern.split(":")[0]:
            skipped += 1
            print(f"{key:22s} SKIPPED (not installed; fc-match gave {family})")
            continue
        measured = extract_metrics(path)
        recorded = FALLBACK_METRICS[key]
        status = "ok" if measured == recorded else "DIFFERS"
        if measured != recorded:
            mismatches += 1
        print(f"{key:22s} {status} ({path.name}) measured={measured} recorded={recorded}")
    return 1 if mismatches else 2 if skipped else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--check", action="store_true", help="check shared.css against computed CSS"
    )
    parser.add_argument("--css", type=Path, default=SHARED_CSS, help="CSS path for --check")
    parser.add_argument(
        "--measure",
        action="store_true",
        help="extract metrics from Google Fonts woff2 + local fonts via fontTools",
    )
    args = parser.parse_args()

    if args.measure:
        return measure_live()
    if args.check:
        errors = check_css(args.css)
        if errors:
            for err in errors:
                print(err, file=sys.stderr)
            return 1
        print(f"{args.css}: font fallback overrides match")
        return 0
    print(render_css(), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
