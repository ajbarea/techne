"""A sister outside workspace_root (`path`) or owned by an organization (`repo`), techne#468.

techne_config.checkout() and techne_config.slug() are the one place a sister's folder and GitHub
repo come from; every reader of the roster asks them. checkout_refusal() guards what removes
branches and worktrees (sisters clean mode), so its matrix covers each kind of wrong path:
missing, a file, a broken link, not a repository, a subfolder, a linked worktree, the same as or
inside another sister's checkout, no GitHub origin, another origin.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import CLEANUP_SCRIPT, HYGIENE_SCRIPT, ROOT, _load, load_hygiene

TC = ROOT / "plugins" / "techne" / "_shared" / "techne_config.py"
SCRIPTS = ROOT / "plugins" / "techne" / "skills" / "sisters" / "scripts"


@pytest.fixture(scope="module")
def tc():
    return _load("techne_config", TC)


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch, tmp_path):
    for key, value in {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
        "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"),
        "GIT_CONFIG_NOSYSTEM": "1",
    }.items():
        monkeypatch.setenv(key, value)


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def repo(path: Path, origin: str | None = "https://github.com/me/x.git") -> Path:
    """A main checkout at PATH with one commit and ORIGIN as its origin URL."""
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    (path / "f").write_text("f")
    git(path, "add", "f")
    git(path, "commit", "-qm", "f")
    if origin:
        git(path, "remote", "add", "origin", origin)
    return path


def gh_url(owner: str, name: str) -> str:
    return f"https://github.com/{owner}/{name}.git"


# --- the roster fields -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path, said",
    [("rel/dir", "must be absolute or start with ~"), ("", "non-empty string"),
     (7, "non-empty string"), ("~nosuchuser-techne/x", "names no home folder")],
)  # fmt: skip
def test_a_bad_path_makes_the_roster_invalid(tc, path, said):
    with pytest.raises(tc.ConfigInvalid, match=said) as exc:
        tc.sisters({"sisters": [{"name": "a", "path": path}]})
    assert "entry 1 (a)" in str(exc.value)


@pytest.mark.parametrize(
    "value", ["a", "a/b/c", "-a/b", "a-/b", "a/..", "a/.", "a b/c", "a/b c", 7, "", "/b", "a/"]
)
def test_a_bad_repo_makes_the_roster_invalid(tc, value):
    with pytest.raises(tc.ConfigInvalid, match='must be "owner/name"'):
        tc.sisters({"sisters": [{"name": "a", "repo": value}]})


@pytest.mark.parametrize("value", ["ldqis/ldqis", "Org-1/re.po_x", "a/b", "my-org/.github"])
def test_a_good_repo_is_owner_and_name(tc, value):
    assert tc.sisters({"sisters": [{"name": "a", "repo": value}]})
    assert tc.slug({}, {"name": "a", "repo": value}) == tuple(value.split("/"))


def test_checkout_is_the_path_else_the_folder_under_the_root(tc, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = {"workspace_root": "/ws", "github_user": "me"}
    assert tc.checkout(cfg, {"name": "a"}) == Path("/ws/a")
    assert tc.checkout(cfg, {"name": "a", "path": "~/elsewhere"}) == tmp_path / "elsewhere"
    assert tc.checkout(cfg, {"name": "a", "path": "/abs/b"}) == Path("/abs/b")
    assert tc.checkout({}, {"name": "a", "path": "/abs/b"}) == Path("/abs/b")
    assert tc.checkout({}, {"name": "a"}) is None


def test_slug_is_the_repo_else_the_user_and_name(tc):
    cfg = {"github_user": "me"}
    assert tc.slug(cfg, {"name": "a"}) == ("me", "a")
    assert tc.slug(cfg, {"name": "a", "repo": "org/b"}) == ("org", "b")
    assert tc.slug({}, {"name": "a"}) is None


def test_matches_by_the_path_and_by_the_repo(tc, tmp_path):
    (tmp_path / "out").mkdir()
    cfg = {"workspace_root": str(tmp_path / "ws"), "github_user": "me"}
    sister = {"name": "a", "path": str(tmp_path / "out"), "repo": "Org/A"}
    assert tc.matches(cfg, sister, {tmp_path / "out"}, None)
    assert not tc.matches(cfg, sister, {tmp_path / "ws" / "a"}, None)
    assert tc.matches(cfg, sister, set(), ("org", "a"))
    # repo replaces github_user/<name>: the user's own slug no longer names this sister
    assert not tc.matches(cfg, sister, set(), ("me", "a"))


# --- checkout_refusal: type x location x state -------------------------------------------------


def roster_of(*entries: dict) -> list[dict]:
    return list(entries)


def refusal(tc, cfg: dict, sister: dict, roster: list[dict] | None = None, **kw) -> str | None:
    return tc.checkout_refusal(cfg, sister, roster if roster is not None else [sister], **kw)


def test_a_main_checkout_with_its_origin_is_accepted(tc, tmp_path):
    ws = tmp_path / "ws"
    repo(ws / "a", gh_url("me", "a"))
    cfg = {"workspace_root": str(ws), "github_user": "me"}
    assert refusal(tc, cfg, {"name": "a"}) is None


def test_a_path_outside_the_root_is_accepted(tc, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    repo(tmp_path / "home" / "homerepo", gh_url("Me", "HomeRepo"))
    cfg = {"workspace_root": str(tmp_path / "ws"), "github_user": "me"}
    assert refusal(tc, cfg, {"name": "homerepo", "path": "~/homerepo"}) is None


def test_an_org_repo_is_accepted_by_its_repo(tc, tmp_path):
    ws = tmp_path / "ws"
    repo(ws / "ldqis", gh_url("ldqis", "ldqis"))
    cfg = {"workspace_root": str(ws), "github_user": "me"}
    assert refusal(tc, cfg, {"name": "ldqis", "repo": "ldqis/ldqis"}) is None
    said = refusal(tc, cfg, {"name": "ldqis"})
    assert said and "has origin ldqis/ldqis, not me/ldqis" in said
    assert 'repo = "ldqis/ldqis"' in said


def test_a_link_to_a_checkout_is_accepted(tc, tmp_path):
    real = repo(tmp_path / "real" / "a", gh_url("me", "a"))
    (tmp_path / "link").symlink_to(real)
    cfg = {"github_user": "me"}
    assert refusal(tc, cfg, {"name": "a", "path": str(tmp_path / "link")}) is None


def test_a_main_checkout_with_a_git_file_is_accepted(tc, tmp_path):
    """`git clone --separate-git-dir` leaves a `.git` file: still the main checkout."""
    src = repo(tmp_path / "src", gh_url("me", "a"))
    dest = tmp_path / "a"
    (tmp_path / "gitdirs").mkdir()
    subprocess.run(
        ["git", "clone", "-q", "--separate-git-dir", str(tmp_path / "gitdirs" / "a.git"),
         str(src), str(dest)], check=True,
    )  # fmt: skip
    git(dest, "remote", "set-url", "origin", gh_url("me", "a"))
    assert (dest / ".git").is_file()
    assert refusal(tc, {"github_user": "me"}, {"name": "a", "path": str(dest)}) is None


def test_a_renamed_repo_is_accepted_through_canonical_only(tc, tmp_path):
    path = repo(tmp_path / "homerepo", gh_url("me", "old-name"))
    cfg = {"github_user": "me"}
    sister = {"name": "homerepo", "path": str(path)}
    assert "has origin me/old-name" in (refusal(tc, cfg, sister) or "")
    renamed = {("me", "old-name"): ("me", "homerepo")}
    asked = []

    def canonical(pair):
        asked.append(pair)
        return renamed.get(pair, pair)

    assert refusal(tc, cfg, sister, canonical=canonical) is None
    # asked only when the two differ as written
    asked.clear()
    path2 = repo(tmp_path / "b", gh_url("me", "b"))
    assert refusal(tc, cfg, {"name": "b", "path": str(path2)}, canonical=canonical) is None
    assert asked == []


@pytest.mark.parametrize(
    "state, said",
    [("missing", "does not exist"), ("file", "is not a folder"),
     ("broken-link", "is a link to a missing folder"), ("plain-folder", "is not a git checkout"),
     ("subfolder", "is not the top of its repository"), ("worktree", "is a linked worktree"),
     ("no-origin", "has no GitHub origin"), ("local-origin", "has no GitHub origin"),
     ("other-origin", "has origin someone/else, not me/a")],
)  # fmt: skip
def test_every_wrong_checkout_is_refused(tc, tmp_path, state, said):
    target = tmp_path / "t"
    if state == "file":
        target.write_text("x")
    elif state == "broken-link":
        target.symlink_to(tmp_path / "gone")
    elif state == "plain-folder":
        target.mkdir()
    elif state == "subfolder":
        repo(tmp_path / "r", gh_url("me", "a"))
        target = tmp_path / "r" / "sub"
        target.mkdir()
    elif state == "worktree":
        main = repo(tmp_path / "r", gh_url("me", "a"))
        git(main, "worktree", "add", "-q", str(target), "-b", "wt")
    elif state == "no-origin":
        repo(target, None)
    elif state == "local-origin":
        repo(target, str(tmp_path / "origin.git"))
    elif state == "other-origin":
        repo(target, gh_url("someone", "else"))
    cfg = {"github_user": "me"}
    said_now = refusal(tc, cfg, {"name": "a", "path": str(target)})
    assert said_now and said in said_now


def test_a_path_that_is_another_sisters_checkout_is_refused_for_both(tc, tmp_path):
    ws = tmp_path / "ws"
    repo(ws / "a", gh_url("me", "a"))
    cfg = {"workspace_root": str(ws), "github_user": "me"}
    a, b = {"name": "a"}, {"name": "b", "path": str(ws / "a"), "repo": "me/a"}
    roster = roster_of(a, b)
    assert "also the checkout of [[sisters]] 'b'" in (refusal(tc, cfg, a, roster) or "")
    assert "also the checkout of [[sisters]] 'a'" in (refusal(tc, cfg, b, roster) or "")


def test_a_path_inside_another_sisters_checkout_is_refused(tc, tmp_path):
    """A clone nested in another sister's folder: never act on it through this entry."""
    ws = tmp_path / "ws"
    repo(ws / "a", gh_url("me", "a"))
    nested = repo(ws / "a" / "vendor" / "b", gh_url("me", "b"))
    cfg = {"workspace_root": str(ws), "github_user": "me"}
    a, b = {"name": "a"}, {"name": "b", "path": str(nested)}
    said = refusal(tc, cfg, b, roster_of(a, b))
    assert said and "is inside the checkout of [[sisters]] 'a'" in said
    assert refusal(tc, cfg, a, roster_of(a, b)) is None  # the outer one is still its own


