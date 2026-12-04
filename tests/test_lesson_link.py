"""The lessons loop: a decision, review or grade harvested beside a document names its lesson."""

from __future__ import annotations

import pathlib

import pytest

SLUGS = {"connected-paragraphs", "budget-before-drafting"}


def venue(section: str) -> str:
    return "# Venue: X\n\n## Format\n\nSix pages.\n\n" + section + "\n## Dates\n\nSoon.\n"


def blocks(found) -> list[str]:
    return [f.message for f in found if f.severity == "BLOCK"]


def test_a_harvested_decision_without_a_lesson_blocks(ll):
    found = ll.check_text(venue("## Stage 1 decision\n\nDesk-rejected.\n"), "VENUE.md", SLUGS)
    assert len(blocks(found)) == 1
    assert found[0].where == "VENUE.md:7"


@pytest.mark.parametrize(
    "line",
    [
        "Lesson: connected-paragraphs",
        "- Lesson: connected-paragraphs, budget-before-drafting",
        "**Lesson:** connected-paragraphs",
        "Lesson: none (the grade only restated the rubric)",
    ],
)
def test_a_named_lesson_or_a_reasoned_none_passes(ll, line):
    text = venue(f"## Stage 1 decision\n\nDesk-rejected.\n\n{line}\n")
    assert ll.check_text(text, "VENUE.md", SLUGS) == []


@pytest.mark.parametrize(
    "line",
    [
        "Lesson: no-such-lesson",
        "Lesson: connected-paragraphs, no-such-lesson",
        "Lesson: none",
        "Lesson: none (short)",
        "Lesson: ",
        "Lesson: Connected-Paragraphs",
    ],
)
def test_an_unknown_lesson_or_a_bare_none_blocks(ll, line):
    text = venue(f"## Reviews\n\nTwo reviews.\n\n{line}\n")
    assert len(blocks(ll.check_text(text, "VENUE.md", SLUGS))) == 1


@pytest.mark.parametrize(
    "title", ["Stage 1 decision", "Grader feedback", "Reviews", "Grade: 18/20", "Graded A6"]
)
def test_each_judgment_heading_is_harvested(ll, title):
    assert [t for t, _, _ in ll.harvested_sections(f"## {title}\n\ntext\n")] == [title]


@pytest.mark.parametrize(
    "title", ["What reviewers score", "Answered by the chairs", "Upgrades", "Dates"]
)
def test_other_headings_are_not_judgments(ll, title):
    assert ll.harvested_sections(f"## {title}\n\ntext\n") == []


def test_a_lesson_in_a_subsection_counts_and_one_after_the_section_does_not(ll):
    inside = "## Reviews\n\n### Reviewer 1\n\nLesson: connected-paragraphs\n"
    assert ll.check_text(inside, "VENUE.md", SLUGS) == []
    after = "## Reviews\n\nText.\n\n## Notes\n\nLesson: connected-paragraphs\n"
    assert len(blocks(ll.check_text(after, "VENUE.md", SLUGS))) == 1


def test_a_heading_inside_a_code_fence_is_not_a_section(ll):
    text = "## Notes\n\n```\n## Decision\n```\n"
    assert ll.harvested_sections(text) == []


def test_the_shipped_lessons_are_the_known_slugs(ll):
    slugs = ll.known_slugs()
    assert {"connected-paragraphs", "harvest-names-a-lesson", "budget-before-drafting"} <= slugs


def test_a_folder_without_harvest_files_reports_nothing(ll, tmp_path):
    assert ll.check_dir(tmp_path) == []


def test_feedback_md_is_read_beside_venue_md(ll, tmp_path):
    (tmp_path / "FEEDBACK.md").write_text("## Grader feedback\n\nCut it.\n")
    found = ll.check_dir(tmp_path)
    assert [f.where for f in found if f.severity == "BLOCK"] == ["FEEDBACK.md:1"]
    (tmp_path / "FEEDBACK.md").write_text(
        "## Grader feedback\n\nCut it.\n\nLesson: budget-before-drafting\n"
    )
    assert [f.severity for f in ll.check_dir(tmp_path)] == ["INFO"]


