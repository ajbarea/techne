"""The cohesion check: sections that read as lists of statements, and a document whose profile
sits outside every accepted paper's.

The seeded case is the shape of a Registered Report section the MSR 2027 chairs desk-rejected as
"lists of statements without context": a two-sentence opening over six run-in heads, each a run
of statements with no reason given. The text here is invented; the shape is the one rejected.
"""

from __future__ import annotations

import csv
import pathlib

import pytest

REVIEW, WARN, INFO = "REVIEW", "WARN", "INFO"

PREAMBLE = r"""\documentclass{article}
\newcommand{\head}[1]{\textit{#1:}}
\newcommand{\pilot}[1]{\textit{Pilot:} #1}
\begin{document}
"""

LIST_SHAPED = r"""
\section{Calibration Checks}
These checks run before the main comparison is read. Check~1 is only reported; any other
removes the station it fails on.

\head{1) Drift battery}
Two methods will compare the new readings against a reference window from the same stations.
The reference window is 2023-08 to 2024-01. The first method runs on the raw signal.
\pilot{the gap was 0.04 at 12 stations.}

\head{2) Positive control}
Each station's own model must beat the base model on that station's data, on $s$, the lower
bound of its 95\% interval above 0.

\head{3) Manipulation check}
Training loss must decrease and weights must differ from initialization, for every model.
\pilot{loss fell from 0.85 to 0.30 in 20 steps.}

\head{4) Leakage check}
The residual near-duplicate rate between train and test must lie below 2\% at Jaccard 0.7.
\pilot{train into dev is 0.0\% at 0.8 and 0.97\% at 0.7.} The same threshold applies to each
half's window.

\head{5) Planted signal}
On each station's development window, one run with a planted offset must pass on $s$. It must
pass on each of the first 10 splits, each projected to pass at 0.95 or more.

\head{6) Non-degeneracy}
Exact match must lie strictly between 0 and 1 in every condition of every run.
"""

REWRITTEN = r"""
\section{Calibration Checks}
Before the main comparison is read, six checks test the apparatus rather than the hypotheses,
so that neither a null nor a positive result can come from a broken pipeline. Each guards one
way the study could fail unseen: drift in the sensors (check~1), training that did not work
(checks 2 and 3), overlap between train and test (check 4), a measure blind to the signal
(check 5), and degenerate output (check 6). Check~1 is only reported, because no method can
rule drift out; any other failure removes the station it fails on.

\head{1) Drift battery}
Because the sensors' history is not published, drift can only be bounded, so two methods will
compare the new readings against a reference window from the same stations.

\head{2) Positive control}
A model that cannot learn its own station cannot show whether that learning transfers, so each
station's own model must beat the base model on that station's data, on $s$.

\head{3) Manipulation check}
To confirm that every model was trained, training loss must decrease and weights must differ
from initialization.

\head{4) Leakage check}
A test reading that nearly duplicates a training reading would reward memorization, so the
residual near-duplicate rate between train and test must lie below 2\%.

\head{5) Planted signal}
This check asks whether $s$ can see a planted offset at all, since a null means nothing if it
cannot.

\head{6) Non-degeneracy}
The measures are read only on models that vary their output, so exact match must lie strictly
between 0 and 1 in every condition of every run.
"""


def doc(*sections: str) -> str:
    return PREAMBLE + "\n".join(sections) + "\n\\end{document}\n"


def kinds(found) -> set[str]:
    return {f.kind for f in found}


def section(cc, source: str, title: str):
    return next(s for s in cc.body_sections(source) if s.title == title)


# ------------------------------------------------------------------ the seeded section --


def test_section_vi_shape_is_flagged(cc):
    found = cc.check_section(section(cc, doc(LIST_SHAPED), "Calibration Checks"))
    assert kinds(found) == {"no-opening", "bare-run"}
    run = next(f for f in found if f.kind == "bare-run")
    assert "6 headed blocks" in run.message
    assert "0 saying why" in run.message


def test_the_rewritten_section_passes(cc):
    assert cc.check_section(section(cc, doc(REWRITTEN), "Calibration Checks")) == []


# --------------------------------------------------------------------- parsing the source --


def test_a_heading_macro_is_a_font_command_around_its_argument(cc):
    source = PREAMBLE + r"\newcommand{\retracted}[1]{\emph{#1}}" + "\n"
    assert cc.heading_macros(source) == {
        "head": r"\textit{#1:}",
        "pilot": r"\textit{Pilot:} #1",
        "retracted": r"\emph{#1}",
    }


def test_run_in_heads_and_paragraph_heads_open_blocks(cc):
    text = doc("\\section{S}\nOpening.\n\n\\paragraph{One} Text.\n\n\\head{Two} Text.\n\nMore.\n")
    blocks = section(cc, text, "S").blocks
    assert [(b.kind, b.heading) for b in blocks] == [
        ("prose", ""),
        ("head", "One"),
        ("head", "Two:"),
    ]
    assert blocks[2].paragraphs == ["Text.", "More."]


def test_subsections_are_parts(cc):
    text = doc("\\section{S}\n\\subsection{A}\nText.\n\\subsection{B}\nText.\n")
    assert [b.kind for b in section(cc, text, "S").blocks] == ["sub", "sub"]


