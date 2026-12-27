"""The elenchus findings ledger: append, the escalation ladder, and the daily fold plan."""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import subprocess

import pytest
from conftest import HOOK_PYTHON, ROOT

LEDGER = ROOT / "plugins" / "techne" / "skills" / "elenchus" / "scripts" / "ledger.py"
CATALOG = """# Catalog

## Core rubric

### 1. boundary-input: Boundary and empty inputs

- **Symptom:** s
- **Question:** q
- **Guard:** g
- **Incidents:** none recorded.

## Learned classes

### vacuous-guard: A guard that cannot fail

- **Symptom:** s
- **Question:** q
- **Guard:** g
- **Incidents:** techne#1 (2026-10-01): x.
- **Retired:** a mutation check in make test
"""


def run(state: pathlib.Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [HOOK_PYTHON, str(LEDGER), *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
        env={"XDG_STATE_HOME": str(state), "PATH": "/usr/bin:/bin"},
    )


def add(state, repo, pr, cls, rnd=1, severity="Should-fix"):
    out = run(
        state,
        "append",
        "--repo",
        repo,
        "--pr",
        str(pr),
        "--round",
        str(rnd),
        "--severity",
        severity,
        "--class",
        cls,
        "--line",
        f"{cls} in {repo}#{pr}",
    )
    assert out.returncode == 0, out.stderr
    return out


def records(state: pathlib.Path) -> list[dict]:
    path = state / "elenchus" / "findings.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_append_writes_one_line_per_finding(tmp_path):
    add(tmp_path, "ajbarea/techne", "#12", "boundary-input")
    add(tmp_path, "a-private-repo", "feat/x", "New: Lost Lock!", rnd=2, severity="Blocking")
    recs = records(tmp_path)
    assert [(r["repo"], r["pr"], r["class"], r["round"]) for r in recs] == [
        ("ajbarea/techne", "12", "boundary-input", 1),
        ("a-private-repo", "feat/x", "new: lost-lock", 2),
    ]
    assert dt.datetime.fromisoformat(recs[0]["ts"]).tzinfo is not None


@pytest.mark.parametrize("cls", ["Boundary Input", "new:", "boundary_input", "x;rm -rf ~"])
def test_append_refuses_a_class_that_is_no_slug(tmp_path, cls):
    out = run(
        tmp_path,
        "append",
        "--repo",
        "r",
        "--pr",
        "1",
        "--round",
        "1",
        "--severity",
        "Blocking",
        "--class",
        cls,
        "--line",
        "x",
    )
    assert out.returncode == 2 and "not a catalog slug" in out.stderr
    assert not (tmp_path / "elenchus" / "findings.jsonl").exists()


def test_checklist_ladder_counts_prs_not_rounds(tmp_path):
    for rnd in (1, 2, 3):
        add(tmp_path, "techne", 5, "boundary-input", rnd=rnd)  # one PR, three rounds
    add(tmp_path, "techne", 6, "vacuous-guard")
    add(tmp_path, "pharos", 7, "vacuous-guard")
    for pr in (8, 9, 10):
        add(tmp_path, "sphragis", pr, "claim-code-drift")
    out = run(tmp_path, "checklist").stdout
    assert "boundary-input" not in out
    assert (
        "- vacuous-guard: 2 PRs" in out
        and "mechanical" not in out.split("vacuous-guard")[1].split("\n")[0]
    )
    assert "- claim-code-drift: 3 PRs" in out and "needs a mechanical check" in out


def test_checklist_ignores_findings_older_than_the_window(tmp_path):
    path = tmp_path / "elenchus" / "findings.jsonl"
    path.parent.mkdir(parents=True)
    old = (dt.datetime.now(dt.UTC) - dt.timedelta(days=9)).isoformat()
    path.write_text(
        "".join(
            json.dumps(
                {"ts": old, "repo": "r", "pr": str(n), "round": 1, "class": "boundary-input"}
            )
            + "\n"
            for n in (1, 2, 3)
        )
        + "not json\n"
    )
    out = run(tmp_path, "checklist")
    assert "no class found" in out.stdout
    assert "skipped 1 malformed" in out.stderr and "(line 4)" in out.stderr


def test_fold_plan_dedupes_against_the_catalog(tmp_path):
    catalog = tmp_path / "bug-classes.md"
    catalog.write_text(CATALOG)
    add(tmp_path, "techne", 1, "boundary-input")
    add(tmp_path, "techne", 2, "new: boundary-input")  # a `new:` name the catalog has
    add(tmp_path, "techne", 3, "new: lost-lock")
    add(tmp_path, "pharos", 4, "new: lost-lock")
    add(tmp_path, "techne", 5, "new: one-off")
    add(tmp_path, "techne", 6, "vacuous-guard")
    add(tmp_path, "techne", 7, "made-up-slug")
    plan = json.loads(run(tmp_path, "fold", "--catalog", str(catalog)).stdout)
    assert plan["records"] == 7
    assert sorted(i["pr"] for i in plan["incidents"]["boundary-input"]) == ["1", "2"]
    assert list(plan["new_classes"]) == ["lost-lock"]
    assert list(plan["new_seen_once"]) == ["one-off"]
    assert list(plan["unknown_slugs"]) == ["made-up-slug"]
    assert plan["retired_but_found"] == ["vacuous-guard"]


def test_fold_reads_only_since_the_last_fold(tmp_path):
    catalog = tmp_path / "bug-classes.md"
    catalog.write_text(CATALOG)
    add(tmp_path, "techne", 1, "boundary-input")
    later = (dt.datetime.now(dt.UTC) + dt.timedelta(seconds=5)).isoformat()
    plan = json.loads(run(tmp_path, "fold", "--catalog", str(catalog), "--since", later).stdout)
    assert plan["records"] == 0 and plan["incidents"] == {}


def write(state: pathlib.Path, *recs: object) -> None:
    path = state / "elenchus" / "findings.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in recs))


def test_malformed_records_are_skipped_not_fatal(tmp_path):
    now = dt.datetime.now(dt.UTC).replace(tzinfo=None).isoformat()  # naive: UTC
    write(
        tmp_path,
        {"ts": now, "repo": "techne", "pr": "1", "class": "boundary-input"},  # no round, line
        {"ts": now, "repo": "techne", "pr": "2", "round": 1, "class": 5},
        {"ts": now, "repo": "techne", "pr": "3", "round": "x", "class": "boundary-input"},
        ["not", "a", "record"],
    )
    catalog = tmp_path / "bug-classes.md"
    catalog.write_text(CATALOG)
    out = run(tmp_path, "fold", "--catalog", str(catalog), "--since", "2000-01-01")
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout)["records"] == 1
    assert "skipped 3 malformed" in out.stderr and "(lines 2, 3, 4)" in out.stderr