def test_a_link_into_another_sisters_checkout_is_refused(tc, tmp_path):
    ws = tmp_path / "ws"
    repo(ws / "a", gh_url("me", "a"))
    (tmp_path / "alias").symlink_to(ws / "a")
    cfg = {"workspace_root": str(ws), "github_user": "me"}
    a, b = {"name": "a"}, {"name": "b", "path": str(tmp_path / "alias"), "repo": "me/a"}
    assert "also the checkout of [[sisters]] 'a'" in (refusal(tc, cfg, b, roster_of(a, b)) or "")


def test_no_root_and_no_path_is_refused(tc):
    assert "has no path" in (refusal(tc, {"github_user": "me"}, {"name": "a"}) or "")


def test_a_relative_path_is_refused_by_raising(tc):
    with pytest.raises(tc.ConfigInvalid, match="must be absolute"):
        refusal(tc, {"github_user": "me"}, {"name": "a", "path": "rel"})


def test_the_refusal_ignores_the_callers_git_overrides(tc, tmp_path, monkeypatch):
    """From a git hook GIT_DIR points elsewhere; the check must still read the sister's folder."""
    other = repo(tmp_path / "other", gh_url("someone", "else"))
    path = repo(tmp_path / "a", gh_url("me", "a"))
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    assert refusal(tc, {"github_user": "me"}, {"name": "a", "path": str(path)}) is None


