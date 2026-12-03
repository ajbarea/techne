"""The lessons loop: a decision, review or grade harvested beside a document names its lesson."""

from __future__ import annotations

import pathlib

import pytest

SLUGS = {"connected-paragraphs", "budget-before-drafting"}


def venue(section: str) -> str:
    return (
        "# Venue: X\n\n## What reviewers score\n\nNovelty.\n\n" + section + "\n## Dates\n\nSoon.\n"
    )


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