def test_one_pr_is_counted_once_across_owner_case_and_branch(tmp_path):
    for repo, pr in (("ajbarea/techne", "238"), ("techne", "#238"), ("Techne", "238")):
        add(tmp_path, repo, pr, "vacuous-guard")
    add(tmp_path, "techne", "feat/elenchus-ledger", "vacuous-guard")  # before the PR existed
    assert "no class found" in run(tmp_path, "checklist").stdout


def test_only_catalogued_unretired_slugs_escalate(tmp_path):
    catalog = tmp_path / "bug-classes.md"
    catalog.write_text(CATALOG)
    for pr in (1, 2, 3):
        add(tmp_path, "techne", pr, "new: secretproj folder wipe")
        add(tmp_path, "techne", pr, "boundary-input")
        add(tmp_path, "techne", pr, "vacuous-guard")  # retired in CATALOG
    plan = json.loads(run(tmp_path, "fold", "--catalog", str(catalog)).stdout)
    assert list(plan["ladder"]) == ["boundary-input"]
    assert plan["ladder"]["boundary-input"]["rung"] == "mechanical"
    # The local checklist still shows every class.
    assert "new: secretproj-folder-wipe" in run(tmp_path, "checklist").stdout


def test_until_bounds_the_window(tmp_path):
    catalog = tmp_path / "bug-classes.md"
    catalog.write_text(CATALOG)
    add(tmp_path, "techne", 1, "boundary-input")
    plan = json.loads(
        run(
            tmp_path,
            "fold",
            "--catalog",
            str(catalog),
            "--since",
            "2000-01-01",
            "--until",
            "2001-01-01",
        ).stdout
    )
    assert plan["records"] == 0


def test_a_new_class_counts_prs_across_the_week(tmp_path):
    catalog = tmp_path / "bug-classes.md"
    catalog.write_text(CATALOG)
    earlier = (dt.datetime.now(dt.UTC) - dt.timedelta(days=3)).isoformat()
    write(
        tmp_path, {"ts": earlier, "repo": "a", "pr": "1", "round": 1, "class": "new: stale-cache"}
    )
    add(tmp_path, "b", 2, "new: stale cache")
    plan = json.loads(run(tmp_path, "fold", "--catalog", str(catalog)).stdout)
    assert list(plan["new_classes"]) == ["stale-cache"]
    assert sorted(i["pr"] for i in plan["new_classes"]["stale-cache"]) == ["1", "2"]