def test_comments_are_dropped_and_escaped_percent_kept(cc):
    text = doc("\\section{S}\nKept 5\\% here. % dropped words\n")
    assert section(cc, text, "S").blocks[0].paragraphs == ["Kept 5% here."]


def test_the_body_ends_at_the_bibliography_and_the_appendix(cc):
    for end in ("\\bibliography{refs}", "\\appendix", "\\begin{thebibliography}{9}"):
        text = doc("\\section{A}\nText.\n" + end + "\n\\section{B}\nText.\n")
        assert [s.title for s in cc.body_sections(text)] == ["A"], end


def test_floats_and_display_math_are_not_prose(cc):
    text = doc(
        "\\section{S}\nBefore.\n\\begin{table}\\head{T} Caption words.\\end{table}\n"
        "\\begin{equation}x=1\\end{equation}\nAfter.\n"
    )
    assert [b.kind for b in section(cc, text, "S").blocks] == ["prose"]


def test_citations_refs_and_math_become_placeholders(cc):
    assert (
        cc.plain(r"See~\cite{a,b} and Sec.~\ref{x}, with $s>0$.") == "See [1] and Sec. 1, with X."
    )


def test_abbreviations_do_not_end_sentences(cc):
    assert len(cc.sentences("We use e.g. a probe, as in Fig. 2. It works.")) == 2


# ---------------------------------------------------------------------------- no-opening --


def heads(n: int, body: str = "Text here.") -> str:
    return "".join(f"\\head{{H{i}}} {body}\n\n" for i in range(n))


def opening(sentences: int, words: int) -> str:
    per = words // sentences
    return " ".join("Word " + " ".join(["word"] * (per - 2)) + " end." for _ in range(sentences))


@pytest.mark.parametrize(
    ("n_sent", "n_words", "flagged"),
    [(1, 60, True), (2, 38, True), (2, 40, False), (3, 60, False)],
)
def test_an_opening_needs_two_sentences_and_forty_words(cc, n_sent, n_words, flagged):
    text = doc("\\section{S}\n" + opening(n_sent, n_words) + "\n\n" + heads(2, "Because x."))
    assert ("no-opening" in kinds(cc.check_section(section(cc, text, "S")))) is flagged


def test_one_part_needs_no_opening(cc):
    text = doc("\\section{S}\n" + heads(1))
    assert cc.check_section(section(cc, text, "S")) == []


# ------------------------------------------------------------------------------ bare-run --


def opened(body: str) -> str:
    return doc("\\section{S}\n" + opening(2, 40) + "\n\n" + body)


def test_two_bare_blocks_are_not_a_run(cc):
    assert cc.check_section(section(cc, opened(heads(2)), "S")) == []


def test_three_bare_blocks_are_a_run(cc):
    assert kinds(cc.check_section(section(cc, opened(heads(3)), "S"))) == {"bare-run"}


def test_a_subsection_with_its_own_reason_counts_in_the_run(cc):
    body = "\\subsection{A}\nThis is needed because x.\n" + heads(2) + heads(1, "So it holds.")
    assert cc.check_section(section(cc, opened(body), "S")) == []


@pytest.mark.parametrize(("reasons", "flagged"), [(1, True), (2, False)])
def test_half_the_blocks_giving_a_reason_is_enough(cc, reasons, flagged):
    body = heads(reasons, "This is needed because x.") + heads(4 - reasons)
    assert ("bare-run" in kinds(cc.check_section(section(cc, opened(body), "S")))) is flagged


def test_a_reason_later_in_the_block_does_not_count(cc):
    body = heads(3, "It runs first. This is needed because x.")
    assert kinds(cc.check_section(section(cc, opened(body), "S"))) == {"bare-run"}


@pytest.mark.parametrize(
    "first",
    [
        "Because x, it runs.",
        "It runs, so the rest holds.",
        "To confirm x, it runs.",
        "It asks whether x holds.",
        "It runs since x.",
    ],
)
def test_each_reason_form_counts(cc, first):
    assert cc.check_section(section(cc, opened(heads(3, first)), "S")) == []


def test_short_list_items_are_a_list_not_blocks(cc):
    items = "".join(f"\\item Item {i}.\n" for i in range(5))
    text = doc("\\section{S}\n\\begin{itemize}\n" + items + "\\end{itemize}\n")
    assert cc.check_section(section(cc, text, "S")) == []


def test_long_list_items_are_blocks(cc):
    long = " ".join(["word"] * 30) + "."
    items = "".join(f"\\item {long}\n" for _ in range(3))
    text = doc("\\section{S}\n\\begin{itemize}\n" + items + "\\end{itemize}\n")
    assert kinds(cc.check_section(section(cc, text, "S"))) == {"no-opening", "bare-run"}


# --------------------------------------------------------------------------- list-profile --

LIMITS = {"no_opening_share": 0.5, "block_share": 0.8, "numbers_per_sentence": 1.0}


def test_the_profile_measures_what_it_names(cc):
    text = doc(
        "\\section{A}\nOne 1 two 2 three.\n\n\\head{X} Four 4.\n\n\\head{Y} Five.\n",
        "\\section{B}\n" + opening(2, 40) + "\n",
    )
    found = cc.profile(cc.body_sections(text))
    assert found.sections == 2
    assert found.no_opening_share == 0.5
    assert found.block_share == 2 / 5
    assert found.numbers_per_sentence == 3 / 5


