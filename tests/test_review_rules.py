"""The review rules elenchus, its docs page and REVIEW.md carry.

A bare `/code-review` reuses the last level typed, even in an earlier session, so every mention in
techne names its level (https://code.claude.com/docs/en/code-review-local, "Tune effort").
REVIEW.md limits: https://code.claude.com/docs/en/code-review-customize.
"""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import review_loop_mine

ROOT = pathlib.Path(__file__).resolve().parent.parent

SKILL_DIR = ROOT / "plugins" / "techne" / "skills" / "elenchus"
SKILL = SKILL_DIR / "SKILL.md"
CATALOG = SKILL_DIR / "references" / "bug-classes.md"
TEMPLATE = SKILL_DIR / "references" / "review-template.md"
REVIEW = ROOT / "REVIEW.md"
CLASS_REF_RE = re.compile(r"\bclass `([a-z0-9-]+)`")

# `/review` is an alias, read only in backticks or at the start of a line, since a web route has the
# same spelling. The skill uses two levels, so a call names one of them, first. Not read: a mention
# without the slash ("the code-review skill").
CALL_RE = re.compile(
    r"(?<![\w./~-])/code-review(?![\w/-]|\.\w)|(?:(?<=`)|^)/review(?![\w/-]|\.\w)", re.M
)
LEVEL_RE = re.compile(r"(?:[ \t]+|[ \t]*\n[ \t]*)(?:medium|ultra)(?![\w-])")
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
    [
        "run `/code-review` now",
        "/code-review 12",
        "/code-review.",
        "run:/code-review 3",
        "`/review`",
        "/review 12",
        "/code-review max",
        "/code-review medium-sized changes",
        "/code-review\n\nmedium tier",
    ],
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
        "app.get('/review') serves the /review page",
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


def section(heading: str) -> str:
    text = SKILL.read_text(encoding="utf-8")
    return text.split(f"## {heading}\n")[1].split("\n## ")[0]


# The bullets of the loop section that hold these rules, whole, so a word or a sentence dropped,
# added or turned round in one fails here. A change on purpose edits both. The limit: a
# contradiction written elsewhere in the skill is not seen.
RULES = """
- **Round 1 reads the whole change; a later round reads what changed since.** Its scope is `git
diff <last reviewed head>..<head>`, the open findings, and whatever that change touches: callers,
guards, sibling paths. Commit the fixes first: an empty range reviews nothing. After a merge of
the default branch, read `git log -p --remerge-diff <last reviewed head>..<head> --not <default
branch>`, which leaves out what came from there; after a rebase, `git range-diff
--creation-factor=100 <default branch> <last reviewed head> <head>`, and `git show` each commit it
marks `>` (new) or `<` (dropped). It does not go through the untouched rest again: about 59% of
what Anthropic's own reviewer kept flagging had been there since its first pass
([source](https://claude.dev/blog/solving-code-review-at-anthropic/)). The claim to break is that
each fix works and opens nothing worse. In the high tier the command is `/code-review medium <last
reviewed head>..<head>`; it takes the whole change after a merge or rebase, when a round is rerun
at the high tier, and in a last whole read.
- **A finding starts a sweep.** Before pushing the fix, the author looks for the same class across
the whole PR, fixes every instance and lists the places looked at. The next reader checks that
list; a place it missed or wrongly cleared is a new finding of that class. With no list, as on
someone else's PR, the reader sweeps.
- **No finding is reported twice.** The reader gives each finding it was handed one line, ending
in `: fixed`, `: still open` or `: worse`, and leaves a deferred one out unless the change made it
worse or reaches it by a new path. From the third round that has new Blocking or Should-fix
findings, the report also says whether the approach itself should change, and to what.
- **A `Pre-existing` finding does not hold the merge.** The tag is for a fault the default branch
already has, which the change neither worsens nor newly reaches. The loop's owner files it as an
issue (a security hole in a public repo goes to the user instead, as does everything under "keep
it local"). It holds the merge, under its ordinary severity, only when the PR claims to fix
exactly that.
- **Stop** in every other case: what remains is Minor, Informational, `Pre-existing`, unreachable,
or recorded as open. One exception: work reviewed until clean (see **Pause when it runs long**)
stops only after a round that read the whole change ends this way, since a narrow round cannot see
a fault that round 1 missed.
- **Pause when it runs long.** The budget is the one the user set, in rounds or in the reviewer's
own working time (not time spent waiting for the owner). Stop and report when the loop passes it,
or when a reader says the approach itself should change; resume only on the user's go-ahead. With
no budget set, it follows the stakes. Docs, notes and small edits get three rounds; after the
third, report what is open instead of starting a fourth. Substantive code and paper changes stop
at the first clean round, with a ceiling of five, then report what is open. Registered study
rules, governance and security code, destructive operations, and anything the user asks for are
reviewed until clean. When the loop stops with fixes made after its last round, one more fresh
reader verifies those fixes.
"""


def bullets(text: str) -> dict[str, str]:
    """Each `- **Title** text` bullet by its title, on one line."""
    found = re.findall(r"^- (\*\*.+?\*\*)(.*?)(?=^- |\Z)", text, re.M | re.S)
    return {" ".join(title.split()): " ".join(rest.split()) for title, rest in found}


def test_the_loop_section_holds_each_rule_word_for_word():
    pinned, now = bullets(RULES), bullets(section("When the review loop ends"))
    assert len(pinned) == 6
    assert {title: now.get(title) for title in pinned} == pinned


def test_code_review_runs_on_the_scope_of_the_round_for_both_owners_of_a_loop():
    assert section("Protocol").count("run `/code-review medium` on the round's scope") == 2


def test_no_older_rule_contradicts_the_narrow_round():
    skill = SKILL.read_text(encoding="utf-8")
    assert "fresh full pass" not in skill
    # A narrow round finds little but the last fix's bugs, so that alone is no sign to pause.
    assert "two rounds in a row" not in skill


def test_a_finding_needs_an_anchor_and_evidence():
    report = section("Output format")
    assert "or the tag `Pre-existing`" in report
    assert "a quoted path through the code, never a name alone" in report
    assert "Without an anchor and evidence it is not a finding" in report


def reader_prompt() -> str:
    skill = SKILL.read_text(encoding="utf-8")
    return skill.split('"You are the dispatched reader for techne:elenchus.')[1].split('."')[0]


def test_the_brief_names_both_commits_and_what_came_before():
    prompt = reader_prompt()
    for part in (
        "Scope: <the whole change, or <last reviewed head>..<head>>.",
        "Tier run:",
        "Findings so far:",
        "Places swept:",
    ):
        assert part in prompt, part


def test_the_miner_reads_the_round_from_the_brief():
    prompt = reader_prompt().replace("<n>", "3").replace("<each with its round", "r1 <each")
    assert review_loop_mine.round_of(prompt) == 3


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