def test_checklist_leaves_out_retired_classes(tmp_path):
    catalog = tmp_path / "bug-classes.md"
    catalog.write_text(CATALOG)
    for pr in (1, 2):
        add(tmp_path, "techne", pr, "vacuous-guard")
    assert "vacuous-guard" in run(tmp_path, "checklist").stdout
    assert "no class found" in run(tmp_path, "checklist", "--catalog", str(catalog)).stdout


SCAN_PLAN = {
    "incidents": {
        "boundary-input": [
            {"owner": "", "repo": "brochure", "pr": "3", "line": "x"},
            {"owner": "", "repo": "secret-proj", "pr": "4", "line": "x"},
        ]
    },
    "new_classes": {},
    "unknown_slugs": {},
    "ladder": {"boundary-input": {"prs": ["other-priv#9", "techne#5"], "rung": "checklist"}},
}
CHECKER = ROOT / "scripts" / "check_private_names.py"


def empty(tmp_path) -> pathlib.Path:
    path = tmp_path / "before.md"
    path.touch()
    return path


def scan(tmp_path, line: str, cwd: pathlib.Path | None = None) -> subprocess.CompletedProcess:
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(SCAN_PLAN))
    words = tmp_path / "private-words"
    words.write_text("# ordinary words\nbrochure\n")
    return subprocess.run(
        [
            HOOK_PYTHON,
            str(LEDGER),
            "scan",
            "--plan",
            str(plan),
            "--public",
            "techne, pharos",
            "--private-words",
            str(words),
            "--checker",
            str(CHECKER),
            "--owner",
            "acme",
            "--private",
            "a-private-one",
            "--before",
            str(empty(tmp_path)),
        ],
        input=f"--- a/x\n+++ b/x\n+{line}\n",
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd,
    )


@pytest.mark.parametrize(
    ("line", "found"),
    [
        ("secret-proj#4 r1 (2026-10-29): x", ["secret-proj"]),  # a private name blocks
        ("a private Secret Proj tool", ["secret-proj"]),  # in any spelling the scanner reads
        ("SecretProj#3", ["secret-proj"]),
        ("a private brochure monorepo r1 (2026-10-29): x", []),  # an ordinary word passes
        ("brochure#3 r1 (2026-10-29): x", ["brochure"]),  # as a slug it blocks
        ("acme/brochure had it", ["acme/brochure", "brochure"]),
        ("other-priv#9 r1 (2026-10-29): x", ["other-priv"]),  # a ladder-only repo is scanned
        ("techne#5 r1 (2026-10-29): x", []),  # public
    ],
)
def test_scan_blocks_non_public_names_and_reads_ordinary_words_as_slugs(tmp_path, line, found):
    out = scan(tmp_path, line)
    assert out.stdout.split() == found, out.stderr
    assert out.returncode == (1 if found else 0)