@pytest.mark.parametrize(
    ("values", "warned"),
    [
        ((0.6, 0.9, 0.5), True),
        ((0.6, 0.5, 1.5), True),
        ((0.6, 0.5, 0.5), False),
        ((0.5, 0.8, 1.0), False),
    ],
)
def test_two_measures_above_the_range_warn(cc, values, warned):
    found = cc.Profile(4, *values)
    assert (cc.profile_finding(found, LIMITS) is not None) is warned


def test_a_short_document_has_no_profile(cc):
    assert cc.profile_finding(cc.Profile(3, 1.0, 1.0, 9.0), LIMITS) is None


def test_the_list_shaped_document_warns_against_the_shipped_range(cc):
    sections = [LIST_SHAPED.replace("Calibration Checks", f"Part {i}") for i in range(4)]
    found = cc.check(doc(*sections))
    assert "list-profile" in kinds(found)


def test_the_rewritten_document_does_not_warn(cc):
    sections = [REWRITTEN.replace("Calibration Checks", f"Part {i}") for i in range(4)]
    assert cc.check(doc(*sections)) == []


# ----------------------------------------------------------------------- the calibration --


def rows(cc) -> list[dict[str, str]]:
    with cc.CALIBRATION.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(line for line in handle if not line.startswith("#")))


def test_the_range_is_the_largest_accepted_value(cc):
    data = rows(cc)
    assert len(data) >= 15
    limits = cc.envelope()
    for measure in cc.MEASURES:
        assert limits[measure] == max(float(r[measure]) for r in data)


def test_no_accepted_paper_warns_against_the_others(cc):
    """Leave one out: each accepted paper, judged against the range of the rest, passes."""
    data = rows(cc)
    for i, row in enumerate(data):
        rest = data[:i] + data[i + 1 :]
        limits = {m: max(float(r[m]) for r in rest) for m in cc.MEASURES}
        found = cc.Profile(int(row["sections"]), *(float(row[m]) for m in cc.MEASURES))
        assert cc.profile_finding(found, limits) is None, row["source"]


def test_a_missing_calibration_file_is_an_error(cc, tmp_path):
    with pytest.raises(OSError):
        cc.envelope(tmp_path / "absent.csv")
    empty = tmp_path / "empty.csv"
    empty.write_text("# only a comment\nsource,sections,no_opening_share\n")
    with pytest.raises(ValueError):
        cc.envelope(empty)


def test_calibrate_reads_a_latexml_page(cal, cc):
    page = """<html><body><nav>Skip to content</nav>
    <section class="ltx_section"><h2 class="ltx_title ltx_title_section">2 Method</h2>
    <div class="ltx_para"><p class="ltx_p">We open the section. It has <math>x</math> two.</p></div>
    <section class="ltx_paragraph"><h4 class="ltx_title ltx_title_paragraph">Step one.</h4>
    <p class="ltx_p">Text of step one.</p></section>
    <ul class="ltx_itemize"><li class="ltx_item">An item.</li></ul>
    <figure class="ltx_figure"><figcaption>A caption.</figcaption></figure>
    </section>
    <section class="ltx_bibliography"><h2 class="ltx_title">References</h2></section>
    </body></html>"""
    source = cal.latex_of_html(page)
    sections = cc.body_sections(source)
    assert [s.title for s in sections] == ["Method"]
    blocks = sections[0].blocks
    assert [(b.kind, b.heading) for b in blocks] == [
        ("prose", ""),
        ("head", "Step one."),
        ("item", ""),
    ]
    assert blocks[0].paragraphs == ["We open the section. It has X two."]
    assert "caption" not in source and "Skip" not in source


# --------------------------------------------------------------------------- gate wiring --


def test_latex_reports_sections_for_review_and_the_profile_as_a_warning(lx, monkeypatch, gates):
    assert lx.cohesion_check is not None, "latex.py cannot import _shared/cohesion_check.py"
    hits = [
        lx.cohesion_check.Finding("bare-run", "S", "6 blocks", "H1"),
        lx.cohesion_check.Finding("list-profile", "(whole document)", "3 of 3", "csv"),
    ]
    monkeypatch.setattr(lx.cohesion_check, "check_file", lambda _tex: hits)
    found = lx.cohesion_findings(pathlib.Path("main.tex"))
    assert gates(found) == {(REVIEW, "cohesion"), (WARN, "cohesion")}
    assert next(f for f in found if f.severity == WARN).message.startswith("list-profile")


def test_a_cohesion_warning_is_named_but_does_not_fail_the_build(lx):
    found = [lx.Finding(WARN, "cohesion", "list-profile"), lx.Finding(REVIEW, "cohesion", "x")]
    code, line = lx.verdict(found, pathlib.Path("d.pdf"), pathlib.Path("d.log"))
    assert code == 0
    assert "1 warning(s)" in line
    assert "1 item(s) to confirm by eye" in line


def test_a_missing_or_failing_cohesion_check_is_reported_not_fatal(lx, monkeypatch, gates):
    def broken(_tex):
        raise ValueError("bad calibration")

    monkeypatch.setattr(lx.cohesion_check, "check_file", broken)
    assert gates(lx.cohesion_findings(pathlib.Path("main.tex"))) == {(INFO, "cohesion")}
    monkeypatch.setattr(lx, "cohesion_check", None)
    assert gates(lx.cohesion_findings(pathlib.Path("main.tex"))) == {(INFO, "cohesion")}