# --- named_checkout: the read-only scripts handed "$WORKSPACE" $SISTERS ------------------------


def write_toml(home: Path, body: str) -> None:
    (home / ".claude").mkdir(parents=True, exist_ok=True)
    (home / ".claude" / "techne.toml").write_text(body)


def test_named_checkout_uses_the_roster_path(tc, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    write_toml(
        tmp_path,
        'github_user = "me"\nworkspace_root = "/elsewhere"\n'
        '[[sisters]]\nname = "h"\npath = "~/h"\n[[sisters]]\nname = "a"\n',
    )
    ws = tmp_path / "ws"
    assert tc.named_checkout(ws, "h") == tmp_path / "h"
    assert tc.named_checkout(ws, "a") == ws / "a"  # the caller's workspace, not the file's
    assert tc.named_checkout(ws, "zzz") == ws / "zzz"


@pytest.mark.parametrize("body", [None, "not = [toml", '[[sisters]]\nname = "h"\npath = "rel"\n'])
def test_named_checkout_falls_back_when_the_roster_is_unusable(tc, tmp_path, monkeypatch, body):
    monkeypatch.setenv("HOME", str(tmp_path))
    if body is not None:
        write_toml(tmp_path, body)
    assert tc.named_checkout(tmp_path / "ws", "h") == tmp_path / "ws" / "h"


@pytest.mark.parametrize("script", ["agents_md.py", "security_floor.py"])
def test_the_read_only_scripts_read_the_path(tmp_path, script):
    """agents_md and security_floor take "$WORKSPACE" NAME...; a `path` sister must be read where
    it is, not as a missing WORKSPACE/NAME."""
    home = tmp_path / "home"
    out = repo(home / "outside", gh_url("me", "outside"))
    (out / "CLAUDE.md").write_text("# rules\n")
    write_toml(
        home,
        f'github_user = "me"\nworkspace_root = "{tmp_path / "ws"}"\n'
        '[[sisters]]\nname = "outside"\npath = "~/outside"\n',
    )
    env = {**os.environ, "HOME": str(home), "TECHNE_GH": "false"}
    run = subprocess.run(
        [sys.executable, str(SCRIPTS / script), str(tmp_path / "ws"), "outside"],
        capture_output=True, text=True, env=env, timeout=60, check=False,
    )  # fmt: skip
    assert "Traceback" not in run.stderr, run.stderr
    assert "no such" not in run.stdout.lower() and "not a git" not in run.stdout.lower()
    assert "outside" in run.stdout


def test_the_read_only_scripts_resolve_through_named_checkout():
    """Each script that takes "$WORKSPACE" NAME... joins them only through named_checkout."""
    for name in ("agents_md.py", "security_floor.py", "citation.py", "branch_protection.py"):
        text = (SCRIPTS / name).read_text()
        assert "tc.named_checkout(workspace," in text, name
        assert "workspace / name" not in text and "workspace / repo" not in text, name


# --- hygiene: the preamble and clean mode -------------------------------------------------------


@pytest.fixture
def hy():
    return load_hygiene("techne_hygiene_468")


def env_of(home: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(HYGIENE_SCRIPT), "--env"],
        env={"HOME": str(home), "PATH": os.environ["PATH"]},
        capture_output=True, text=True, check=False,
    )  # fmt: skip