def test_latex_blocks_on_a_judgment_without_a_lesson(lx, tmp_path, gates):
    assert lx.lesson_link is not None, "latex.py cannot import _shared/lesson_link.py"
    (tmp_path / "VENUE.md").write_text("## Decision\n\nRejected.\n")
    found = lx.lesson_findings(tmp_path / "main.tex")
    assert gates(found) == {("BLOCK", "lessons")}
    code, _ = lx.verdict(found, pathlib.Path("d.pdf"), pathlib.Path("d.log"))
    assert code == 2


def test_a_missing_lesson_check_is_reported_not_fatal(lx, monkeypatch, gates):
    monkeypatch.setattr(lx, "lesson_link", None)
    assert gates(lx.lesson_findings(pathlib.Path("main.tex"))) == {("INFO", "lessons")}


# ------------------------------------------------------- exact output (mutation-checked) --


def test_the_missing_lesson_finding_names_the_heading_and_the_fix(ll):
    found = ll.check_text("## Decision\n\nRejected.\n", "VENUE.md", SLUGS)
    assert found == [
        ll.Finding(
            "BLOCK",
            "'Decision' records an outside judgment with no `Lesson:` line; name the lesson it "
            "taught (`/techne:lessons`), `Lesson: pending <slug> (owner/repo#N)` while it is in "
            "review, or `Lesson: none (why)`",
            "VENUE.md:1",
        )
    ]


@pytest.mark.parametrize(
    ("line", "named"),
    [
        ("Lesson: no-such-lesson, other", "no-such-lesson, other"),
        ("Lesson: ", "empty"),
        ("Lesson: none", "none"),
    ],
)
def test_the_unknown_lesson_finding_names_what_is_wrong(ll, line, named):
    found = ll.check_text(f"## Reviews\n\n{line}\n", "VENUE.md", SLUGS)
    value = line.removeprefix("Lesson:").strip()
    assert found == [
        ll.Finding(
            "BLOCK",
            f"'Reviews': `Lesson: {value}` names no lesson in _shared/lessons/ ({named}); a "
            "`pending` names its slug and owner/repo#N, and a `none` a reason of 10 or more "
            "characters",
            "VENUE.md:1",
        )
    ]


def test_every_harvested_section_and_every_lesson_line_is_checked(ll):
    text = (
        "## Decision\n\nRejected.\n\n## Reviews\n\nTwo.\n\n## Grade\n\n"
        "Lesson: none (the grade restated the rubric)\nLesson: no-such-lesson\n"
    )
    found = ll.check_text(text, "VENUE.md", SLUGS)
    assert [f.where for f in found] == ["VENUE.md:1", "VENUE.md:5", "VENUE.md:9"]


def test_a_lesson_line_before_the_heading_belongs_to_the_section_above(ll):
    text = "## Notes\n\nLesson: connected-paragraphs\n## Decision\nRejected.\n"
    assert [f.where for f in ll.check_text(text, "VENUE.md", SLUGS)] == ["VENUE.md:4"]


def test_a_lesson_on_the_line_under_the_heading_counts(ll):
    assert ll.check_text("## Decision\nLesson: connected-paragraphs\n", "V", SLUGS) == []


def test_headings_after_a_closed_fence_are_read(ll):
    text = "## Notes\n\n```\n## Decision\n```\n\n## Reviews\n\ntext\n\n~~~\n~~~\n## Grade\n"
    assert [t for t, _, _ in ll.harvested_sections(text)] == ["Reviews", "Grade"]


def test_a_section_runs_to_the_next_heading_of_its_level(ll):
    text = "## Reviews\nA\n### Reviewer 1\nB\n## Dates\nC\n"
    assert ll.harvested_sections(text) == [("Reviews", 1, ["A", "### Reviewer 1", "B"])]