# ------------------------------------------------------- exact output (mutation-checked) --


@pytest.mark.parametrize(
    ("tex", "words"),
    [
        (r"a---b and c--d", "a - b and c - d"),
        (r"\href{http://x.y}{the site} and \url{http://x.y}.", "the site and ."),
        (r"\label{s} Kept\footnote{dropped} \vspace{2pt}here.", "Kept here."),
        (r"\Cref{x} and \eqref{y}", "1 and 1"),
        (r"\citet[p.~2]{a} and \citep{b}", "[1] and [1]"),
        (r"inline \(a" + "\n" + r"b\) math", "inline X math"),
        (r"R\&D, 5\%, a\_b, x~y", "R&D, 5%, a_b, x y"),
        (r"``quoted''", '"quoted"'),
        (r"\Foo[opt]{word} \textbf[x]{\emph[y]{deep}}", "word deep"),
        (r"\Huge big \@ dot\,gap", "big dot gap"),
        (r"{\bf bold} {plain}", "bold plain"),
        (r"\looseness=-1 Tight.", "Tight."),
    ],
)
def test_plain_reduces_markup_to_words(cc, tex, words):
    assert cc.plain(tex) == words


def test_sentences_keep_abbreviation_dots(cc):
    text = "We use e.g. a probe (i.e. one), as in Fig. 2 and Sec. 3. It works. Done!"
    assert cc.sentences(text) == [
        "We use e.g. a probe (i.e. one), as in Fig. 2 and Sec. 3.",
        "It works.",
        "Done!",
    ]


def test_sentences_drop_pieces_with_no_word(cc):
    assert cc.sentences("It ends. 2. Then more.") == ["It ends.", "Then more."]


def test_expand_reads_the_source_as_latex_does(cc, tmp_path):
    """Inputs resolve from the root's folder, as LaTeX resolves them, braces or not; hidden
    blocks and comments are dropped, and a `\\\\%` line break still ends the line's text."""
    (tmp_path / "sections").mkdir()
    (tmp_path / "main.tex").write_text(
        "Before\\input{sections/a}\nAfter % gone\n\\input sections/c\n"
        "\\iffalse\n\\paragraph{Hidden} words\n\\fi\nShown \\\\% note\n"
    )
    (tmp_path / "sections" / "a.tex").write_text("A % gone too\n\\input{sections/b}\n")
    (tmp_path / "sections" / "b.tex").write_text("Nested B\n")
    (tmp_path / "sections" / "c.tex").write_text("Braceless C\n")
    assert cc.expand(tmp_path / "main.tex") == (
        "BeforeA \nNested B\n\nAfter \nBraceless C\n\n\nShown \\\\"
    )


def test_expand_reads_a_bom_and_replaces_bad_bytes(cc, tmp_path):
    (tmp_path / "main.tex").write_bytes(b"\xef\xbb\xbf\\section{Caf\xc3\xa9}\nBad \xff byte.\n")
    assert cc.expand(tmp_path / "main.tex") == "\\section{Café}\nBad \ufffd byte."


def test_short_marks_only_a_cut(cc):
    assert cc._short("a b c d e f g h") == "a b c d e f g h"
    assert cc._short("a b c d e f g h i") == "a b c d e f g h ..."
    assert cc._short("a b c d e", 4) == "a b c d ..."


def test_expand_of_an_unreadable_path_raises(cc, tmp_path):
    with pytest.raises(OSError):
        cc.expand(tmp_path / "absent.tex")
    with pytest.raises(OSError):
        cc.expand(tmp_path)


def test_body_starts_after_begin_document_and_drops_floats_and_math(cc):
    source = (
        "\\usepackage{x}\n\\begin{document}\nBefore \\[a\nb\\] after $$c\nd$$ end.\n"
        "\\begin{figure}\nCaption\n\nwords.\n\\end{figure}Next \\begin{align}\nx\n\\end{align} on."
        "\n\\begin{verbatim}\\begin{document}\\end{verbatim}\n"
    )
    assert cc.body(source) == "\nBefore  X  after  X  end.\n\n\nNext  X  on.\n"


def test_body_of_a_fragment_is_the_whole_text(cc):
    assert cc.body("\\section{A}\nText.") == "\\section{A}\nText."


def structure(cc, source: str):
    return [(s.title, [tuple(b) for b in s.blocks]) for s in cc.parse(source)]


def test_parse_keeps_text_before_the_first_section_and_empty_sections(cc):
    source = "Lead words.\n\\section{Empty}\n\\section{{Nested} Title}Tail words.\n"
    assert structure(cc, source) == [
        ("(before the first section)", [("prose", "", ["Lead words."])]),
        ("Empty", []),
        ("Nested Title", [("prose", "", ["Tail words."])]),
    ]
    assert [s.title for s in cc.body_sections(source)] == ["Empty", "Nested Title"]


def test_parse_reads_run_in_heads_after_spacing_commands(cc):
    source = (
        PREAMBLE + "\\section{S}\n\\noindent\\smallskip \\head{One \\textbf{bold}} First.\n\n"
        "\\medskip\\head{Two}Second.\n\n\\retract{Three} not a head.\n\\end{document}"
    )
    assert structure(cc, source) == [
        (
            "S",
            [
                ("head", "One bold:", ["First."]),
                ("head", "Two:", ["Second.", "Three not a head."]),
            ],
        )
    ]