def test_env_defines_sister_path_and_sister_slug(tmp_path):
    home = tmp_path / "home"
    write_toml(
        home,
        'github_user = "me"\nworkspace_root = "~/w x"\n'
        '[[sisters]]\nname = "a"\n'
        '[[sisters]]\nname = "it\'s"\npath = "~/el se/it\'s"\nrepo = "Org-1/re.po"\n'
        '[[sisters]]\nname = "off"\nstatus = "backburner"\npath = "/off"\n',
    )
    proc = env_of(home)
    assert proc.returncode == 0, proc.stderr
    script = (
        proc.stdout
        + 'for r in $SISTERS; do sister_path "$r"; sister_slug "$r"; done\n'
        + "sister_path off || echo refused-off\nsister_slug '' || echo refused-empty\n"
    )
    for shell in ("bash", "sh"):
        out = subprocess.run([shell, "-c", script], capture_output=True, text=True, check=True)
        assert out.stdout.splitlines() == [
            f"{home}/w x/a",
            "me/a",
            f"{home}/el se/it's",
            "Org-1/re.po",
            "refused-off",
            "refused-empty",
        ], shell


def test_env_refuses_a_relative_path_with_the_setup_pointer(tmp_path):
    home = tmp_path / "home"
    write_toml(
        home, 'github_user = "me"\nworkspace_root = "/w"\n[[sisters]]\nname = "a"\npath = "a"\n'
    )
    proc = env_of(home)
    assert proc.returncode == 1 and proc.stdout == ""
    assert "must be absolute" in proc.stderr and "/techne:setup" in proc.stderr


def roster_home(tmp_path: Path, monkeypatch, hy, body: str) -> Path:
    home = tmp_path / "home"
    write_toml(home, body)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(hy, "TECHNE_TOML", home / ".claude" / "techne.toml")
    monkeypatch.setattr(hy, "canonical_slug", lambda slug: slug)
    return home


def test_load_sisters_resolves_the_path_and_the_repo(hy, tmp_path, monkeypatch):
    home = roster_home(
        tmp_path, monkeypatch, hy,
        f'github_user = "me"\nworkspace_root = "{tmp_path / "ws"}"\n'
        '[[sisters]]\nname = "homerepo"\npath = "~/homerepo"\n'
        '[[sisters]]\nname = "ldqis"\nrepo = "ldqis/ldqis"\n',
    )  # fmt: skip
    repo(home / "homerepo", gh_url("me", "homerepo"))
    repo(tmp_path / "ws" / "ldqis", gh_url("ldqis", "ldqis"))
    targets, me = hy.load_sisters([])
    assert me == "me"
    assert targets == [
        ("homerepo", "me/homerepo", str(home / "homerepo")),
        ("ldqis", "ldqis/ldqis", str(tmp_path / "ws" / "ldqis")),
    ]


def test_a_refused_sister_is_reported_and_never_surveyed(hy, tmp_path, monkeypatch):
    roster_home(
        tmp_path, monkeypatch, hy,
        f'github_user = "me"\nworkspace_root = "{tmp_path / "ws"}"\n'
        f'[[sisters]]\nname = "a"\npath = "{tmp_path / "nowhere"}"\n',
    )  # fmt: skip
    collected = []
    monkeypatch.setattr(hy, "collect", lambda *a, **k: collected.append(a) or [])
    monkeypatch.setattr(hy, "fetch_prs", lambda slug: {})
    targets, me = hy.load_sisters([])
    (target,) = targets
    assert len(target) == 4 and "does not exist" in target[3]
    (found,) = hy.survey(targets, me)
    assert found.error.startswith("refused: ") and "does not exist" in found.error
    assert collected == []
    assert "- error: refused: " in hy.report([found])


def test_apply_skips_a_refused_sister(hy, tmp_path, monkeypatch, capsys):
    roster_home(
        tmp_path, monkeypatch, hy,
        f'github_user = "me"\nworkspace_root = "{tmp_path / "ws"}"\n'
        "[[sisters]]\nname = \"a\"\n",
    )  # fmt: skip
    repo(tmp_path / "ws" / "a", gh_url("someone", "else"))
    monkeypatch.setattr(hy, "collect", lambda *a, **k: pytest.fail("a refused repo was surveyed"))
    monkeypatch.setattr(hy, "execute", lambda *a, **k: pytest.fail("a refused repo was changed"))
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"remove": [{"repo": "a", "kind": "local-branch", "name": "x",
                                            "sha": "0" * 40}]}))  # fmt: skip
    assert hy.apply(plan) == 1
    assert "a: skipped, refused: " in capsys.readouterr().out


