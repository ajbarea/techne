"""publication.py by itself: what a published text may hold, which findings a session gets, and
what counts as a verdict on a commit. Whole runs of the job are in test_elenchus_foldback.py."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

import pytest
from conftest import HOOK_PYTHON, ROOT, _load, load_phylax_hooks

SCRIPT = ROOT / "plugins" / "techne" / "skills" / "elenchus" / "scripts" / "publication.py"
pub = _load("publication", SCRIPT)
BEFORE = """<!-- budget: 90 words -->
# Catalog

### a-b: A class

- **Incidents:** `repo#PR` once; techne#1 (2026-10): `rm -rf ~/x` in src/run.py broke `dict["k"]`.
"""
# What techne's files say, so what an edit may.
TREE = """the exit code is lost when a deploy or a drain skips it, late or half written
os.replace(tmp) and GIT_DIR, --force, 5GB; the gallery and a hidden thing, techne or pharos
as in elsewhere#3
"""
HELD = [
    "src/valves/poll_loop.py: `readValveState` hangs when VALVE_LIMIT is unset",
    "the drain in `quench` skips hidden-thing, as in some-org/late-drain",
]


def git(repo: pathlib.Path, *args: str) -> str:
    return pub.git(repo, "-c", "user.name=t", "-c", "user.email=t@t", *args).decode().strip()


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A repo with BEFORE and TREE committed, and a plan of listed and held findings."""
    for name in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM"):
        monkeypatch.setenv(name, "/dev/null" if name.endswith("L") else "1")
    repo = tmp_path / "repo"
    for path, text in {
        pub.CATALOG: BEFORE,
        "words.md": TREE,
        "blob.bin": "\0 unseen",
        "scripts/check_private_names.py": (ROOT / "scripts" / "check_private_names.py").read_text(),
    }.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "seed")
    (tmp_path / "private-words").write_text("# ordinary words\ngallery\n")
    w = {"repo": repo, "tmp": tmp_path, "base": git(repo, "rev-parse", "HEAD")}
    plan(w, ["the exit code is lost"])
    return w


def plan(world, listed=(), held=HELD, **more) -> None:
    item = {"round": 1, "ts": "2026-12-01T00:00:00+00:00"}
    rows = [{"owner": "", "repo": "techne", "pr": "1", "line": x, **item} for x in listed]
    rows += [{"owner": "other-co", "repo": "ToolBox", "pr": "2", "line": x, **item} for x in held]
    (world["tmp"] / "plan.json").write_text(json.dumps({"incidents": {"a-b": rows}, **more}))


def options(world) -> list[str]:
    return ["--repo", str(world["repo"]), "--base", world["base"],
            "--plan", str(world["tmp"] / "plan.json"), "--public", "techne, pharos",
            "--private", "vault-tools, gallery",
            "--private-words", str(world["tmp"] / "private-words"), "--owner", "acme"]  # fmt: skip


def run(world, *args: str, **kw) -> subprocess.CompletedProcess:
    argv = [HOOK_PYTHON, str(SCRIPT), args[0], *options(world), *args[1:]]
    return subprocess.run(argv, capture_output=True, text=True, check=False, **kw)


def faults(world, added: str | bytes) -> list[str]:
    """What `edit` says of the catalog with one more line."""
    data = added if isinstance(added, bytes) else added.encode()
    (world["repo"] / pub.CATALOG).write_bytes(BEFORE.encode() + data + b"\n")
    out = run(world, "edit")
    assert out.returncode == (1 if out.stdout.strip() else 0), out.stderr
    return out.stdout.strip().splitlines()


@pytest.mark.parametrize(
    "added",
    [
        "techne#1 r1 to r18 (2026-12-01): the exit code is lost, `os.replace(tmp)` too",
        "Pharos#12 lost 5GB, 12.5% of 1,024 on 2026-12-01 at 2026-12-01T06:30:00+00:00",
        "lost in check_private_names.py",  # a file of techne, without its folder
        "a half-written drain",  # a new compound of public words
        "`rm -rf ~/x` in src/run.py",  # paths the catalog has
        "the gallery",  # a private repo's name that is an ordinary word
        "GIT_DIR && --force -> too",
        "",
    ],
)
def test_an_edit_may_hold_what_is_public_already(world, added):
    assert faults(world, added) == []