def test_parse_nested_lists_belong_to_their_outer_item(cc):
    source = (
        "\\section{S}\nIntro.\n\\begin{itemize}\n\\item[a)] One\n\\begin{enumerate}\n"
        "\\item inner A\n\\item inner B\n\\end{enumerate}\nstill one\n\\item Two\n\n"
        "two more\n\\end{itemize}\nAfter.\n\n\\head{H} not a head here.\n"
        "\\end{itemize}\nStray end.\n\\section{T}\nT text.\n"
    )
    assert structure(cc, source) == [
        (
            "S",
            [
                ("prose", "", ["Intro."]),
                ("item", "", ["One", "inner A", "inner B", "still one"]),
                ("item", "", ["Two", "two more"]),
                ("prose", "", ["After.", "H not a head here."]),
                ("prose", "", ["Stray end."]),
            ],
        ),
        ("T", [("prose", "", ["T text."])]),
    ]


def test_parse_paragraph_and_subsection_heads(cc):
    source = (
        "\\section{S}\n\\subsection*[short]{Sub}Text.\n\\paragraph{Para.} More.\n"
        "\\subparagraph{Deep} Most.\n"
    )
    assert structure(cc, source) == [
        (
            "S",
            [
                ("sub", "Sub", ["Text."]),
                ("head", "Para.", ["More."]),
                ("head", "Deep", ["Most."]),
            ],
        )
    ]


def test_braced_skips_escaped_braces_and_line_breaks(cc):
    assert cc._braced(r"a \{ b \} c} d", 0) == 12
    assert cc._braced(r"x \\} y", 0) == 5
    assert cc._braced(r"a \{ b} c}", 0) == 7
    assert cc._braced("{a} b}", 0) == 6
    assert cc._braced("{a} b", 0) == 5


def bare(n: int) -> str:
    return "".join(f"\\head{{Head number {i} here now}} Text {i}.\n\n" for i in range(n))


def test_no_opening_and_bare_run_findings_read_exactly(cc):
    text = doc("\\section{S}\nOne two three four five six seven eight nine.\n\n" + bare(5))
    assert cc.check_section(section(cc, text, "S")) == [
        cc.Finding(
            "no-opening",
            "S",
            "5 parts under an opening of 1 sentence(s), 9 words; open with what the section is "
            "for and how its parts connect",
            "One two three four five six seven eight ...",
        ),
        cc.Finding(
            "bare-run",
            "S",
            "5 headed blocks in a row, 0 saying why in their first sentence; give each its reason "
            "before what it does",
            "Head number 0 here ..., Head number 1 here ..., Head number 2 here ..., "
            "Head number 3 here ...",
        ),
    ]


def test_an_opening_of_two_paragraphs_is_read_as_one(cc):
    text = doc("\\section{S}\nShort one.\n\nShort two.\n\n" + bare(2))
    (found,) = cc.check_section(section(cc, text, "S"))
    assert found.message.startswith("2 parts under an opening of 2 sentence(s), 4 words;")
    assert found.where == "Short one. Short two."


def test_no_opening_prose_is_named(cc):
    text = doc("\\section{S}\n\\subsection{A}\nText.\n\\subsection{B}\nText.\n")
    assert cc.check_section(section(cc, text, "S")) == [
        cc.Finding(
            "no-opening",
            "S",
            "2 parts under an opening of 0 sentence(s), 0 words; open with what the section is "
            "for and how its parts connect",
            "(no opening prose)",
        )
    ]


def test_a_bare_run_of_list_items_is_named_by_its_first_words(cc):
    long = " ".join(["word"] * 30) + "."
    items = "".join(f"\\item Item {i} {long}\n" for i in range(3))
    text = opened("\\begin{itemize}\n" + items + "\\end{itemize}\n")
    (found,) = cc.check_section(section(cc, text, "S"))
    assert found.where == "Item 0 word word ..., Item 1 word word ..., Item 2 word word ..."


def test_prose_between_blocks_ends_a_run_and_a_short_item_does_not(cc):
    short = "\\begin{itemize}\n\\item short\n\\end{itemize}\n"
    split = opened(bare(2) + short + "Prose closes the run.\n\n" + bare(2))
    assert cc.check_section(section(cc, split, "S")) == []
    long_item = "\\begin{itemize}\n\\item " + " ".join(["word"] * 30) + "\n\\item short\n"
    joined = opened(bare(1) + long_item + "\\end{itemize}\n" + bare(1))
    assert [f.kind for f in cc.check_section(section(cc, joined, "S"))] == ["bare-run"]


def test_the_profile_of_nothing_is_zero(cc):
    assert cc.profile([]) == cc.Profile(0, 0.0, 0.0, 0.0)
    empty = cc.body_sections(doc("\\section{A}\n\\section{B}\n"))
    assert cc.profile(empty) == cc.Profile(2, 0.0, 0.0, 0.0)


def test_display_math_counts_as_a_symbol(cc):
    found = cc.profile(cc.body_sections(doc("\\section{A}\nSee \\[x\\] here.\n")))
    assert found.numbers_per_sentence == 1.0