def test_both_harvest_files_are_read_and_undecodable_bytes_do_not_stop_the_check(ll, tmp_path):
    (tmp_path / "VENUE.md").write_bytes(b"## Decision\n\nRejected \xff.\n")
    (tmp_path / "FEEDBACK.md").write_text("## Grade\n\nB+.\n")
    found = ll.check_dir(tmp_path)
    assert [(f.severity, f.where) for f in found] == [
        ("BLOCK", "VENUE.md:1"),
        ("BLOCK", "FEEDBACK.md:1"),
    ]


def test_the_all_clear_counts_every_judgment(ll, tmp_path):
    (tmp_path / "VENUE.md").write_bytes(
        b"## Decision\n\nRejected \xff.\nLesson: connected-paragraphs\n\n## Reviews\n\n"
        b"Lesson: none (no class beyond the decision)\n"
    )
    (tmp_path / "FEEDBACK.md").write_text("## Grade\n\nLesson: budget-before-drafting\n")
    assert ll.check_dir(tmp_path) == [
        ll.Finding("INFO", "3 harvested judgment(s), each with its lesson", "VENUE.md, FEEDBACK.md")
    ]


def test_known_slugs_reads_every_lessons_file(ll, tmp_path):
    (tmp_path / "a.md").write_text("### one-rule: A\n\ntext ### not-a-heading: x\n")
    (tmp_path / "b.md").write_text("## Retired\n\n### two-rule: B\n#### deeper: no\n")
    assert ll.known_slugs(tmp_path) == {"one-rule", "two-rule"}


def run_main(ll, monkeypatch, capsys, *argv: str) -> tuple[int, str]:
    monkeypatch.setattr("sys.argv", ["lesson_link.py", *argv])
    code = ll.main()
    return code, capsys.readouterr().out


def test_main_blocks_with_exit_1_and_prints_each_finding(ll, monkeypatch, capsys, tmp_path):
    (tmp_path / "VENUE.md").write_text("## Decision\n\nRejected.\n")
    code, out = run_main(ll, monkeypatch, capsys, str(tmp_path))
    assert code == 1
    assert out == (
        "BLOCK  lessons  'Decision' records an outside judgment with no `Lesson:` line; name the "
        "lesson it taught (`/techne:lessons`), `Lesson: pending <slug> (owner/repo#N)` while it "
        "is in review, or `Lesson: none (why)`  [VENUE.md:1]\n"
    )


def test_main_passes_with_exit_0_on_a_named_lesson(ll, monkeypatch, capsys, tmp_path):
    (tmp_path / "VENUE.md").write_text("## Decision\n\nLesson: connected-paragraphs\n")
    code, out = run_main(ll, monkeypatch, capsys, str(tmp_path))
    assert (code, out) == (
        0,
        "INFO   lessons  1 harvested judgment(s), each with its lesson  [VENUE.md]\n",
    )


def test_main_help_names_the_folder_argument(ll, monkeypatch, capsys):
    with pytest.raises(SystemExit):
        run_main(ll, monkeypatch, capsys, "--help")
    out = " ".join(capsys.readouterr().out.split())
    assert " [-h] directory " in out
    assert (
        "Require a lesson for every review, decision or grade harvested beside a document." in out
    )
    assert "directory the folder holding the root source" in out


@pytest.mark.parametrize(
    "line",
    [
        "**Lesson**: connected-paragraphs",
        "*Lesson:* connected-paragraphs",
        "_Lesson:_ connected-paragraphs",
        "lesson: connected-paragraphs",
        "+ LESSON: connected-paragraphs",
        "Lesson: `connected-paragraphs`",
        "Lesson: connected-paragraphs.",
        "Lesson: [connected-paragraphs](../lessons/paper.md)",
        "Lesson: connected-paragraphs and budget-before-drafting",
        "Lesson: `connected-paragraphs`, [budget-before-drafting](x).",
        "Lesson: none (the chairs (both) restated the call)",
    ],
)
def test_markdown_ways_of_writing_a_lesson_pass(ll, line):
    assert ll.check_text(f"## Decision\n\n{line}\n", "VENUE.md", SLUGS) == []