def test_auto_reports_a_refused_sister_and_cleans_nothing_in_it(hy, tmp_path, monkeypatch):
    home = roster_home(
        tmp_path, monkeypatch, hy,
        f'github_user = "me"\nworkspace_root = "{tmp_path / "ws"}"\n'
        "[[sisters]]\nname = \"a\"\n",
    )  # fmt: skip
    repo(tmp_path / "ws" / "a", gh_url("someone", "else"))
    monkeypatch.setattr(hy, "collect", lambda *a, **k: pytest.fail("a refused repo was surveyed"))
    monkeypatch.setattr(hy, "execute", lambda *a, **k: pytest.fail("a refused repo was changed"))
    text = hy.clean_targets([str(tmp_path / "ws" / "a")], [], True, home / "log")
    assert "Not cleaned: fix its [[sisters]] entry" in text
    assert "cannot be read" not in text  # named once, by its cause
    assert "- a: " in text and "has origin someone/else, not me/a" in text


# --- cleanup prune: the registered-report refusal follows path and repo ------------------------


def prune(root: Path, home: Path) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["HOME"] = str(home)
    return subprocess.run(
        [sys.executable, str(CLEANUP_SCRIPT), "prune", str(root)],
        capture_output=True, text=True, env=env, timeout=30, check=False,
    )  # fmt: skip


ROADMAP = "# Roadmap\n\n## Next\n\n- a\n\n## Completed\n\n- b\n"


@pytest.mark.parametrize(
    "folder, origin, extra",
    [("out", "https://github.com/me/zzz", 'path = "{out}"\n'),
     ("papers-clone", "https://github.com/lab/papers-2026", 'repo = "lab/papers-2026"\n'),
     ("fork", "https://github.com/someone/papers-2026", 'repo = "lab/papers-2026"\n'),
     ("Papers", "https://github.com/someone/other", 'repo = "lab/elsewhere"\n')],
    ids=["by-path", "by-repo", "by-repo-name-in-a-fork", "by-folder-name"],
)  # fmt: skip
def test_prune_finds_a_registered_report_by_path_or_repo(tmp_path, folder, origin, extra):
    home = tmp_path / "home"
    out = repo(tmp_path / folder, origin)
    (out / "ROADMAP.md").write_text(ROADMAP)
    git(out, "add", "ROADMAP.md")
    git(out, "commit", "-qm", "r")
    write_toml(
        home,
        f'github_user = "me"\nworkspace_root = "{tmp_path / "ws"}"\n'
        f'[[sisters]]\nname = "papers"\nregistered_report = true\n{extra.format(out=out)}',
    )
    proc = prune(out, home)
    # A refusal goes to stderr: only a person or an agent at a terminal reads it, no caller
    # captures stdout alone, and stdout stays the list of what prune would delete.
    assert proc.returncode == 1, proc.stderr
    assert "registered_report" in proc.stderr
    assert proc.stdout == ""


# --- catchup: a bare name ----------------------------------------------------------------------


def test_catchup_resolves_a_bare_name_to_the_path(sw, tmp_path, monkeypatch):
    toml = tmp_path / "techne.toml"
    toml.write_text(
        f'workspace_root = "{tmp_path / "ws"}"\ngithub_user = "me"\n'
        f'[[sisters]]\nname = "h"\npath = "{tmp_path / "h"}"\n'
    )
    monkeypatch.setattr(sw, "TECHNE_TOML", toml)
    assert sw.named_checkout("h") == tmp_path / "h"
    assert sw.named_checkout("other") == tmp_path / "ws" / "other"


# --- repo_kind: a team sister matched by its repo ----------------------------------------------


def test_repo_kind_matches_a_team_sister_by_its_repo(rk, tmp_path):
    toml = tmp_path / "techne.toml"
    toml.write_text(
        f'workspace_root = "{tmp_path / "ws"}"\ngithub_user = "me"\n'
        '[[sisters]]\nname = "site"\nkind = "team"\nrepo = "lab/site"\n'
    )
    entry = rk.sister_entry({tmp_path / "clone"}, ("Lab", "Site"), toml)
    assert entry is not None and entry["name"] == "site"


def test_auto_says_nothing_of_a_sister_not_cloned_here(hy, tmp_path, monkeypatch):
    """A shared roster lists repos one machine never cloned: that is no wrong entry."""
    home = roster_home(
        tmp_path, monkeypatch, hy,
        f'github_user = "me"\nworkspace_root = "{tmp_path / "ws"}"\n'
        '[[sisters]]\nname = "a"\n[[sisters]]\nname = "b"\npath = "~/b"\n',
    )  # fmt: skip
    monkeypatch.setattr(hy, "collect", lambda *a, **k: pytest.fail("a missing repo was surveyed"))
    assert hy.clean_targets([], [], True, home / "log") == ""


