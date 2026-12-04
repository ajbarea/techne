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
# The fonts LaTeXML gives \textbf, \textit, \emph and \textsc: a paragraph opening with one is
# read by cohesion_check.lead_in, as the check reads \textbf{Lead.} in a draft.
LEAD_CLASSES = frozenset(("ltx_font_bold", "ltx_font_italic", "ltx_emph", "ltx_font_smallcaps"))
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
        # Lead-in state: a <p> with no text yet; the bold or italic run opening it; a run
        # that ended without its own `.` or `:`, waiting on the next text.
        self.fresh = False
        self.lead: list[str] | None = None
        self.held: str | None = None

    def _release(self) -> None:
        """Write a held lead as plain text: what followed it was not `.` or `:`."""
        if self.held is not None:
            self.out.append(self.held)
            self.held = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.stopped:
            return
        classes = set((dict(attrs).get("class") or "").split())
        if not self.skip:
            self._release()
            if self.fresh and self.lead is None and classes & LEAD_CLASSES:
                self.lead = []
                self.stack.append((tag, "lead"))
                self.fresh = False
                return
            if tag != "p":
                self.fresh = False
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
            self.fresh = True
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
            elif kind == "lead" and self.lead is not None:
                text = " ".join("".join(self.lead).split()).replace("%", "\\%")
                self.lead = None
                head = cohesion_check.lead_in(text, "")
                if head:
                    self.out.append(f"\n\n\\paragraph{{{head[0]}}} ")
                elif len(text.split()) <= cohesion_check.LEAD_MAX_WORDS and text:
                    self.held = text
                else:
                    self.out.append(text)
            elif kind == "list":
                self.out.append("\n\\end{itemize}\n\n")
            elif kind == "p":
                self._release()
                self.fresh = False
                self.out.append("\n\n")
            if open_tag == tag:
                break

    def handle_data(self, data: str) -> None:
        if self.stopped or self.skip:
            return
        if self.lead is not None:
            self.lead.append(data)
            return
        if self.held is not None:
            after = data.lstrip()
            if not after:
                return
            if after[0] in ".:":
                self.out.append(f"\n\n\\paragraph{{{self.held}{after[0]}}} ")
                data = after[1:]
            else:
                self._release()
        if data.strip():
            self.fresh = False
        if self.title is not None:
            self.title[1].append(data)
        else:
            self.out.append(data.replace("%", "\\%").replace("\n", " "))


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