@pytest.mark.parametrize(
    "line",
    [
        "Lesson: pending",
        "Lesson: pending (later)",
        "Lesson: pending (#12)",
        "Lesson: pending (ajbarea/techne#495)",
        "Lesson: pending new-rule (#12)",
        "Lesson: pending New-Rule (ajbarea/techne#495)",
        "Lesson: none (short)",
        "Lesson: [no-such](x)",
        "Lesson: connected-paragraphs or none",
    ],
)
def test_a_pending_lesson_needs_a_reference(ll, line):
    assert len(blocks(ll.check_text(f"## Decision\n\n{line}\n", "VENUE.md", SLUGS))) == 1


@pytest.mark.parametrize(
    "title",
    ["Decisions", "Review 1", "Meta-review", "Metareview", "Reviewer comments", "Rejection"],
)
def test_more_judgment_headings_are_harvested(ll, title):
    assert [t for t, _, _ in ll.harvested_sections(f"## {title}\n\ntext\n")] == [title]


def test_the_document_title_is_not_a_section(ll):
    assert ll.harvested_sections("# Reviews of X\n\ntext\n") == []


def test_a_pending_lesson_is_a_review_line_until_it_ships(ll):
    text = "## Decision\n\nLesson: pending `new-rule` (ajbarea/techne#495).\n"
    assert ll.check_text(text, "VENUE.md", SLUGS) == [
        ll.Finding(
            "REVIEW", "'Decision': lesson new-rule is pending in ajbarea/techne#495", "VENUE.md:1"
        )
    ]
    shipped = text.replace("new-rule", "connected-paragraphs")
    assert ll.check_text(shipped, "VENUE.md", SLUGS) == [
        ll.Finding(
            "BLOCK",
            "'Decision': lesson connected-paragraphs has shipped; replace `pending` with the slug",
            "VENUE.md:1",
        )
    ]


def test_a_pending_lesson_is_not_an_all_clear_and_does_not_fail_main(
    ll, monkeypatch, capsys, tmp_path
):
    (tmp_path / "VENUE.md").write_text("## Decision\n\nLesson: pending new-rule (o/r#1)\n")
    code, out = run_main(ll, monkeypatch, capsys, str(tmp_path))
    assert (code, out) == (
        0,
        "REVIEW lessons  'Decision': lesson new-rule is pending in o/r#1  [VENUE.md:1]\n",
    )


def test_feedback_with_no_judgment_heading_is_one_judgment(ll, tmp_path):
    (tmp_path / "FEEDBACK.md").write_text("# A3 feedback\n\n18/20. Too long.\n")
    assert [(f.severity, f.where) for f in ll.check_dir(tmp_path)] == [("BLOCK", "FEEDBACK.md:1")]
    (tmp_path / "FEEDBACK.md").write_text(
        "# A3 feedback\n\n18/20.\n\n```\nLesson: fenced-does-not-count\n```\n"
        "Lesson: budget-before-drafting\n"
    )
    assert ll.check_dir(tmp_path) == [
        ll.Finding("INFO", "1 harvested judgment(s), each with its lesson", "FEEDBACK.md")
    ]


def test_a_venue_file_with_no_judgment_heading_has_nothing_to_check(ll):
    assert ll.check_text("# Venue\n\n## Dates\n\nSoon.\n", "VENUE.md", SLUGS) == []


def test_a_lesson_line_inside_a_fence_does_not_count(ll):
    text = "## Decision\n\n```\nLesson: connected-paragraphs\n```\n"
    assert len(blocks(ll.check_text(text, "VENUE.md", SLUGS))) == 1