@pytest.mark.parametrize("kind", ["subfolder", "worktree"])
def test_a_refused_sister_is_not_cleaned_through_the_session_path(hy, tmp_path, monkeypatch, kind):
    """The hook adds the session's repo; a sister refused as its subfolder or worktree must not
    have that repo cleaned in its place."""
    main = repo(tmp_path / "x", gh_url("me", "x"))
    if kind == "subfolder":
        inner = main / "sub"
        inner.mkdir()
    else:
        inner = tmp_path / "wt"
        git(main, "worktree", "add", "-q", str(inner), "-b", "wt")
    roster_home(
        tmp_path, monkeypatch, hy,
        f'github_user = "me"\nworkspace_root = "{tmp_path / "ws"}"\n'
        f'[[sisters]]\nname = "x"\npath = "{inner}"\n',
    )  # fmt: skip
    targets, _ = hy.auto_targets([str(inner)], [], True)
    assert all(len(t) > 3 for t in targets), targets  # only the refused entry, never ~/x itself
    assert str(main.resolve()) not in {t[2] for t in targets if len(t) == 3}


def test_catchup_keeps_the_root_when_another_entry_is_malformed(sw, tmp_path, monkeypatch):
    toml = tmp_path / "techne.toml"
    toml.write_text(
        f'workspace_root = "{tmp_path / "ws"}"\ngithub_user = "me"\n'
        '[[sisters]]\nname = "bad"\nrepo = "nope"\n'
    )
    monkeypatch.setattr(sw, "TECHNE_TOML", toml)
    monkeypatch.chdir(tmp_path)
    assert sw.named_checkout("foo") == tmp_path / "ws" / "foo"


def test_the_sisters_skill_joins_no_folder_or_slug_by_hand():
    """Every sister folder and GitHub repo in the skill's commands comes from sister_path and
    sister_slug; a hand join ($WORKSPACE/x, $GITHUB_USER/x) misses `path` and `repo`. The only
    lines that may name the old forms are the ones that explain or fall back to the lookups."""
    skill = ROOT / "plugins" / "techne" / "skills" / "sisters"
    bad = [
        f"{doc.name}:{n}: {line.strip()[:80]}"
        for doc in (skill / "SKILL.md", skill / "references" / "checks.md")
        for n, line in enumerate(doc.read_text().splitlines(), 1)
        if ("$GITHUB_USER/" in line or "$WORKSPACE/" in line)
        and "sister_path" not in line
        and "sister_slug" not in line
    ]
    assert bad == []


def test_a_session_in_a_refused_sister_is_not_cleaned_between_sweeps(hy, tmp_path, monkeypatch):
    """sweep=False (inside the interval) still keeps a refused sister's repo out."""
    main = repo(tmp_path / "x", gh_url("someone", "else"))
    roster_home(
        tmp_path, monkeypatch, hy,
        f'github_user = "me"\nworkspace_root = "{tmp_path / "ws"}"\n'
        f'[[sisters]]\nname = "x"\npath = "{main}"\n',
    )  # fmt: skip
    targets, _ = hy.auto_targets([str(main)], [], False)
    assert targets == []


def test_a_bad_entry_elsewhere_does_not_hide_a_sisters_path(tc, sw, tmp_path, monkeypatch):
    """One sister is looked up alone: another entry's relative path must not send catchup or the
    read-only scripts to workspace_root/<name> instead of the sister's own path."""
    toml = tmp_path / "techne.toml"
    toml.write_text(
        f'workspace_root = "{tmp_path / "ws"}"\ngithub_user = "me"\n'
        f'[[sisters]]\nname = "h"\npath = "{tmp_path / "h"}"\n'
        '[[sisters]]\nname = "bad"\npath = "relative/x"\n'
    )
    monkeypatch.setattr(sw, "TECHNE_TOML", toml)
    assert sw.named_checkout("h") == tmp_path / "h"
    assert tc.named_checkout(tmp_path / "w", "h", toml) == tmp_path / "h"
    assert tc.named_checkout(tmp_path / "w", "bad", toml) == tmp_path / "w" / "bad"
    with pytest.raises(tc.ConfigInvalid, match="must be absolute"):
        tc.entry_named(tc.load(toml), "bad", toml)


def test_a_sound_sisters_repo_is_cleaned_between_sweeps(hy, tmp_path, monkeypatch):
    """A refused entry pointing at a linked worktree of a sound sister keeps only itself out."""
    alpha = repo(tmp_path / "ws" / "alpha", gh_url("me", "alpha"))
    git(alpha, "worktree", "add", "-q", str(tmp_path / "ax"), "-b", "ax")
    roster_home(
        tmp_path, monkeypatch, hy,
        f'github_user = "me"\nworkspace_root = "{tmp_path / "ws"}"\n'
        f'[[sisters]]\nname = "alpha"\n[[sisters]]\nname = "ax"\npath = "{tmp_path / "ax"}"\n',
    )  # fmt: skip
    targets, _ = hy.auto_targets([str(alpha)], [], False)
    assert [t[2] for t in targets] == [str(alpha.resolve())]