def test_the_list_profile_finding_reads_exactly(cc):
    found = cc.profile_finding(cc.Profile(4, 0.75, 0.9, 0.5), LIMITS)
    assert found == cc.Finding(
        "list-profile",
        "(whole document)",
        "2 of 3 measures above every accepted paper's (no_opening_share 0.75 > 0.50, "
        "block_share 0.90 > 0.80); the document reads as lists of statements",
        "cohesion-calibration.csv",
    )


def test_check_uses_given_limits_over_the_shipped_range(cc, tmp_path):
    source = doc(*[REWRITTEN.replace("Calibration Checks", f"Part {i}") for i in range(4)])
    tight = dict.fromkeys(cc.MEASURES, -1.0)
    assert [f.kind for f in cc.check(source, tight)] == ["list-profile"]
    (tmp_path / "main.tex").write_text(source)
    assert [f.kind for f in cc.check_file(tmp_path / "main.tex", tight)] == ["list-profile"]
    assert cc.check_file(tmp_path / "main.tex") == []


def test_an_empty_calibration_file_names_itself(cc, tmp_path):
    empty = tmp_path / "empty.csv"
    empty.write_text("source,sections\n")
    with pytest.raises(ValueError, match=r"^no rows in .*empty\.csv$"):
        cc.envelope(empty)


def run_main(cc, monkeypatch, capsys, *argv: str) -> tuple[int, str]:
    monkeypatch.setattr("sys.argv", ["cohesion_check.py", *argv])
    code = cc.main()
    return code, capsys.readouterr().out


def test_main_prints_each_finding(cc, monkeypatch, capsys, tmp_path):
    (tmp_path / "main.tex").write_text(doc("\\section{S}\n" + bare(3)))
    code, out = run_main(cc, monkeypatch, capsys, str(tmp_path / "main.tex"))
    assert code == 0
    assert out.splitlines() == [
        "no-opening     [S] 3 parts under an opening of 0 sentence(s), 0 words; open with what "
        "the section is for and how its parts connect  ((no opening prose))",
        "bare-run       [S] 3 headed blocks in a row, 0 saying why in their first sentence; give "
        "each its reason before what it does  (Head number 0 here ..., Head number 1 here ..., "
        "Head number 2 here ...)",
    ]


def test_main_says_so_when_clean(cc, monkeypatch, capsys, tmp_path):
    (tmp_path / "main.tex").write_text(doc(REWRITTEN))
    assert run_main(cc, monkeypatch, capsys, str(tmp_path / "main.tex")) == (
        0,
        "no cohesion findings\n",
    )


def test_main_profile_prints_a_csv_row(cc, monkeypatch, capsys, tmp_path):
    (tmp_path / "paper.tex").write_text(
        doc("\\section{A}\nOne 1 two 2 three.\n\n\\head{X} Four 4.\n\n\\head{Y} Five.\n")
    )
    code, out = run_main(cc, monkeypatch, capsys, "--profile", str(tmp_path / "paper.tex"))
    assert (code, out) == (0, "paper,1,1.000,0.667,1.000\n")


def test_main_help_names_its_arguments(cc, monkeypatch, capsys):
    with pytest.raises(SystemExit):
        run_main(cc, monkeypatch, capsys, "--help")
    out = " ".join(capsys.readouterr().out.split())
    assert " [-h] [--profile] path " in out
    assert "Flag a LaTeX document that reads as lists of statements instead of connected" in out
    assert "path the root .tex of a document" in out
    assert (
        "--profile print a cohesion-calibration.csv row: name, sections, the three measures" in out
    )


DRAFT = r"""\documentclass{article}
\newcommand{\head}[1]{\textit{#1:}}
\newcommand{\sys}[1]{\textsc{#1}}
\begin{document}
\section{Method}
We open the section with two sentences. They say what follows.

\textbf{Context.} The study reads 12 projects.

\textit{Data}: Each project has 3 splits.

\head{Step one} It runs first. \[x = 1\] It ends.

\emph{A long italic opening that runs well past eight words} is prose.

\textbf{No stop} is prose too, and so is a \textbf{bold word.} mid-sentence.

\sys{Pharos} is a testbed.

\vspace{2pt}\noindent{\bf Speed.} It is fast.

\begin{itemize}
\item \textbf{Listed:} an item keeps its lead.
\end{itemize}
\end{document}
"""

LATEXML = """<html><body><section class="ltx_section">
<h2 class="ltx_title ltx_title_section">1 Method</h2>
<div class="ltx_para"><p class="ltx_p">We open the section with two sentences. They say what
follows.</p></div>
<div class="ltx_para"><p class="ltx_p"><span class="ltx_text ltx_font_bold">Context.</span> The
study reads 12 projects.</p></div>
<div class="ltx_para"><p class="ltx_p"><span class="ltx_text ltx_font_italic">Data</span>: Each
project has 3 splits.</p></div>
<div class="ltx_para"><p class="ltx_p"><span class="ltx_text ltx_font_italic">Step one:</span> It
runs first.</p>
<table class="ltx_equation ltx_eqn_table"><tr><td><math>x=1</math></td></tr></table>
<p class="ltx_p">It ends.</p></div>
<div class="ltx_para"><p class="ltx_p"><em class="ltx_emph ltx_font_italic">A long italic
opening that runs well past eight words</em> is prose.</p></div>
<div class="ltx_para"><p class="ltx_p"><span class="ltx_text ltx_font_bold">No stop</span> is
prose too, and so is a <span class="ltx_text ltx_font_bold">bold word.</span>
mid-sentence.</p></div>
<div class="ltx_para"><p class="ltx_p"><span class="ltx_text ltx_font_smallcaps">Pharos</span> is
a testbed.</p></div>
<div class="ltx_para"><p class="ltx_p"><span class="ltx_text ltx_font_bold">Speed.</span> It is
fast.</p></div>
<ul class="ltx_itemize"><li class="ltx_item"><div class="ltx_para"><p class="ltx_p"><span
class="ltx_text ltx_font_bold">Listed:</span> an item keeps its lead.</p></div></li></ul>
</section></body></html>"""