@pytest.mark.parametrize(
    ("added", "said"),
    [
        ("the drain\0 skips", "the character U+0000"),
        ("the drain\r skips", "the character U+000D"),
        ("the drain\f skips", "the character U+000C"),
        ("the drain\t skips", "the character U+0009"),
        ("the \x1b[31mdrain", "the character U+001B"),
        ("the drain\u2028 skips", "the character U+2028"),
        ("half\u2011written", "the character U+2011"),
        ("the dr\u0430in", "the character U+0430"),
        ("the \u200bdrain", "the character U+200B"),
        (b"the drain \xff", r"the path '\\xff'"),
        ("in /srv/secretproj/x.py", "the path '/srv/secretproj/x.py'"),
        ("in src/valves/poll_loop.py", "the path 'src/valves/poll_loop.py'"),
        ("in src/ the drain", "the path 'src/'"),
        (r"in c:\drain", "the path"),
        ("`src`/`words`", "the path"),
        ("half/written", "the path 'half/written'"),
        ("in poll_loop.py", "'poll_loop.py'"),
        ("`readValveState`", "'readvalvestate'"),
        ("in quench", "'quench'"),
        ("a hidden-thing", "'hidden-thing'"),  # public words, but a held finding's name
        ("a late-drain", "'late-drain'"),  # the same, cut from an `a/b`
        ("unseen", "'unseen'"),  # only a binary file has it
        ("the vault-tools drain", "the name vault-tools"),
        ("the Vault Tools drain", "the name vault-tools"),
        ("the tool box", "the name ToolBox"),  # a repo of the plan, in another spelling
        ("a drain of Other Co", "the name other-co"),
        ("gallery#3", "the name gallery"),
        ("toolbox#3", "'toolbox#3'"),
        ("elsewhere#3", "'elsewhere#3'"),  # also when a file of techne cites it
        ("1234567 drain", "'1234567'"),
        ("10.0.4.12", "'10.0.4.12'"),
        ("the drain gitleaks:allow", "a `gitleaks:allow` mark"),
    ],
)
def test_an_edit_may_hold_nothing_else(world, added, said):
    found = faults(world, added)
    assert any(said in fault for fault in found), found


def test_a_name_the_catalog_already_has_as_a_word_is_not_a_fault_of_the_edit(world):
    plan(world, held=[], ladder={"a-b": {"prs": ["dict#9"]}})
    assert faults(world, "the drain") == []


def test_a_repo_only_the_ladder_names_is_a_name_too(world):
    plan(world, held=[], ladder={"a-b": {"prs": ["late-drain#9"]}})
    assert faults(world, "a late drain") == ["the name late-drain"]


def test_the_catalog_of_this_repo_breaks_no_rule_of_its_own(world):
    """Or every fold would be refused. ROOT has no git history in mutation.py's scratch copy."""
    (world["repo"] / pub.CATALOG).write_bytes((ROOT / pub.CATALOG).read_bytes())
    git(world["repo"], "commit", "-q", "-am", "the real catalog")
    world["base"] = git(world["repo"], "rev-parse", "HEAD")
    out = run(world, "edit")
    assert (out.returncode, out.stdout.strip()) == (0, ""), out.stderr


def test_an_edit_keeps_the_budget_and_every_class(world):
    for old, new, said in (
        ("budget: 90", "budget: 91", "the budget line must stay <!-- budget: 90 words -->"),
        ("### a-b: A", "### a-b: Another", "the class heading is gone or changed: ### a-b: A"),
    ):
        (world["repo"] / pub.CATALOG).write_text(BEFORE.replace(old, new))
        assert said in run(world, "edit").stdout


def test_a_catalog_that_is_a_link_is_refused(world):
    path = world["repo"] / pub.CATALOG
    path.rename(path.with_suffix(".x"))
    path.symlink_to(path.with_suffix(".x"))
    assert "a link, not a file" in run(world, "edit").stdout


