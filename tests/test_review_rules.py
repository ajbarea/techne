"""The review rules elenchus, its docs page and REVIEW.md carry.

A bare `/code-review` reuses the last level typed, even in an earlier session, so every mention in
techne names its level (https://code.claude.com/docs/en/code-review-local, "Tune effort").
REVIEW.md limits: https://code.claude.com/docs/en/code-review-customize.
"""

from __future__ import annotations

import pathlib
import re
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / "plugins" / "techne" / "skills" / "elenchus"
SKILL = SKILL_DIR / "SKILL.md"
CATALOG = SKILL_DIR / "references" / "bug-classes.md"
TEMPLATE = SKILL_DIR / "references" / "review-template.md"
REVIEW = ROOT / "REVIEW.md"
CLASS_REF_RE = re.compile(r"\bclass `([a-z0-9-]+)`")

# `/review` is an alias. A path (`x/code-review`, `/review/a`, `/code-review-local`) is no call.
CALL_RE = re.compile(r"(?<![\w./:~-])/(?:code-)?review(?![\w/-]|\.\w)")
LEVEL_RE = re.compile(r"\s+(?:low|medium|high|xhigh|max|ultra)\b")
# Records of past runs, and declarations Claude Code writes.
NOT_OURS = ("quality/results/", "quality/review-loop/", "scripts/mod-types/", "tests/")


def bare_calls(text: str) -> list[str]:
    return [
        text[max(0, m.start() - 30) : m.end() + 20].replace("\n", " ")
        for m in CALL_RE.finditer(text)
        if not LEVEL_RE.match(text, m.end())
    ]


@pytest.mark.parametrize(
    "text",
    ["run `/code-review` now", "/code-review 12", "/code-review\n", "/code-review.", "`/review`"],
)
def test_a_call_without_a_level_is_found(text):
    assert bare_calls(text)


@pytest.mark.parametrize(
    "text",
    [
        "/code-review medium 12",
        "`/code-review ultra`",
        "/code-review\nmedium",
        "https://code.claude.com/docs/en/code-review-local",
        "https://claude.com/product/code-review",
        "docs/review/a.md and /review/a and /review.md",
    ],
)
def test_a_call_with_a_level_or_a_path_is_not(text):
    assert bare_calls(text) == []


def test_every_code_review_call_in_techne_names_its_level():
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split("\0")
    found, seen = [], 0
    for name in listed:
        path = ROOT / name
        if not name or name.startswith(NOT_OURS) or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        seen += len(CALL_RE.findall(text))
        found += [f"{name}: ...{call}..." for call in bare_calls(text)]
    assert seen, "no call was read at all"
    assert not found, "\n".join(found)


def loop_text() -> str:
    text = SKILL.read_text(encoding="utf-8")
    return text.split("## When the review loop ends\n")[1].split("\n## ")[0]


def test_a_later_round_is_narrow_and_its_brief_names_both_commits():
    skill, loop = SKILL.read_text(encoding="utf-8"), loop_text()
    assert "fresh full pass" not in skill
    assert "<last reviewed head>..<head>" in loop
    # The prompt the author hands over carries what the loop section asks for.
    prompt = skill.split("You are the dispatched reader for techne:elenchus.")[1].split('."')[0]
    for part in ("Round:", "<last reviewed head>", "<head>", "Places swept", "Findings so far"):
        assert part in prompt, part


def test_pre_existing_is_a_tag_that_does_not_hold_the_merge():
    skill = SKILL.read_text(encoding="utf-8")
    report = skill.split("## Output format\n")[1].split("\n## ")[0]
    assert "`Pre-existing`" in report
    assert "**Evidence**" in report


def common(text: str) -> str:
    """The part of REVIEW.md every repo shares: from the first heading to the repo's own rules."""
    body = text[text.index("## What Important means here") :]
    return body.split("## Only in this repo\n")[0]


def test_techne_review_md_carries_the_template():
    assert common(REVIEW.read_text(encoding="utf-8")) == common(TEMPLATE.read_text("utf-8"))
    assert "<" not in REVIEW.read_text(encoding="utf-8"), "a placeholder was left in REVIEW.md"


def test_the_template_is_not_itself_read_as_a_review_file():
    # A REVIEW.md in most subdirectories applies to changes under it.
    tracked = [p for p in (ROOT / "plugins").rglob("REVIEW.md") if "node_modules" not in p.parts]
    assert tracked == []


@pytest.mark.parametrize("path", [REVIEW, TEMPLATE], ids=lambda p: p.name)
def test_review_md_stays_inside_what_code_review_applies(path):
    text = path.read_text(encoding="utf-8")
    assert len(text.encode()) < 150_000
    links = re.findall(r"\]\((?!https?:|mailto:|#)", text)
    assert len(links) <= 64
    # An `@file` line works only for a file beside a protected REVIEW.md, so ours holds it all.
    assert not re.findall(r"^\s*@\S+\s*$", text, re.M)


@pytest.mark.parametrize("path", [REVIEW, TEMPLATE], ids=lambda p: p.name)
def test_review_questions_name_catalogued_classes(path):
    slugs = set(re.findall(r"^### (?:\d+\. )?([a-z0-9-]+):", CATALOG.read_text("utf-8"), re.M))
    named = set(CLASS_REF_RE.findall(path.read_text(encoding="utf-8")))
    assert named
    assert named <= slugs, sorted(named - slugs)


def test_the_catalog_asks_about_a_moved_test():
    entry = CATALOG.read_text(encoding="utf-8").split("### vacuous-guard:")[1].split("\n### ")[0]
    question = re.search(r"^- \*\*Question:\*\* (.*)$", entry, re.M)
    guard = re.search(r"^- \*\*Guard:\*\* (.*)$", entry, re.M)
    assert question and "moves, ports or rewrites a test" in question.group(1)
    assert guard and "both versions" in guard.group(1)
