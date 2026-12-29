#!/usr/bin/env python3
"""Measure accepted papers for cohesion_check's list-profile range.

Usage: python cohesion_calibrate.py SOURCE... > rows.csv

Each SOURCE is an arXiv id (its LaTeXML page at arxiv.org/html/<id>, fetched through
polite_http, which honours robots.txt and arXiv's crawl delay), a saved copy of such a page
(.html), or a LaTeX root (.tex). arXiv's robots.txt disallows /src, so accepted papers are
read from their HTML rendering, mapped back to the sections, run-in heads and lists the
checker reads. Prints one CSV row per source in cohesion-calibration.csv's column order;
append the rows of papers a venue accepted, never of a draft under review.
"""

from __future__ import annotations

import argparse
import pathlib
import re
import sys
from html.parser import HTMLParser

sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import cohesion_check  # noqa: E402

TOOL = "graphe-cohesion-calibrate"
ARXIV_ID = re.compile(r"^\d{4}\.\d{4,5}(?:v\d+)?$")
# LaTeXML classes whose content is not running prose.
SKIP = frozenset(
    (
        "ltx_figure",
        "ltx_table",
        "ltx_abstract",
        "ltx_note",
        "ltx_listing",
        "ltx_float",
        "ltx_authors",
        "ltx_tabular",
        "ltx_keywords",
        "ltx_classification",
        "ltx_tag",
        "ltx_acknowledgements",
        "ltx_page_footer",
        "ltx_role_footnote",
        "ltx_theorem",
    )
)
# Where the body ends, as cohesion_check.END_OF_BODY ends it in LaTeX.
STOP = frozenset(("ltx_bibliography", "ltx_appendix"))
TITLES = {
    "ltx_title_section": "section",
    "ltx_title_subsection": "subsection",
    "ltx_title_subsubsection": "subsubsection",
    "ltx_title_paragraph": "paragraph",
    "ltx_title_subparagraph": "paragraph",
}
LIST_CLASSES = frozenset(("ltx_itemize", "ltx_enumerate", "ltx_description"))
# Display math: one placeholder, as cohesion_check.body sets one for an equation.
EQUATIONS = frozenset(("ltx_equation", "ltx_equationgroup"))
# The fonts LaTeXML gives \textbf, \textit, \emph and \textsc. Each run is written back as
# \textbf{...}, and cohesion_check decides whether it opens a run-in head, as it does in a draft.
LEAD_CLASSES = frozenset(("ltx_font_bold", "ltx_font_italic", "ltx_emph", "ltx_font_smallcaps"))
# Characters page text must not carry into LaTeX unescaped: a `%` would hide the rest of the line,
# a `$` open math, a brace unbalance a group, a backslash start a command.
_TEX_SPECIAL = re.compile(r"[\\%$&#_{}]")


def _escape(m: re.Match[str]) -> str:
    """A page character as LaTeX text: a backslash as \\textbackslash{} (a doubled one would
    still let `\\item` after it read as a command), the rest behind a backslash."""
    return "\\textbackslash{}" if m[0] == "\\" else "\\" + m[0]


_NUMBERING = re.compile(r"^\s*(?:[IVXLC]+\.?|[A-Z]\.|\d+(?:\.\d+)*\.?)\s+")


class LaTeXMLReader(HTMLParser):
    """Rebuild the outline LaTeX of a LaTeXML page: sections, run-in heads, lists, paragraphs."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.stack: list[tuple[str, str]] = []
        self.skip = 0
        self.title: tuple[str, list[str]] | None = None
        self.stopped = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.stopped:
            return
        classes = set((dict(attrs).get("class") or "").split())
        if self.skip:
            self.skip += 1
            self.stack.append((tag, "skip"))
            return
        if classes & STOP:
            self.stopped = True
            return
        if classes & (SKIP | EQUATIONS) or tag in (
            "nav",
            "header",
            "footer",
            "script",
            "style",
            "math",
        ):
            if tag == "math" or classes & EQUATIONS:
                self.out.append(" $x$ ")
            self.skip = 1
            self.stack.append((tag, "skip"))
            return
        kind = ""
        command = next((TITLES[c] for c in classes if c in TITLES), None)
        if command and tag.startswith("h"):
            self.title, kind = (command, []), "title"
        elif tag in ("ul", "ol", "dl") and classes & LIST_CLASSES:
            self.out.append("\n\n\\begin{itemize}\n")
            kind = "list"
        elif tag == "li" or (tag == "dt" and "ltx_item" in classes):
            self.out.append("\n\\item ")
        elif tag == "p":
            kind = "p"
        elif classes & LEAD_CLASSES and self.title is None:
            self.out.append("\\textbf{")
            kind = "font"
        self.stack.append((tag, kind))

    def handle_endtag(self, tag: str) -> None:
        if self.stopped:
            return
        while self.stack:
            open_tag, kind = self.stack.pop()
            if self.skip:
                self.skip -= 1
            elif kind == "title" and self.title is not None:
                command, words = self.title
                text = _NUMBERING.sub("", " ".join("".join(words).split()))
                tail = " " if command == "paragraph" else "\n"
                self.out.append(f"\n\n\\{command}{{{text}}}{tail}")
                self.title = None
            elif kind == "font":
                self.out.append("}")
            elif kind == "list":
                self.out.append("\n\\end{itemize}\n\n")
            elif kind == "p":
                self.out.append("\n\n")
            if open_tag == tag:
                break

    def handle_data(self, data: str) -> None:
        if self.stopped or self.skip:
            return
        if self.title is not None:
            self.title[1].append(data)
        else:
            self.out.append(_TEX_SPECIAL.sub(_escape, data).replace("\n", " "))


def latex_of_html(page: str) -> str:
    reader = LaTeXMLReader()
    reader.feed(page)
    body = re.sub(r"\n{3,}", "\n\n", "".join(reader.out))
    # Text before the first section is the page's chrome and title block.
    first = body.find("\\section{")
    return "\\begin{document}\n" + (body[first:] if first >= 0 else body) + "\n\\end{document}"


def source_of(item: str) -> tuple[str, str]:
    """(name, outline LaTeX) for an arXiv id, a saved LaTeXML page or a LaTeX root."""
    path = pathlib.Path(item)
    if path.suffix == ".tex":
        return path.parent.name if path.name == "main.tex" else path.stem, cohesion_check.expand(
            path
        )
    if path.suffix in (".html", ".htm"):
        return path.stem, latex_of_html(path.read_text(encoding="utf-8", errors="replace"))
    if not ARXIV_ID.match(item):
        raise SystemExit(f"not an arXiv id, .html or .tex: {item}")
    import polite_http

    page = polite_http.fetch(f"https://arxiv.org/html/{item}", tool=TOOL)
    return item, latex_of_html(page.decode("utf-8", errors="replace"))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("sources", nargs="+", help="arXiv ids, saved LaTeXML pages or .tex roots")
    args = ap.parse_args()
    for item in args.sources:
        name, source = source_of(item)
        found = cohesion_check.profile(cohesion_check.body_sections(source))
        values = [f"{getattr(found, m):.3f}" for m in cohesion_check.MEASURES]
        print(",".join([name, str(found.sections), *values]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