@pytest.mark.parametrize(
    ("line", "usable"),
    [
        ("the drain in src/run/valves.py of techne/pharos", True),
        ("it is half/written, 3/4 of it; use acme/techne", True),
        ("in /home/someone/x.py", False),
        ("under ~/work", False),
        ("in $HOME/work", False),
        ("in /srv", False),
        ("file:notes", False),
        (r"in C:\work", False),
        ("as in src/valves/poll_loop.py", False),  # a held finding's path
        ("as in `readValveState`", False),
        ("as in some-org/some-tool", False),
        ("for vault-tools", False),
    ],
)
def test_which_listed_findings_a_session_gets(world, line, usable):
    plan(world, [line], new_seen_once={}, retired=["x"])
    out = world["tmp"] / "plan-of-the-session" / "plan.json"
    out.parent.mkdir()
    said = run(world, "session-plan", "--out", str(out.parent))
    assert said.stdout.strip() == ("2" if usable else "1"), said.stderr
    got = json.loads(out.read_text())
    assert [i["line"] for i in got["incidents"].get("a-b", [])] == ([line] if usable else [])
    assert "owner" not in out.read_text() and got["retired"] == ["x"]


def test_a_finding_of_another_owners_repo_or_with_a_telling_tag_is_held(world):
    item = {"repo": "techne", "pr": "1", "line": "the drain", "round": 1, "ts": "x"}
    plan(world, held=[], new_classes={
        "half-written": [{**item, "owner": "other"}, {**item, "owner": "ACME"}],
        "vault-tools": [{**item, "owner": ""}],
    }, unknown_slugs={"drain": [{**item, "owner": "", "pr": "fix/vault-tools"}]})  # fmt: skip
    assert run(world, "session-plan", "--out", str(world["tmp"])).stdout.strip() == "1"


def test_a_session_gets_the_newest_prs_of_a_class_and_every_word_it_may_use(world):
    item = {"owner": "", "repo": "techne", "line": "the drain in quench", "round": 1}
    rows = [{**item, "pr": str(n), "ts": f"2026-12-0{n}"} for n in (4, 1, 5, 2, 3)]
    rows += [{**item, "pr": "5", "ts": "2026-12-01"}, {**item, "pr": "fix/x", "ts": "2026-12-09"}]
    (world["tmp"] / "plan.json").write_text(json.dumps({"incidents": {"a-b": rows}}))
    out = world["tmp"] / "out"
    out.mkdir()
    assert run(world, "session-plan", "--out", str(out)).stdout.strip() == "4"
    got = json.loads((out / "plan.json").read_text())
    assert [i["pr"] for i in got["incidents"]["a-b"]] == ["4", "5", "3", "5"]
    assert got["incidents"]["a-b"][0]["not_allowed"] == ["quench"]
    now = len(BEFORE.split())
    assert got["words"] == {"budget": 90, "now": now, "free": 90 - now}
    words = (out / "words.txt").read_text().split("\n")
    assert {"drain", "check_private_names.py", "written"} <= set(words)
    assert not {"quench", "unseen", "5gb;"} & set(words)


OLD_ENTRY = "### a-b: A class\n\n- **Incidents:** techne#1 (2026-10): the drain is lost."
OTHER = "### c-d: A class\n\n- **Incidents:** techne#2 (2026-10): the exit is lost."
THIRD = "### e-f: A class\n\n- **Incidents:** techne#3 (2026-10): the deploy is lost."
HEAD = "<!-- budget: {} words -->\n# Catalog\n\n## Learned"
SINCE = "2026-12-01T00:00:00+00:00"


@pytest.fixture
def three(world):
    """A catalog of three classes with four words free, and a keeper of an edit of it."""
    base = [OLD_ENTRY, OTHER, THIRD]
    count = len("\n\n".join([HEAD, *base]).split())
    head = HEAD.format(count + 4)
    path = world["repo"] / pub.CATALOG
    path.write_text("\n\n".join([head, *base]) + "\n")
    git(world["repo"], "commit", "-q", "-am", "three")
    world["base"] = git(world["repo"], "rev-parse", "HEAD")
    plan(world, ["the drain"], since=SINCE, unknown_slugs={"odd": []}, new_classes={
        "late-exit": [{"owner": "", "repo": "techne", "pr": "4", "line": "late", "round": 1,
                       "ts": "2026-12-01"}]})  # fmt: skip

    def keeper(*parts: str, tests: str = "true", code: int = 0) -> str:
        path.write_text("\n\n".join([head, *parts]) + "\n")
        out = run(world, "keep", "--tests", "bash", "-c", tests)
        assert out.returncode == code, out.stderr
        world["said"] = out.stderr if code else left_out(world, out.stdout.strip())
        text = path.read_text() if code == 0 else ""
        assert text.startswith(head) or code
        return text

    return keeper