@pytest.mark.parametrize(
    "title",
    [
        "Review process",
        "Review criteria",
        "Decision dates",
        "Grading rubric",
        "Peer review policy",
        "Reviewing guidelines and form",
        "Feedback deadline",
    ],
)
def test_headings_about_how_judging_works_are_not_judgments(ll, title):
    assert ll.harvested_sections(f"## {title}\n\ntext\n") == []


def test_main_refuses_a_path_that_is_not_a_folder(ll, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("sys.argv", ["lesson_link.py", str(tmp_path / "absent")])
    assert ll.main() == 2
    assert capsys.readouterr().err == f"lesson_link: not a folder: {tmp_path / 'absent'}\n"


def test_latex_reports_a_pending_lesson_for_review(lx, tmp_path, gates):
    (tmp_path / "VENUE.md").write_text("## Decision\n\nLesson: pending new-rule (o/r#1)\n")
    assert gates(lx.lesson_findings(tmp_path / "main.tex")) == {("REVIEW", "lessons")}


@pytest.mark.parametrize(
    "title",
    [
        "Stage 1 decision on the study design",
        "Stage 1 reviews: design concerns",
        "Decision (date: 2026-12-03)",
        "Stage 1 decision, how the chairs put it",
        "Reviews (scored 2/5)",
        "Grade: 7/10 (rubric applied)",
        "Design decisions",
        "Desk-rejected 12-03",
        "Major revision",
        "Notification",
    ],
)
def test_judgments_that_mention_process_words_still_block(ll, title):
    found = ll.check_text(f"## {title}\n\ntext\n", "VENUE.md", SLUGS)
    assert [f.severity for f in found] == ["BLOCK"]


def test_a_long_fence_holding_a_short_one_hides_nothing_after_it(ll):
    text = "## Notes\n\n````\n```\n## Decision\n````\n\n## Reviews\n\ntext\n"
    assert [t for t, _, _ in ll.harvested_sections(text)] == ["Reviews"]


def test_no_judgment_headings_is_said_plainly(ll, tmp_path):
    (tmp_path / "VENUE.md").write_text("# Venue\n\n## Dates\n\nSoon.\n")
    assert ll.check_dir(tmp_path) == [ll.Finding("INFO", "no judgment headings found", "VENUE.md")]


def test_slug_markup_is_read_exactly(ll):
    assert ll._slug("ABX.") == "ABX"
    assert ll._slug(" `` ") == ""


def test_empty_backticks_name_no_lesson(ll):
    (finding,) = ll.check_text("## Decision\n\nLesson: ``\n", "VENUE.md", SLUGS)
    assert "(empty)" in finding.message


def test_every_lesson_line_after_a_pending_one_is_checked(ll):
    text = "## Decision\n\nLesson: pending new-rule (o/r#1)\nLesson: no-such-lesson\n"
    assert [f.severity for f in ll.check_text(text, "VENUE.md", SLUGS)] == ["REVIEW", "BLOCK"]


JUDGMENT_WORDS = (
    "Decision",
    "Desk rejection",
    "Reviews",
    "Meta-review",
    "Grade",
    "Feedback",
    "Reviewer comments",
    "Major revisions",
)
PROCESS_NOUNS = ("process", "criteria", "policy", "rubric", "dates", "deadline", "template", "form")


@pytest.mark.parametrize("judgment", JUDGMENT_WORDS)
@pytest.mark.parametrize("noun", PROCESS_NOUNS)
def test_a_judgment_that_mentions_a_process_noun_blocks(ll, judgment, noun):
    """Every form that carries a judgment blocks, whatever process word it mentions."""
    for title in (
        f"{judgment}: about the {noun}",
        f"{judgment} on the {noun}",
        f"{judgment} ({noun})",
        f"Why the {judgment.lower()}",
        f"How the {judgment.lower()} read the {noun}",
        f"{judgment} {noun}: two rounds",
    ):
        found = ll.check_text(f"## {title}\n\ntext\n", "VENUE.md", SLUGS)
        assert [f.severity for f in found] == ["BLOCK"], title


@pytest.mark.parametrize(
    "title",
    [
        "The review process",
        "Peer-review policy",
        "Reviewing guidelines",
        "Decision dates (AoE)",
        "Notification date",
        "Grading scheme",
        "Meta-review phase",
        "Reviewer committee",
    ],
)
def test_a_whole_heading_naming_only_the_process_is_skipped(ll, title):
    assert ll.harvested_sections(f"## {title}\n\ntext\n") == []


@pytest.mark.parametrize(
    "title",
    [
        "Major revisions",
        "Accepted with minor revisions",
        "Reviewer 1",
        "Reviewers' comments",
        "Rejected at Stage 1",
        "Accepted",
        "Verdict",
    ],
)
def test_judgment_wordings_venues_use_are_harvested(ll, title):
    assert [t for t, _, _ in ll.harvested_sections(f"## {title}\n\ntext\n")] == [title]


def test_a_lesson_under_a_parent_judgment_covers_its_children(ll):
    text = (
        "## Reviews\n\nLesson: connected-paragraphs\n\n### Review 1\n\nA.\n\n### Review 2\n\nB.\n"
    )
    assert ll.check_text(text, "VENUE.md", SLUGS) == []


def test_an_h1_ends_a_section(ll):
    text = "## Decision\n\nRejected.\n\n# Appendix\n\nLesson: connected-paragraphs\n"
    assert [f.severity for f in ll.check_text(text, "VENUE.md", SLUGS)] == ["BLOCK"]


def test_the_real_venue_file_holds_one_judgment(ll):
    """org-house-style's VENUE.md as it stood at the decision: only the decision is a judgment
    ("What reviewers score", "Outcomes" and "Answered by the chairs" are not)."""
    headings = (
        "# Venue: MSR 2027 Registered Reports, with EMSE",
        "## Dates (AoE, UTC-12)",
        "## Format",
        "## The process",
        "## What reviewers score",
        "## Outcomes",
        "## Rules that bind Stage 2",
        "## Policies",
        "## Answered by the chairs",
        "## The published Author Guide (read from the call, 2026-09-23)",
        "## Drafting notes moved out of the .tex sources (2026-10-27)",
        "## Stage 1 decision (MSR 2027 RR #21, 12-03)",
    )
    text = "\n\ntext\n\n".join(headings) + "\n\ntext\n"
    assert [t for t, _, _ in ll.harvested_sections(text)] == [headings[-1].lstrip("# ")]


def test_headings_around_a_fence_keep_their_line_numbers(ll):
    text = "# V\n\n## Decision\nRejected.\n```\n## Grade\nLesson: x\n```\n## Reviews\nTwo.\n"
    found = ll.check_text(text, "VENUE.md", SLUGS)
    assert [f.where for f in found] == ["VENUE.md:3", "VENUE.md:9"]


VENUE_FORMATS = [
    "## Reviewer #1\n\nThe study is sound.\n",
    "## Reviewer A\n\nSound.\n",
    "## Review #21A\n\nOverall merit: 2.\n",
    "## Paper Decision\n\nReject.\n",
    "## Official Review of Submission 123\n\nRating: 4.\n",
    "## Stage 1 outcome: in-principle acceptance\n\nIPA granted.\n",
    "## Reviewers" + chr(0x2019) + " comments\n\nToo dense.\n",
    "## Reject\n\nOut of scope.\n",
    "## Accept\n\nWith shepherding.\n",
    "## Referee report\n\nMinor issues.\n",
    "## Revise and resubmit\n\nTwo rounds.\n",
    "## Comments from the editor\n\nShorten it.\n",
    "## Reviewer scores\n\n2, 3, 2.\n",
    "# Stage 1 decision\n\nRejected.\n",
    "Decision\n========\n\nRejected.\n",
    "Notes\n\nReviews\n-------\n\nTwo.\n",
]


@pytest.mark.parametrize("text", VENUE_FORMATS)
def test_no_venue_format_of_a_judgment_passes_silently(ll, text):
    found = ll.check_text("# Venue: X\n\n" + text, "VENUE.md", SLUGS)
    assert found and {f.severity for f in found} <= {"BLOCK", "REVIEW"}, text


def test_a_possible_judgment_is_a_review_line_until_it_has_a_lesson(ll):
    found = ll.check_text("## Outcomes\n\nIPA or rejection.\n", "VENUE.md", SLUGS)
    assert found == [
        ll.Finding(
            "REVIEW",
            "'Outcomes' may record an outside judgment; give it a `Lesson:` line "
            "(`Lesson: none (why)` if it does not), or retitle it",
            "VENUE.md:1",
        )
    ]
    reasoned = "## Outcomes\n\nLesson: none (describes the call, not a judgment)\n"
    assert ll.check_text(reasoned, "VENUE.md", SLUGS) == []
    wrong = "## Outcomes\n\nLesson: no-such-lesson\n"
    assert [f.severity for f in ll.check_text(wrong, "VENUE.md", SLUGS)] == ["BLOCK"]


def test_a_setext_judgment_blocks_and_an_h1_one_is_for_review(ll):
    assert [f.severity for f in ll.check_text("Reviews\n-------\n\nTwo.\n", "VENUE.md", SLUGS)] == [
        "BLOCK"
    ]
    assert [
        f.severity for f in ll.check_text("# Stage 1 decision\n\nRejected.\n", "VENUE.md", SLUGS)
    ] == ["REVIEW"]


def test_a_rule_under_a_paragraph_line_is_a_setext_heading_only_after_a_blank(ll):
    text = "Some text\nmore text\n---\n\n## Decision\n\nLesson: connected-paragraphs\n"
    assert ll.check_text(text, "VENUE.md", SLUGS) == []


def test_a_lesson_inside_an_html_comment_does_not_count(ll):
    text = "## Decision\n\n<!--\nLesson: connected-paragraphs\n-->\n"
    assert [f.severity for f in ll.check_text(text, "VENUE.md", SLUGS)] == ["BLOCK"]


def test_a_comment_after_a_lesson_is_dropped_and_lines_hold(ll):
    text = "## Decision\n\nLesson: connected-paragraphs <!-- a\nb --> \n\n## Reviews\n\nTwo.\n"
    assert [f.where for f in ll.check_text(text, "VENUE.md", SLUGS)] == ["VENUE.md:6"]


def test_line_numbers_count_newlines_only(ll):
    text = "## Notes\n\nA" + chr(0x2028) + "B\n\n## Decision\n\nRejected.\r\n"
    assert [f.where for f in ll.check_text(text, "VENUE.md", SLUGS)] == ["VENUE.md:5"]


def test_an_aside_that_names_a_judgment_is_not_dropped(ll):
    assert not ll.is_process("Decision dates (desk-rejected 12-03)")
    assert ll.is_process("Decision dates (AoE)")


def test_the_real_venue_file_has_two_possible_judgments(ll):
    headings = (
        "## What reviewers score",
        "## Outcomes",
        "## Answered by the chairs",
        "## Policies",
    )
    text = "\n\ntext\n\n".join(headings) + "\n\ntext\n"
    assert [s.title for s in ll.sections(text)] == ["What reviewers score", "Outcomes"]


def test_a_byte_order_mark_does_not_hide_the_first_heading(ll, tmp_path):
    (tmp_path / "VENUE.md").write_bytes(b"\xef\xbb\xbf## Stage 1 decision\n\nRejected.\n")
    assert [(f.severity, f.where) for f in ll.check_dir(tmp_path)] == [("BLOCK", "VENUE.md:1")]


def test_a_comment_opener_inside_a_fence_pairs_with_no_later_closer(ll):
    text = "## Notes\n\n```\n<!-- in code\n```\n\n## Decision\n\nRejected.\n\n<!-- note -->\n"
    assert [f.where for f in ll.check_text(text, "VENUE.md", SLUGS)] == ["VENUE.md:7"]


def test_an_indented_heading_and_a_capital_pending_are_read(ll):
    text = "   ## Decision\n\nLesson: Pending new-rule (o/r#1)\n"
    assert [f.severity for f in ll.check_text(text, "VENUE.md", SLUGS)] == ["REVIEW"]


@pytest.mark.parametrize(
    ("text", "heads"),
    [
        ("Decision\n========\n", [(0, 1, "Decision")]),
        ("Reviews\n-\n", [(0, 2, "Reviews")]),
        ("Decision\n=\n", [(0, 1, "Decision")]),
        ("## Notes\n---\n", [(0, 2, "Notes")]),
        ("Text\n\n## Notes\n---\n\nmore\n", [(2, 2, "Notes")]),
        ("para\nTitle\n---\n", []),
        ("\nTitle\n---\n", [(1, 2, "Title")]),
        ("x\n\nTitle\n===\n", [(2, 1, "Title")]),
    ],
)
def test_setext_headings_are_read_as_commonmark_does(ll, text, heads):
    assert ll._headings(text.split("\n")) == heads


def test_a_fence_after_a_leading_blank_line_is_blanked_in_place(ll):
    lines = ll._prose_lines("\n```\n## Decision\n```\n## Reviews\n")
    assert lines == ["", "", "", "", "## Reviews", ""]


def test_crlf_fences_are_blanked(ll):
    text = "## Notes\r\n\r\n```\r\n## Decision\r\n```\r\n"
    assert ll.check_text(text, "VENUE.md", SLUGS) == []


def test_every_section_after_a_process_heading_is_read(ll):
    text = "## Review process\n\nTwo rounds.\n\n## Decision\n\nRejected.\n"
    assert [f.where for f in ll.check_text(text, "VENUE.md", SLUGS)] == ["VENUE.md:5"]


def test_each_possible_judgment_gets_its_own_line(ll):
    text = "## Outcomes\n\nA.\n\n## Comments from the editor\n\nB.\n"
    found = ll.check_text(text, "VENUE.md", SLUGS)
    assert [(f.severity, f.where) for f in found] == [
        ("REVIEW", "VENUE.md:1"),
        ("REVIEW", "VENUE.md:5"),
    ]


def test_a_whole_feedback_file_is_named_by_its_file(ll):
    (finding,) = ll.check_text("Too long.\n", "FEEDBACK.md", SLUGS)
    assert finding.message.startswith("'FEEDBACK.md' records an outside judgment")


def test_each_aside_is_read_on_its_own(ll):
    assert ll.is_process("Decision dates (AoE) (UTC-12)")
    assert not ll.is_process("Decision dates (AoE) (rejected)")


def test_a_crlf_lesson_line_names_its_slug(ll):
    text = "## Decision\r\n\r\nLesson: connected-paragraphs\r\n\r\n## Reviews\r\n\r\nTwo.\r\n"
    assert [f.where for f in ll.check_text(text, "VENUE.md", SLUGS)] == ["VENUE.md:5"]


@pytest.mark.parametrize(
    ("text", "where"),
    [
        ("```\ncode\n```\nDecision\n---\n\nRejected.\n", "VENUE.md:4"),
        ("Intro\n\n```\ncode\n```\nReviews\n-------\n\nR1 said no.\n", "VENUE.md:6"),
    ],
)
def test_a_setext_heading_right_after_a_fence_is_read(ll, text, where):
    assert [(f.severity, f.where) for f in ll.check_text(text, "VENUE.md", SLUGS)] == [
        ("BLOCK", where)
    ]