SAME_BLOCKS = [
    ("prose", ""),
    ("head", "Context."),
    ("head", "Data:"),
    ("head", "Step one:"),
    ("head", "Speed."),
    ("item", ""),
]


def test_a_draft_and_its_latexml_page_are_read_alike(cal, cc):
    """The calibration measures accepted papers from LaTeXML; the check measures drafts from
    source. The same paper must give the same blocks and profile both ways: a lead inside a
    list item, a font macro with no stop, and bold mid-sentence are not heads on either side."""
    from_tex = cc.body_sections(DRAFT)
    from_html = cc.body_sections(cal.latex_of_html(LATEXML))
    for sections in (from_tex, from_html):
        assert [(b.kind, b.heading) for b in sections[0].blocks] == SAME_BLOCKS
    assert cc.profile(from_tex) == cc.profile(from_html)


def test_page_text_cannot_open_math_or_hide_a_line(cal, cc):
    page = (
        '<section class="ltx_section"><h2 class="ltx_title ltx_title_section">1 A</h2>'
        '<p class="ltx_p">Costs $5 and 10% {more} of a_b &amp; c#.</p></section>'
    )
    (section_a,) = cc.body_sections(cal.latex_of_html(page))
    assert section_a.blocks[0].paragraphs == ["Costs 5 and 10% more of a_b & c ."]


@pytest.mark.parametrize(
    ("lead", "rest", "head"),
    [
        ("Context.", " The study", ("Context.", " The study")),
        ("Data", ": Each", ("Data:", " Each")),
        ("Data", " . Each", ("Data.", " Each")),
        ("No stop", " is prose", None),
        (
            "one two three four five six seven eight.",
            "",
            ("one two three four five six seven eight.", ""),
        ),
        ("one two three four five six seven eight nine.", "", None),
        ("  ", ".", None),
    ],
)
def test_a_lead_in_is_short_and_ends_in_a_stop(cc, lead, rest, head):
    assert cc.lead_in(lead, rest) == head


@pytest.mark.parametrize("name", ["absent.tex", ".", "notes.md"])
def test_main_refuses_a_path_that_is_not_a_tex_file(cc, monkeypatch, capsys, tmp_path, name):
    target = tmp_path / name
    if name == "notes.md":
        target.write_text("\\section{A}\nText.\n")
    monkeypatch.setattr("sys.argv", ["cohesion_check.py", str(target)])
    assert cc.main() == 2
    assert capsys.readouterr().err == f"cohesion_check: no .tex file at {target}\n"


def test_appendixname_does_not_end_the_body(cc):
    text = doc("\\section{A}\nSee \\appendixname{} B.\n\\section{B}\nText.\n")
    assert [s.title for s in cc.body_sections(text)] == ["A", "B"]


def test_main_refuses_a_tex_file_it_cannot_read(cc, monkeypatch, capsys, tmp_path):
    target = tmp_path / "locked.tex"
    target.write_text("x")
    monkeypatch.setattr(
        cc.length_budget,
        "printed_source",
        lambda _p: (_ for _ in ()).throw(PermissionError("denied")),
    )
    monkeypatch.setattr("sys.argv", ["cohesion_check.py", str(target)])
    assert cc.main() == 2
    assert capsys.readouterr().err == f"cohesion_check: cannot read {target}: denied\n"


def test_a_document_with_no_section_read_says_so(cc, monkeypatch, capsys, tmp_path):
    (tmp_path / "main.tex").write_text(doc("\\subimport{sections/}{intro}\n"))
    note = cc.Finding(
        "no-sections",
        "(whole document)",
        "no \\section read, so nothing was checked; \\import and \\subfile are not followed",
        "",
    )
    assert cc.check_file(tmp_path / "main.tex") == [note]
    monkeypatch.setattr("sys.argv", ["cohesion_check.py", str(tmp_path / "main.tex")])
    assert cc.main() == 0
    assert "no cohesion findings" not in capsys.readouterr().out


def test_latex_reports_an_empty_read_as_information(lx, monkeypatch, gates):
    note = lx.cohesion_check.Finding("no-sections", "(whole document)", "none read", "")
    monkeypatch.setattr(lx.cohesion_check, "check_file", lambda _tex: [note])
    assert gates(lx.cohesion_findings(pathlib.Path("main.tex"))) == {(INFO, "cohesion")}


def test_page_text_backslashes_start_no_command(cal, cc):
    page = (
        '<section class="ltx_section"><h2 class="ltx_title ltx_title_section">1 A</h2>'
        '<p class="ltx_p">Up 10\\% then \\item and more.</p></section>'
    )
    (section_a,) = cc.body_sections(cal.latex_of_html(page))
    assert [tuple(b) for b in section_a.blocks] == [("prose", "", ["Up 10% then item and more."])]