def grown(entry: str, words: int) -> str:
    return entry.replace("lost.", "lost" + " late" * words + ".")


def left_out(world, put_back: str = "") -> str:
    """What the PR says of the catalog as it is now; what the next fold reads again is noted."""
    out = run(world, "missed", "--put-back", put_back, "--again", str(world["tmp"] / "again"),
              "--next", str(world["tmp"] / "next"))  # fmt: skip
    assert out.returncode == 0, out.stderr
    return out.stdout


def noted(world) -> dict:
    return json.loads((world["tmp"] / "next").read_text())


def test_each_entry_is_kept_or_put_back_by_itself(world, three):
    text = three(grown(OLD_ENTRY, 1), OTHER.replace("exit", "quench"), grown(THIRD, 1))
    assert pub.entries(text) == {
        "a-b": grown(OLD_ENTRY, 1), "c-d": OTHER, "e-f": grown(THIRD, 1)}  # fmt: skip
    assert "budget was full: c-d. The next fold is offered" in world["said"]
    assert set(noted(world)) == {"c-d", "new: c-d", "new: late-exit", "odd"}
    assert noted(world)["c-d"] == {"since": SINCE, "folds": 1}


def test_an_entry_that_shrinks_makes_room_then_new_classes_come_first(world, three):
    new = "### late-exit: A late exit\n\n- **Incidents:** techne#4 (2026-12): late."
    room = len(new.split()) - 4
    shorter = THIRD.replace("the deploy is lost.", "x").replace("x", "lost.")
    assert room > len(THIRD.split()) - len(shorter.split())  # so the new class does not fit yet
    text = three(grown(OLD_ENTRY, 4), OTHER, shorter, new)
    assert pub.entries(text) == {"a-b": grown(OLD_ENTRY, 4), "c-d": OTHER, "e-f": shorter}
    assert "new classes: 1" in world["said"] and "late-exit" not in world["said"]
    small = new.replace("- **Incidents:** techne#4 (2026-12): late.", "late.")
    text = three(grown(OLD_ENTRY, 4), OTHER, shorter, small)
    assert pub.entries(text) == {"a-b": OLD_ENTRY, "c-d": OTHER, "e-f": shorter, "late-exit": small}
    assert "budget was full: a-b." in world["said"]
    assert set(noted(world)) == {"a-b", "new: a-b", "odd"}


def test_what_an_edit_did_outside_the_entries_is_undone(world, three):
    text = three("## More\n\nthe drain", OLD_ENTRY, grown(OTHER, 1), THIRD.replace("e-f", "e-x"))
    assert pub.entries(text) == {"a-b": OLD_ENTRY, "c-d": grown(OTHER, 1), "e-f": THIRD}
    assert "More" not in text
    assert "e-f, new classes: 1." in world["said"]


def test_an_edit_with_nothing_to_keep_leaves_the_file_as_it_was(world, three):
    three(OLD_ENTRY.replace("drain", "quench"), OTHER, THIRD)
    assert git(world["repo"], "status", "--porcelain", "-uno") == ""


def test_an_edit_made_through_a_link_is_not_written_through_it(world, three):
    path, outside = world["repo"] / pub.CATALOG, world["tmp"] / "outside"
    three(OLD_ENTRY, OTHER, THIRD)
    outside.write_text("mine")
    path.unlink()
    path.symlink_to(outside)
    out = run(world, "keep", "--tests", "true")
    assert out.returncode == 0, out.stderr
    assert outside.read_text() == "mine" and not path.is_symlink()
    assert git(world["repo"], "status", "--porcelain", "-uno") == ""


def test_the_catalog_s_own_tests_judge_each_entry_too(world, three):
    refuses = f"! grep -q 'exit is lost late' {pub.CATALOG}"
    text = three(grown(OLD_ENTRY, 1), grown(OTHER, 1), THIRD, tests=refuses)
    assert pub.entries(text) == {"a-b": grown(OLD_ENTRY, 1), "c-d": OTHER, "e-f": THIRD}
    three(grown(OLD_ENTRY, 1), OTHER, THIRD, tests="exit 2", code=2)
    assert "the catalog tests did not run (2)" in world["said"]