def test_scan_from_another_folder_still_reads_the_word_list(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    assert scan(tmp_path, "a private brochure monorepo", cwd=elsewhere).returncode == 0


def test_the_job_asks_git_for_an_absolute_word_list_path():
    text = (LEDGER.parent / "foldback.sh").read_text()
    assert "--path-format=absolute --git-path info/private-words" in text


@pytest.mark.parametrize(
    ("line", "blocked"),
    [("DataLab#3 bit", True), ("data-lab#3 bit", True), ("Data Lab#3", True), ("datalab#3", True)],
)
def test_a_folded_camel_case_repo_keeps_its_spelling_variants(tmp_path, line, blocked):
    catalog = tmp_path / "bug-classes.md"
    catalog.write_text(CATALOG)
    add(tmp_path, "OtherOrg/DataLab", 3, "boundary-input")
    plan = tmp_path / "plan.json"
    plan.write_text(run(tmp_path, "fold", "--catalog", str(catalog)).stdout)
    out = subprocess.run(
        [
            HOOK_PYTHON,
            str(LEDGER),
            "scan",
            "--plan",
            str(plan),
            "--public",
            "techne",
            "--checker",
            str(CHECKER),
            "--owner",
            "acme",
            "--private",
            "a-private-one",
            "--before",
            str(catalog),
        ],
        input=f"+++ b/x\n+{line}\n",
        capture_output=True,
        text=True,
        check=False,
    )
    assert (out.returncode == 1) is blocked, out.stdout + out.stderr


def test_counting_ignores_owner_and_case_while_the_plan_keeps_the_name(tmp_path):
    catalog = tmp_path / "bug-classes.md"
    catalog.write_text(CATALOG)
    add(tmp_path, "Org/Repo", 3, "boundary-input")
    add(tmp_path, "repo", 3, "boundary-input")
    assert "no class found" in run(tmp_path, "checklist").stdout  # one PR, not two
    plan = json.loads(run(tmp_path, "fold", "--catalog", str(catalog)).stdout)
    assert {i["repo"] for i in plan["incidents"]["boundary-input"]} == {"Repo", "repo"}


HELD = [
    "src/valves/poll_loop.py: `readValveState` hangs when VALVE_LIMIT is unset",
    "lib/intake/manifold/gate/main.c overflows",
    "the drain in `quench` skips valve-map v3beta; see scripts/deploy",
]
LISTED = [
    "tests/tools/build.sh: the exit code is lost, as in run_all and in a deploy",
    "a read-only mount, and `quote_it` twice",
]


def refused(tmp_path, added: str, held=HELD, listed=LISTED, before="# Catalog\n") -> list[str]:
    item = {"round": 1, "ts": "2026-12-01T00:00:00+00:00"}
    rows = [{"owner": "acme", "repo": "techne", "pr": "1", "line": x, **item} for x in listed]
    rows += [{"owner": "other-co", "repo": "tool-box", "pr": "2", "line": x, **item} for x in held]
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"incidents": {"a-b": rows}}))
    old = tmp_path / "old.md"
    old.write_text(before)
    diff = "+++ b/x\n" + "".join(f"+{line}\n" for line in added.split("\n"))
    out = subprocess.run(
        [HOOK_PYTHON, str(LEDGER), "scan", "--plan", str(plan), "--public", "techne, pharos",
         "--private", "a-private-one", "--checker", str(CHECKER), "--owner", "acme",
         "--before", str(old)],
        input=diff, capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert out.returncode == (1 if out.stdout else 0), out.stderr
    return out.stdout.splitlines()


@pytest.mark.parametrize(
    "added",
    [
        "it broke src/valves/poll_loop.py",
        "it broke SRC/Valves/Poll_Loop.PY",
        "it broke valves/poll_loop.py",
        "it broke poll_loop.py",
        "it broke the poll_loop",
        "it broke PollLoop",
        "it broke `src`/`valves`/`poll_loop.py`",
        "it broke src/valves/\npoll_loop.py",
        "it broke poll_\nloop.py",
        "it broke poll\u200b_loop",
        "it broke readvalvestate",
        "it broke read_valve_state",
        "it broke `readValveState`.",
        "with valve_limit unset",
        "in quench",  # one word, but code where it was found
        "a valve map",
        "the v3beta one",
        "++ poll_loop.py",  # in a diff, an added line of its own that looks like a header
        "tool-box had it",
        "as in some-org/some-tool",
        "see github.com/some-org/some-tool",
        "see https://git.example.org/some-org/some-tool/issues/4",
        "a tool of Other Co",  # the owner of a repo outside the list
        "a cat/tee",
        "it broke lib/intake/manifold",
        "it broke intake/manifold/gate",
        "it broke the intake manifold",
    ],
)
def test_scan_refuses_text_no_listed_finding_has(tmp_path, added):
    assert refused(tmp_path, added)


@pytest.mark.parametrize(
    "added",
    [
        "techne#1 r1 (2026-12-01): the exit code is lost in tests/tools/build.sh",
        "a deploy, read-only, with quote_it",  # `deploy` is in a listed finding too
        "the drain skips a valve when a limit is unset",  # plain words
        "it broke acme/techne and techne/pharos: techne or pharos",
        "3/4 of 12/12",
        "an unlisted word: calibration",
    ],
)
def test_scan_lets_ordinary_text_through(tmp_path, added):
    assert refused(tmp_path, added) == []


def test_scan_lets_through_what_the_catalog_already_says(tmp_path):
    before = "# Catalog\nit broke poll_loop.py and some-org/some-tool\n"
    assert refused(tmp_path, "poll_loop.py, some-org/some-tool", before=before) == []


def test_a_repo_only_a_listed_finding_names_is_refused_whole_and_cut(tmp_path):
    listed = [*LISTED, "as in some-org/some-tool"]
    assert refused(tmp_path, "some-org/some-tool", listed=listed)
    assert refused(tmp_path, "it broke some-tool", listed=listed) == ["some-tool"]
