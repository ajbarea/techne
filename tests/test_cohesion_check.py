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
    assert cc.heading_macros(source) == {"head", "retracted"}


def test_run_in_heads_and_paragraph_heads_open_blocks(cc):
    text = doc("\\section{S}\nOpening.\n\n\\paragraph{One} Text.\n\n\\head{Two} Text.\n\nMore.\n")
    blocks = section(cc, text, "S").blocks
    assert [(b.kind, b.heading) for b in blocks] == [
        ("prose", ""),
        ("head", "One"),
        ("head", "Two"),
    ]
    assert blocks[2].paragraphs == ["Text.", "More."]


def test_subsections_are_parts(cc):
    text = doc("\\section{S}\n\\subsection{A}\nText.\n\\subsection{B}\nText.\n")
    assert [b.kind for b in section(cc, text, "S").blocks] == ["sub", "sub"]


def test_comments_are_dropped_and_escaped_percent_kept(cc):
    text = doc("\\section{S}\nKept 5\\% here. % dropped words\n")
    assert section(cc, text, "S").blocks[0].paragraphs == ["Kept 5% here."]


def test_inputs_are_inlined_and_a_cycle_is_cut(cc, tmp_path):
    (tmp_path / "main.tex").write_text(PREAMBLE + "\\input{part}\n\\end{document}\n")
    (tmp_path / "part.tex").write_text("\\section{From part}\nText.\n\\input{part}\n")
    titles = [s.title for s in cc.body_sections(cc.expand(tmp_path / "main.tex"))]
    assert titles == ["From part"]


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