def test_findings_are_offered_three_times_and_then_the_older_ones_no_more(world, three):
    refused = [OLD_ENTRY.replace("drain", "quench"), OTHER, THIRD]
    first = "2026-11-01T00:00:00+00:00"
    (world["tmp"] / "again").write_text(json.dumps({"a-b": {"since": first, "folds": 1}}))
    three(*refused)
    assert noted(world)["a-b"] == {"since": first, "folds": 2}
    (world["tmp"] / "next").rename(world["tmp"] / "again")
    three(*refused)
    assert noted(world)["a-b"] == {"since": SINCE, "folds": 1}
    said = "Without success in 3 folds, so the older findings stay in the ledger only: a-b"
    assert said in world["said"]


def test_a_new_class_without_an_entry_is_counted_and_offered_again(world, three):
    """Also when nothing was refused: the session, or the repair, left it out."""
    path = world["repo"] / pub.CATALOG
    line = "{} new classes without an entry of their own, which the next fold is offered again"
    said = left_out(world)
    assert line.format(1) in said and "late-exit" not in said and "Left as" not in said
    assert noted(world) == {"new: late-exit": {"since": SINCE, "folds": 1}}  # and no tag
    for folds in (2, 1):  # the third fold is the last for the older findings
        (world["tmp"] / "next").rename(world["tmp"] / "again")
        said = left_out(world)
        assert noted(world)["new: late-exit"]["folds"] == folds
        assert ("stay in the ledger only: other names: 1." in said) == (folds == 1)
    (world["tmp"] / "again").unlink()
    path.write_text(path.read_text() + "\n### late-exit: A late exit\n\nlate.\n")
    assert line.format(0) in left_out(world) and noted(world) == {}


def test_the_findings_of_a_new_class_that_are_held_back_are_counted(world, three):
    item = {"pr": "4", "line": "late", "round": 1, "ts": "2026-12-01"}
    rows = [{**item, "owner": "", "repo": "techne"}, {**item, "owner": "other", "repo": "x"}]
    plan(world, held=[], since=SINCE, new_classes={"late-exit": rows})
    assert "- 1 findings not clearly of a repo on the public list" in left_out(world)


def test_a_new_class_has_a_name_of_the_plan(world, three):
    text = three(OLD_ENTRY, OTHER, THIRD, "### late-drain: A drain")
    assert "late-drain" not in text
    (world["repo"] / pub.CATALOG).write_text(text + "\n### late-drain: A drain\n")
    assert "'late-drain' is not a new class of the plan" in run(world, "edit").stdout


def test_no_private_repo_to_recognize_is_no_verdict(world):
    argv = [HOOK_PYTHON, str(SCRIPT), "edit", *options(world), "--private", ""]
    out = subprocess.run(argv, capture_output=True, text=True, check=False)
    assert out.returncode == 2 and not out.stdout and "none can be recognized" in out.stderr


def commit(world, text: str = "the drain\n", message: str = "the drain") -> str:
    (world["repo"] / pub.CATALOG).write_text(BEFORE + text)
    git(world["repo"], "add", "-A")
    git(world["repo"], "commit", "-q", "-m", message)
    return git(world["repo"], "rev-parse", "HEAD")


@pytest.fixture
def judged(world, monkeypatch):
    """Runs `commit` in this process, with SCANNER as the body of gitleaks."""
    load_phylax_hooks(monkeypatch, "secret_scan")

    def call(sha: str, scanner: str = "", **texts: str) -> list[str]:
        tool = world["tmp"] / "bin" / "gitleaks"
        tool.parent.mkdir(exist_ok=True)
        tool.write_text(f"#!/bin/bash\n{scanner}\n")
        tool.chmod(0o755)
        monkeypatch.setenv("PATH", str(tool.parent), prepend=":")
        texts = {"branch": "chore/catalog-fold-2026-12-27", "title": "the drain",
                 "body": "the drain", **texts}  # fmt: skip
        extra = [x for name, text in texts.items() for x in (f"--{name}", text)]
        monkeypatch.setattr(sys, "argv", ["x", "commit", *options(world), "--commit", sha, *extra])
        found: list[str] = []
        monkeypatch.setattr(pub, "print", lambda text: found.extend(text.split("\n")), False)
        code = pub.main()
        assert code == (1 if "".join(found) else 0)
        return [f for f in found if f]

    return call