def test_a_heading_macro_may_open_with_spacing(cc):
    source = "\\newcommand{\\step}[1]{\\smallskip\\noindent\\textbf{#1.}}\n"
    assert cc.heading_macros(source) == {"step": r"\smallskip\noindent\textbf{#1.}"}
    text = doc("\\section{S}\n\\step{One} Text.\n").replace(PREAMBLE, PREAMBLE + source)
    assert [(b.kind, b.heading) for b in section(cc, text, "S").blocks] == [("head", "One.")]


def test_body_starts_at_the_first_begin_document(cc):
    source = "\\begin{document}\nSee \\verb|\\begin{document}| here.\n"
    assert cc.body(source) == "\nSee \\verb|\\begin{document}| here."


@pytest.mark.parametrize(
    ("text", "expanded"),
    [
        ("\\h{A} rest", "<A> rest"),
        ("\\h{A}\\h{B}", "<A><B>"),
        ("\\h{\\h{x}} then \\h{y}", "<<x>> then <y>"),
        ("\\hX{a} \\hs{b} \\h {c}", "\\hX{a} \\hs{b} <c>"),
    ],
)
def test_expand_macros_replaces_each_call_once(cc, text, expanded):
    assert cc.expand_macros(text, {"h": "<#1>"}) == expanded


def test_lead_in_reads_a_stop_before_trailing_space(cc):
    assert cc.lead_in("Context. ", " rest") == ("Context.", " rest")


def test_a_macro_that_calls_itself_stops(cc):
    assert cc.expand_macros("\\h{x}", {"h": "\\h{#1}"}) == "\\h{x}"


@pytest.mark.parametrize(
    "body",
    [
        r"\textit{#1:}",
        r"\smallskip\noindent\textbf{#1.}",
        r"\vspace{2pt}\noindent\textbf{#1.}",
        r"\noindent{\bf #1.}",
        r"\paragraph{#1}",
        r"\lead{#1}",
    ],
)
def test_a_heading_macro_is_read_as_its_expansion(cc, body):
    preamble = "\\newcommand{\\lead}[1]{\\textbf{#1.}}\n\\newcommand{\\h}[1]{" + body + "}\n"
    text = (
        preamble
        + "\\begin{document}\n\\section{S}\n"
        + "".join(f"\\h{{Step {i}}} Text {i}.\n\n" for i in range(3))
    )
    assert [b.kind for b in section(cc, text + "\\end{document}", "S").blocks] == ["head"] * 3


@pytest.mark.parametrize("body", [r"\textsc{#1}", r"\emph{#1}", r"\ensuremath{#1}"])
def test_a_wrapper_with_no_stop_is_not_a_heading(cc, body):
    text = (
        "\\newcommand{\\h}[1]{"
        + body
        + "}\n\\begin{document}\n\\section{S}\n"
        + "".join(f"\\h{{Pharos}} is {i}.\n\n" for i in range(3))
        + "\\end{document}"
    )
    assert [b.kind for b in section(cc, text, "S").blocks] == ["prose"]


def test_expand_macros_follows_nesting_past_one_call_per_pass(cc):
    text = " ".join(f"\\h{{\\h{{{i}}}}}" for i in range(cc.MACRO_PASSES + 1))
    expected = " ".join(f"<<{i}>>" for i in range(cc.MACRO_PASSES + 1))
    assert cc.expand_macros(text, {"h": "<#1>"}) == expected


@pytest.mark.parametrize(
    "definition",
    [
        "\\newcommand{\\h}[1]{\\textbf{#1.}}",
        "\\newcommand\\h[1]{\\textbf{#1.}}",
        "\\renewcommand*{\\h}[1]{\\textbf{#1.}}",
        "\\providecommand{\\h}[1]{\\textbf{#1.}}",
        "\\newcommand{\\h}[1]{%\n  \\textbf{#1.}%\n}",
        "\\def\\h#1{\\textbf{#1.}}",
        "\\NewDocumentCommand{\\h}{m}{\\textbf{#1.}}",
        "\\newcommand{\\other}[1]{\\emph{#1}}\\newcommand{\\h}[1]{\\textbf{#1.}}",
    ],
)
def test_each_way_of_defining_a_heading_macro_reads_like_the_head_written_out(cc, definition):
    calls = "".join(f"\\h{{Step {i}}} Text {i}.\n\n" for i in range(3))
    written = "".join(f"\\textbf{{Step {i}.}} Text {i}.\n\n" for i in range(3))
    by_macro = section(cc, definition + "\n\\begin{document}\n\\section{S}\n" + calls, "S")
    by_hand = section(cc, "\\begin{document}\n\\section{S}\n" + written, "S")
    assert by_macro == by_hand
    assert [b.kind for b in by_macro.blocks] == ["head"] * 3


def test_a_macro_that_wraps_a_float_is_dropped_with_it(cc):
    source = (
        "\\newcommand{\\fig}[1]{\\begin{figure}#1\\end{figure}}\n\\begin{document}\n"
        "\\section{S}\nBefore.\n\\fig{Caption words.}\nAfter.\n\\end{document}"
    )
    written = source.replace("\\fig{Caption words.}", "\\begin{figure}Caption words.\\end{figure}")
    assert section(cc, source, "S") == section(cc, written, "S")
    assert section(cc, source, "S").blocks[0].paragraphs == ["Before.", "After."]