@pytest.mark.parametrize("second", ["a", "A"])
def test_two_entries_with_one_name_are_refused_by_every_reader(tc, sw, tmp_path, second):
    """Otherwise the shell lookups and clean mode (the last entry) and the Python readers (the
    first) would act on two different folders for one sister."""
    toml = tmp_path / "techne.toml"
    toml.write_text(
        f'workspace_root = "{tmp_path / "ws"}"\ngithub_user = "me"\n'
        f'[[sisters]]\nname = "a"\n[[sisters]]\nname = "{second}"\npath = "{tmp_path / "b"}"\n'
    )
    cfg = tc.load(toml)
    with pytest.raises(tc.ConfigInvalid, match="repeats the name"):
        tc.sisters(cfg, toml)
    with pytest.raises(tc.ConfigInvalid, match="repeats the name"):
        tc.entry_named(cfg, "a", toml)
    assert (
        tc.named_checkout(tmp_path / "w", "a", toml) == tmp_path / "w" / "a"
    )  # read-only: falls back


def test_entry_named_finds_only_its_own_case(tc, tmp_path):
    cfg = {"sisters": [{"name": "A", "path": str(tmp_path)}]}
    assert tc.entry_named(cfg, "A")["name"] == "A"
    assert tc.entry_named(cfg, "a") is None


def test_catchup_stops_on_the_sisters_own_malformed_entry(sw, tmp_path, monkeypatch):
    toml = tmp_path / "techne.toml"
    toml.write_text(
        f'workspace_root = "{tmp_path / "ws"}"\ngithub_user = "me"\n'
        '[[sisters]]\nname = "x"\npath = "code/x"\nrepo = "org/x"\n'
    )
    monkeypatch.setattr(sw, "TECHNE_TOML", toml)
    with pytest.raises(SystemExit, match=r"must be absolute.*Fix that entry"):
        sw.named_checkout("x")


def test_an_entry_still_naming_the_old_repo_is_accepted_through_canonical(tc, tmp_path):
    """The repo was renamed on GitHub and the clone's origin updated; the entry was not."""
    path = repo(tmp_path / "homerepo", gh_url("me", "homerepo"))
    sister = {"name": "homerepo", "path": str(path), "repo": "me/old-name"}
    renamed = {("me", "old-name"): ("me", "homerepo")}
    assert "has origin me/homerepo" in (refusal(tc, {}, sister) or "")
    assert refusal(tc, {}, sister, canonical=lambda p: renamed.get(p, p)) is None


def _pythons() -> list[str]:
    """This interpreter, the system python3 (a SessionStart hook runs on it) and any 3.11 or
    3.12 uv already has: those two raise RuntimeError on a link loop, where 3.13+ do not."""
    found = {sys.executable, *(p for p in ["/usr/bin/python3"] if Path(p).exists())}
    if uv := shutil.which("uv"):
        for version in ("3.11", "3.12"):
            out = subprocess.run(
                [uv, "python", "find", "--no-project", version],
                capture_output=True, text=True, check=False,
            )  # fmt: skip
            if out.returncode == 0 and out.stdout.strip():
                found.add(out.stdout.strip())
    return sorted(found)


SYSTEM_PYTHONS = _pythons()


READERS = """
import contextlib, importlib.util, io, json, sys
from pathlib import Path
shared, hygiene_py, alpha = sys.argv[1:4]
sys.path.insert(0, shared)
import techne_config as tc, cleanup, repo_kind
spec = importlib.util.spec_from_file_location("hygiene", hygiene_py)
hy = sys.modules["hygiene"] = importlib.util.module_from_spec(spec); spec.loader.exec_module(hy)
hy.canonical_slug = lambda slug: slug
cfg = tc.load(tc.techne_toml()); roster = tc.sisters(cfg)
calls = {
    "checkout_refusal": lambda: [tc.checkout_refusal(cfg, s, roster) for s in roster],
    "matches": lambda: [tc.matches(cfg, s, {Path(alpha)}, None) for s in roster],
    "roster_refusal": lambda: cleanup.roster_refusal(Path(alpha)),
    "sister_entry": lambda: repo_kind.sister_entry({Path(alpha)}, ("me", "a"), tc.techne_toml()),
    "load_sisters": lambda: hy.load_sisters([])[0],
    "auto_targets": lambda: hy.auto_targets([alpha], [], True)[0],
    "auto_targets between sweeps": lambda: hy.auto_targets([alpha], [], False)[0],
    "print_env": lambda: hy.print_env(),
}
out = {}
for name, call in calls.items():
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            out[name] = repr(call())
    except BaseException as exc:
        out[name] = "RAISED " + type(exc).__name__ + ": " + str(exc)
print(json.dumps(out))
"""