def test_a_plain_commit_and_its_texts_are_allowed(world, judged):
    assert judged(commit(world)) == []


@pytest.mark.parametrize(
    ("name", "text"),
    [("title", "in quench"), ("body", "the drain\n\nsee vault-tools"), ("body", "x\u2028"),
     ("branch", "chore/catalog-fold-2026-12-27-quench"), ("title", "drain gitleaks:allow")],
)  # fmt: skip
def test_every_text_that_is_sent_follows_the_rule(world, judged, name, text):
    (fault,) = judged(commit(world), **{name: text})[:1]
    assert fault.startswith(f"the {name}: ")


def test_the_message_and_catalog_are_read_back_from_the_commit(world, judged):
    found = judged(commit(world, "in quench\n", "the drain\n\nsee vault-tools"))
    assert "the catalog: line 7: 'quench'" in found
    assert "the message: the name vault-tools" in found


def test_an_empty_text_is_no_verdict(world, judged):
    with pytest.raises(ValueError, match="the body is empty"):
        judged(commit(world), body="\n")


def test_only_one_plain_commit_on_the_base_has_a_verdict(world, judged):
    repo, base = world["repo"], world["base"]
    first = commit(world)
    second = commit(world, "a drain\n")
    with pytest.raises(ValueError, match="is not made on"):
        judged(second)
    tree = git(repo, "rev-parse", f"{first}^{{tree}}")
    merge = git(repo, "commit-tree", tree, "-p", base, "-p", second, "-m", "drain")
    with pytest.raises(ValueError, match="a header this job does not write"):
        judged(merge)
    git(repo, "reset", "-q", "--hard", base)
    with pytest.raises(ValueError, match="more than an edit of the catalog"):
        judged(git(repo, "commit-tree", f"{base}^{{tree}}", "-p", base, "-m", "x"))
    (repo / pub.CATALOG).chmod(0o755)
    with pytest.raises(ValueError, match="more than an edit of the catalog"):
        judged(commit(world))
    git(repo, "reset", "-q", "--hard", base)
    (repo / "words.md").write_text("more\n")
    git(repo, "commit", "-q", "-am", "the drain")  # one file, and not the catalog
    with pytest.raises(ValueError, match="more than an edit of the catalog"):
        judged(git(repo, "rev-parse", "HEAD"))
    git(repo, "reset", "-q", "--soft", base)
    with pytest.raises(ValueError, match="more than an edit of the catalog"):
        judged(commit(world))


def test_a_replaced_object_does_not_hide_what_is_pushed(world):
    """git reads a replacement in the object's place, and pushes the object."""
    sha, repo = commit(world, "in quench\n"), world["repo"]
    good = pub.git(repo, "hash-object", "-w", "--stdin", data=(BEFORE + "the drain\n").encode())
    git(repo, "replace", git(repo, "rev-parse", f"{sha}:{pub.CATALOG}"), good.decode().strip())
    (repo / "plugins" / "phylax").mkdir(parents=True)
    (repo / "plugins" / "phylax" / "hooks").symlink_to(ROOT / "plugins" / "phylax" / "hooks")
    program = world["tmp"] / "bin" / "gitleaks"
    program.parent.mkdir()
    program.write_text("#!/bin/bash\n")
    program.chmod(0o755)
    out = run(world, "commit", "--commit", sha, "--branch", "chore/catalog-fold-2026-12-27",
              "--title", "the drain", "--body", "the drain",
              env={**os.environ, "PATH": f"{program.parent}:{os.environ['PATH']}"})  # fmt: skip
    assert out.stdout.strip() == "the catalog: line 7: 'quench'", out.stderr


def test_a_scan_that_hangs_is_no_verdict(world, judged, monkeypatch):
    scan = sys.modules["secret_scan"]
    monkeypatch.setattr(scan, "SCAN_TIMEOUT", 0.5)
    with pytest.raises(scan.ScanError, match="timed out"):
        judged(commit(world), "exec sleep 30")


def test_a_crash_does_not_end_as_a_refusal(world):
    out = run({**world, "base": "0" * 40}, "edit")
    assert out.returncode == 2 and out.stdout == "" and "no verdict" in out.stderr


def test_the_job_asks_git_for_an_absolute_word_list_path():
    text = (SCRIPT.parent / "foldback.sh").read_text()
    assert "--path-format=absolute --git-path info/private-words" in text