@pytest.mark.parametrize("python", SYSTEM_PYTHONS)
def test_no_roster_reader_crashes_on_a_path_the_filesystem_cannot_answer_for(tmp_path, python):
    """A link loop (Path.resolve raises on 3.11-3.12) or an unreadable folder in one entry must
    not stop any reader of the others: hygiene's hook would clean nothing, without a word, and
    cleanup and repo_kind would fail for every repo."""
    if subprocess.run(
        [python, "-c", "import sys; sys.exit(sys.version_info < (3, 11))"]
    ).returncode:
        pytest.skip(f"{python} is older than 3.11")
    alpha = repo(tmp_path / "ws" / "alpha", gh_url("me", "alpha"))
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    locked = tmp_path / "locked"
    (locked / "x").mkdir(parents=True)
    home = tmp_path / "home"
    write_toml(
        home,
        f'workspace_root = "{tmp_path / "ws"}"\ngithub_user = "me"\n'
        '[[sisters]]\nname = "alpha"\nstatus = "active"\n'
        f'[[sisters]]\nname = "loop"\nstatus = "active"\npath = "{loop}"\n'
        f'[[sisters]]\nname = "x"\nstatus = "active"\npath = "{locked / "x"}"\n',
    )
    nogh = tmp_path / "bin"
    nogh.mkdir()
    (nogh / "gh").write_text("#!/bin/sh\nexit 1\n")
    (nogh / "gh").chmod(0o755)
    locked.chmod(0)
    try:
        proc = subprocess.run(
            [python, "-I", "-c", READERS, str(TC.parent), str(HYGIENE_SCRIPT), str(alpha)],
            capture_output=True, text=True, check=False,
            env={"HOME": str(home), "PATH": f"{nogh}:{os.environ['PATH']}"},
        )  # fmt: skip
    finally:
        locked.chmod(0o755)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert not [k for k, v in out.items() if v.startswith("RAISED")], out
    refusals = eval(out["checkout_refusal"])  # our own repr of a list of str | None
    assert refusals[0] is None and refusals[1] and refusals[2], refusals


def test_a_nul_byte_in_a_path_is_refused_when_read(tc, tmp_path):
    with pytest.raises(tc.ConfigInvalid, match="NUL"):
        tc.own_path({"name": "a", "path": "/x\0y"})
    with pytest.raises(tc.ConfigInvalid, match="NUL"):
        tc.workspace_root({"workspace_root": "/x\0y"})


def test_a_failing_git_says_why(tc, tmp_path, monkeypatch):
    plain = tmp_path / "ws" / "alpha"
    plain.mkdir(parents=True)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    reason = refusal(tc, {"workspace_root": str(tmp_path / "ws")}, {"name": "alpha"})
    assert reason and reason.startswith(
        f"{plain} is not a git checkout (fatal: not a git repository"
    )


def test_catchup_reads_a_sisters_own_path_when_workspace_root_is_bad(sw, tmp_path, monkeypatch):
    toml = tmp_path / "techne.toml"
    toml.write_text(
        'workspace_root = "relative"\ngithub_user = "me"\n'
        f'[[sisters]]\nname = "h"\npath = "{tmp_path / "h"}"\n'
    )
    monkeypatch.setattr(sw, "TECHNE_TOML", toml)
    assert sw.named_checkout("h") == tmp_path / "h"


@pytest.mark.parametrize(
    "status, names",
    [("active", ["alpha"]), ("archived", ["b"]), ("archived", ["alpha", "b"])],
)
def test_repo_narrows_the_sweep_not_what_stays_refused(hy, tmp_path, monkeypatch, status, names):
    """`--auto --repo NAME --path R`: R's linked worktree is refused entry b, so R stays out
    whether or not b is swept, and whether b is active or named while inactive."""
    alpha = repo(tmp_path / "ws" / "alpha", gh_url("me", "alpha"))
    other = repo(tmp_path / "other", gh_url("me", "other"))
    git(other, "worktree", "add", "-q", str(tmp_path / "b"), "-b", "b")
    roster_home(
        tmp_path, monkeypatch, hy,
        f'github_user = "me"\nworkspace_root = "{tmp_path / "ws"}"\n'
        f'[[sisters]]\nname = "alpha"\n[[sisters]]\nname = "b"\nstatus = "{status}"\n'
        f'repo = "me/other"\npath = "{tmp_path / "b"}"\n',
    )  # fmt: skip
    targets, _ = hy.auto_targets([str(other)], names, True)
    assert str(other.resolve()) not in [t[2] for t in targets]
    assert ("alpha" in names) == (str(alpha.resolve()) in [t[2] for t in targets])


def test_prune_refuses_with_a_reason_on_a_relative_workspace_root(tmp_path):
    home = tmp_path / "home"
    write_toml(home, 'workspace_root = "relative"\ngithub_user = "me"\n')
    root = repo(tmp_path / "r", gh_url("me", "r"))
    (root / "ROADMAP.md").write_text(ROADMAP)
    proc = prune(root, home)
    assert proc.returncode != 0
    assert "Traceback" not in proc.stderr
    assert "the sister roster cannot be read" in proc.stdout + proc.stderr
