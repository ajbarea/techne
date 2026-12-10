"""phylax's block_gh_implicit_repo guard: a gh post that names no repo is refused unless every
remote of the clone names one repo."""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import random
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import HOOK_PYTHON, hook_env, load_phylax_hooks

ROOT = pathlib.Path(__file__).resolve().parent.parent
GUARDS = ROOT / "plugins" / "phylax" / "hooks" / "git_guards.py"
KEY = "block_gh_implicit_repo"
FORK = "https://github.com/me/tool.git"
PARENT = "https://github.com/org/tool.git"


def _git(repo: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def clone(tmp_path: pathlib.Path, remotes: dict[str, str], marks=None, push=None) -> pathlib.Path:
    """A repo with REMOTES (name: url), `gh-resolved` MARKS (name: value) and push URLs PUSH
    (name: url)."""
    repo = tmp_path / "clone"
    repo.mkdir()
    _git(repo, "init", "-q")
    for name, url in remotes.items():
        _git(repo, "remote", "add", name, url)
    for name, value in (marks or {}).items():
        _git(repo, "config", f"remote.{name}.gh-resolved", value)
    for name, url in (push or {}).items():
        _git(repo, "remote", "set-url", "--push", name, url)
    return repo


def refusal(command: str, cwd: pathlib.Path, on=(KEY,), **env: str) -> str | None:
    payload = json.dumps({"cwd": str(cwd), "tool_input": {"command": command}})
    proc = subprocess.run(
        [HOOK_PYTHON, str(GUARDS)],
        input=payload,
        capture_output=True,
        text=True,
        env=hook_env(on, drop=("GH_",), **env),
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    spec = out.get("hookSpecificOutput", {})
    if spec.get("permissionDecision") != "deny":
        return None
    return spec["permissionDecisionReason"]


POSTS = [
    "gh pr create -t T -b B",
    "gh pr new -t T -b B",
    "gh pr comment 3 -b B",
    "gh pr review 3 --approve",
    "gh issue create -t T -b B",
    "gh issue new -t T -b B",
    "gh issue comment 3 -b B",
    "gh pr close 3 --comment B",
    "gh issue close 3 -c B",
    "gh pr reopen 3 -c B",
    "gh pr edit 3 --add-label x",
    "gh pr merge 3 --squash",
    "gh issue edit 3 --add-label x",
    "gh label create x",
    "gh release create v1",
    "gh workflow run ci.yml",
    "gh run rerun 9",
    "gh variable set X --body y",
    "gh repo edit --description x",
    "gh repo delete --yes",
    "gh api repos/{owner}/{repo}/issues/3/comments -f body=hi",
    "gh api -X PATCH repos/:owner/:repo/pulls/3 -f title=t",
    # an argument that only looks like a named repo
    'gh pr comment 3 -b "https://github.com/org/other/pull/9 is related"',
    'gh pr comment 3 -b "-Rather not"',
    "gh pr comment 3 -b https://github.com/org/other/pull/9",
    'gh pr create -R "$UNSET_REPO" -t T -b B',
    'gh pr create -R "" -t T -b B',
    "GH_REPO=me/tool; gh pr create -t T -b B",  # set, never exported: gh does not see it
    "export GH_REPO=me/tool; GH_REPO=; gh pr create -t T -b B",  # still exported, now empty
    "export GH_REPO=me/tool; unset GH_REPO; gh pr create -t T -b B",
    'gh pr comment 3 -b "-R me/tool"',
    'gh pr comment 3 -b "--repo=me/tool"',
    'gh pr create -R me/tool -R "" -t T -b B',  # gh takes the last
    "gh pr create -R $FORK -t T -b B",  # unset
    "gh secret set FOO --body x",
    "gh secret delete FOO",
    "gh discussion create -t T -b B",  # a group this gh may not have is checked too
    "gh some-extension do-something",
    "gh project link 1",  # links a project to the resolved repo
    "gh project unlink 1",
    "gh label create bug -d -Rme/tool",  # -Rme/tool is the description
    "gh release create v1 --notes -Rme/tool",
    "gh pr close 3 -c -Rme/tool",  # -Rme/tool is the closing comment
    "gh prc -t T -b B",  # one word: an alias for any subcommand
    "gh api -X GET -X DELETE repos/{owner}/{repo}/labels/x",  # gh takes the last -X
    "gh pr $ACTION 3 -c -Rme/tool",  # with ACTION=close, -Rme/tool is the comment
    "gh prc -c -Rme/tool",
    "gh pr $ACTION 3 -R me/tool",  # an unknown command: whether it takes -R is unknown
    "gh repo rename new-name",
    "gh repo archive --yes",
    "gh repo deploy-key add key.pub",
    "gh repo autolink create JIRA- https://example.com/<num>",
    "gh api -X DELETE repos/{owner}/{repo}/labels/x",
    "gh api --method=DELETE repos/{owner}/{repo}/labels/x",
    "gh api -XPOST repos/{owner}/{repo}/issues",
    "gh api repos/{owner}/{repo}/issues -F title=x",
    "gh api repos/{owner}/{repo}/issues --input issue.json",
]


@pytest.mark.parametrize("command", POSTS)
def test_a_fork_clone_with_an_upstream_remote_refuses_a_post_with_no_repo(tmp_path, command):
    # gh ranks `upstream` before `origin`, so the post would land on the parent.
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    why = refusal(command, repo)
    assert why and "name github.com/me/tool, github.com/org/tool" in why
    assert fix_for(command) in why


def fix_for(command: str) -> str:
    """The fix a refusal of COMMAND offers, by what gh_commands.json says of the command."""
    words = command.split()
    if words[1] == "api":
        return "prefix it with the repo it is for (origin's: `GH_REPO=github.com/me/tool`)"
    if "$" in words[2] or words[1] in ("prc", "some-extension"):
        return (
            "write the gh command out in full, with `-R` and the repo it is for "
            "(origin's: `-R github.com/me/tool`)"
        )
    if words[1:3] in (["repo", "edit"], ["repo", "delete"], ["repo", "archive"]):
        return "as its argument"
    return "Name the repo it is for with -R (origin's: `-R github.com/me/tool`)"


def test_help_before_a_subcommand_is_read_as_cobra_reads_it(tmp_path):
    # gh's --help is a switch (`gh pr --help merge 3` is merge's help); its -h is no flag
    # there, so cobra takes the next word as its value (`gh pr -h merge 3` is pr's help).
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    assert refusal("gh pr --help merge 3", repo) is None
    assert "`gh pr 3` names no repo" in (refusal("gh pr -h merge 3", repo) or "")


def test_a_subcommand_this_check_cannot_know_is_refused(tmp_path):
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    assert refusal("gh $GROUP create -t T -b B", repo)


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create -R me/tool -t T -b B",
        "gh pr create --repo me/tool -t T -b B",
        "gh pr create --repo=me/tool -t T -b B",
        "gh pr create -Rme/tool -t T -b B",
        "gh -R me/tool pr create -t T -b B",
        "GH_REPO=me/tool gh pr create -t T -b B",
        "export GH_REPO=me/tool; gh pr create -t T -b B",
        "gh repo edit me/tool --description x",
        "gh repo edit https://github.com/me/tool --description x",
        "gh pr create -R https://github.com/me/tool -t T -b B",
        'gh pr create -R "" -R me/tool -t T -b B',
        "FORK=me/tool; gh pr create -R $FORK -t T -b B",
        "gh pr comment https://github.com/org/tool/pull/3/files -b B",
        # a value with a space is never an option, though its option is not in any table
        'gh workflow run ci.yml -R me/tool -f "-R x y"',
        "gh project list",
        "gh project link 1 -R me/tool",
        "gh issue create -R=me/tool -t T -b B",  # pflag drops the = of a joined shorthand
        "gh pr merge 3 -m -R me/tool",  # -m is --merge here, not a value
        "gh pr review 3 -c -R me/tool -b B",  # -c is --comment here, not a value
        "gh pr create --help",
        "gh pr create -h",
        "gh pr help create",
        "gh issue develop 3 --list",
        "gh secret list",
        "gh secret set FOO --org acme --body x",
        "gh variable set X --user --body y",
        "gh repo deploy-key list",
        "gh repo autolink list",
        "gh ruleset list",
        "gh auth status",
        "gh search repos tool",
        "gh at verify x.tgz -o me",  # attestation's alias
        "gh reference",  # a help topic
        "gh environment",
        "gh pr comment https://github.com/org/tool/pull/3 -b B",
        "gh issue comment https://github.com/org/tool/issues/3 -b B",
        "gh pr view 3",
        "gh pr list",
        "gh issue list",
        "gh repo view",
        "gh run list",
        "gh release download v1",
        "gh api repos/{owner}/{repo}/issues",  # a read
        "gh api -X GET repos/{owner}/{repo}/issues -f state=open",
        "gh api repos/me/tool/issues/3/comments -f body=hi",  # names its repo
    ],
)
def test_a_named_repo_or_a_read_passes(tmp_path, command):
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    assert refusal(command, repo) is None


def test_gh_repo_in_the_environment_names_the_repo(tmp_path):
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    assert refusal("gh pr create -t T -b B", repo, GH_REPO="me/tool") is None
    # bash passes a changed or removed exported variable on as changed
    assert refusal("unset GH_REPO; gh pr create -t T -b B", repo, GH_REPO="me/tool")
    assert refusal("GH_REPO=; gh pr create -t T -b B", repo, GH_REPO="me/tool")


def test_a_subcommand_given_as_a_variable_passes_in_a_clone_of_one_repo(tmp_path):
    repo = clone(tmp_path, {"origin": FORK})
    assert refusal('gh pr "$SUB" 3', repo) is None


def test_an_empty_prefix_assignment_names_nothing(tmp_path):
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    assert refusal("GH_REPO= gh pr create -t T -b B", repo)


@pytest.mark.parametrize(
    ("remotes", "marks", "refused"),
    [
        ({"origin": FORK}, {}, False),  # one remote: gh uses it
        ({"origin": FORK}, {"origin": "base"}, False),
        ({"origin": FORK}, {"origin": "ME/Tool"}, False),  # a default naming its own repo
        ({"origin": FORK}, {"origin": "org/tool"}, True),  # a default on the parent
        ({"origin": FORK}, {"origin": "not-a-repo"}, True),
        ({"origin": FORK, "upstream": PARENT}, {"upstream": "base"}, True),  # gh repo fork --clone
        # gh secret, variable and project ignore a default, so it never settles two repos
        ({"origin": FORK, "upstream": PARENT}, {"origin": "base"}, True),
        ({"origin": FORK, "upstream": PARENT}, {"upstream": "me/tool"}, True),
        ({"origin": PARENT, "fork": FORK}, {}, True),  # a clone of the parent with a fork remote
        ({"Origin": PARENT, "fork": FORK}, {}, True),
        ({"a": FORK, "b": PARENT}, {}, True),
        ({"a": FORK, "b": "git@github.com:Me/Tool.git"}, {}, False),  # one repo, two spellings
        ({"origin": FORK, "github": "https://www.github.com/me/tool"}, {}, False),
        ({"origin": "git@github.com:me/tool.git", "upstream": "ssh://git@github.com/ME/tool"},
         {}, False),
        # gh skips a local path or file:// remote
        ({"origin": FORK, "backup": "/srv/b.git"}, {}, False),
        ({"origin": FORK, "backup": "file:///srv/b.git"}, {}, False),
        # a URL with a host but no OWNER/NAME, or one this check does not parse, could be any
        ({"origin": FORK, "odd": "https://github.com/x/me/tool.git"}, {}, True),
        ({"origin": "https://github.com/x/me/tool.git", "zzz": PARENT}, {}, True),
        ({"origin": "https://gitlab.com/me/tool.git", "zzz": "git@github.com://org/tool"},
         {}, True),
        ({"origin": "https://gitlab.com/grp/sub/tool.git"}, {}, False),  # its only remote
        # one OWNER/NAME on two hosts is two repos
        ({"origin": "https://ghe.corp.example/org/tool.git", "upstream": PARENT}, {}, True),
        ({"origin": "https://ghe.corp.example/me/tool.git"}, {"origin": "me/tool"}, False),
        # gh resolves an ssh host through ssh config (here none: corp is corp), https as written
        ({"origin": "https://corp/me/tool.git", "zzz": "git@corp:me/tool.git"}, {}, False),
        ({"origin": "git@gh-me:me/tool.git", "upstream": "git@gh-me:org/tool.git"}, {}, True),
        ({"origin": FORK, "upstream": PARENT}, {"upstream": "not-a-repo"}, True),
    ],
)  # fmt: skip
def test_the_guard_passes_only_a_clone_of_one_repo(tmp_path, remotes, marks, refused):
    repo = clone(tmp_path, remotes, marks)
    assert bool(refusal("gh pr create -t T -b B", repo)) is refused


def test_a_remote_is_read_by_its_fetch_url(tmp_path):
    # gh names a remote's repo by where it fetches from; a push URL elsewhere does not count.
    repo = clone(tmp_path, {"origin": FORK}, push={"origin": PARENT})
    assert refusal("gh pr create -t T -b B", repo) is None


@pytest.mark.parametrize("fetch", ["/srv/mirror.git", "file:///srv/m.git"])
def test_a_local_fetch_url_falls_back_to_the_push_url(tmp_path, fetch):
    repo = clone(tmp_path, {"origin": fetch, "upstream": PARENT}, push={"origin": FORK})
    why = refusal("gh pr create -t T -b B", repo)
    assert why and "github.com/me/tool, github.com/org/tool" in why


def test_the_refusal_names_the_host_and_never_offers_a_default(tmp_path):
    # gh reads a bare OWNER/NAME on its default host, and some commands ignore a default
    repo = clone(tmp_path, {"origin": "https://ghe.corp.example/me/tool.git", "public": PARENT})
    why = refusal("gh pr create -t T -b B", repo)
    assert why and "`-R ghe.corp.example/me/tool`" in why and "set-default me" not in why


def fake_ssh(tmp_path: pathlib.Path, hosts: dict[str, str]) -> str:
    """A PATH whose `ssh -G ALIAS` prints the hostname HOSTS maps ALIAS to (ALIAS itself when
    unlisted, as ssh does with no config entry)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    cases = "".join(f"  {alias}) echo 'hostname {host}' ;;\n" for alias, host in hosts.items())
    ssh = bin_dir / "ssh"
    ssh.write_text(f'#!/bin/sh\ncase "$3" in\n{cases}  *) echo "hostname $3" ;;\nesac\n')
    ssh.chmod(0o755)
    return f"{bin_dir}{os.pathsep}{os.environ['PATH']}"


@pytest.mark.parametrize(
    ("url", "advice"),
    [
        # ssh config maps the alias to github.com, as gh reads it through `ssh -G`
        ("git@gh-me:me/tool.git", "`-R github.com/me/tool`"),
        # an Enterprise host over ssh: a bare OWNER/NAME would name github.com
        ("git@ghe.corp.example:me/tool.git", "`-R ghe.corp.example/me/tool`"),
        ("ssh://git@ssh.ghe.example:22/me/tool", "`-R ssh.ghe.example/me/tool`"),
    ],
)
def test_an_ssh_remote_is_advised_on_the_host_ssh_maps_it_to(tmp_path, url, advice):
    path = fake_ssh(tmp_path, {"gh-me": "ssh.github.com"})
    alias = clone(tmp_path, {"origin": url, "upstream": PARENT})
    assert advice in (refusal("gh pr create -t T -b B", alias, PATH=path) or "")


def test_an_ssh_alias_and_https_naming_one_repo_are_one_repo(tmp_path):
    path = fake_ssh(tmp_path, {"gh-work": "ssh.github.com"})
    one = clone(tmp_path, {"origin": "git@gh-work:me/tool.git", "mirror": FORK})
    assert refusal("gh pr create -t T -b B", one, PATH=path) is None
    (tmp_path / "c").mkdir()
    corp = clone(tmp_path / "c", {"origin": "https://corp/me/tool.git", "z": "git@gh-work:me/tool"})
    assert refusal("gh pr create -t T -b B", corp, PATH=path)  # gh-work is github.com, not corp
    (tmp_path / "f").mkdir()
    two = clone(tmp_path / "f", {"origin": "git@gh-work:me/tool.git", "upstream": PARENT})
    why = refusal("gh pr create -t T -b B", two, PATH=path) or ""
    assert "name github.com/me/tool, github.com/org/tool" in why


def test_an_ssh_alias_ssh_cannot_resolve_names_its_host_as_unknown(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "ssh").write_text("#!/bin/sh\nexit 255\n")
    (bin_dir / "ssh").chmod(0o755)
    alias = clone(tmp_path, {"origin": "git@gh-me:me/tool.git", "upstream": PARENT})
    path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
    why = refusal("gh pr create -t T -b B", alias, PATH=path) or ""
    assert "(origin's: `-R HOST/me/tool (HOST: where ssh host gh-me goes)`)" in why


def test_remotes_of_several_repos_with_no_origin_say_so(tmp_path):
    repo = clone(tmp_path, {"a": FORK, "b": "https://github.com/x/y/z.git"})
    why = refusal("gh pr create -t T -b B", repo)
    assert why and "remote `b` (a URL it cannot read)" in why
    assert "with -R (`-R HOST/OWNER/NAME`)" in why and "origin's" not in why


def test_the_check_follows_cd_into_the_clone(tmp_path):
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    assert refusal(f"cd {repo} && gh pr create -t T -b B", tmp_path)


def test_a_folder_outside_any_repo_passes(tmp_path):
    assert refusal("gh pr create -t T -b B", tmp_path) is None


def test_the_guard_off_or_switched_off_in_the_repo_passes(tmp_path):
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    assert refusal("gh pr create -t T -b B", repo, on=("block_long_bodies",)) is None
    _git(repo, "config", "phylax.blockGhImplicitRepo", "false")
    assert refusal("gh pr create -t T -b B", repo) is None
    # every refusal of this guard reads the switch first, a remote change on the line too
    assert refusal("git remote add y https://github.com/x/y; gh pr comment 5 -b hi", repo) is None
    assert refusal("gh repo set-default org/tool; gh pr comment 5 -b hi", repo) is None
    assert refusal("cd $DIR; gh pr comment 5 -b hi", repo)  # the folder is unknown


def test_a_gh_write_in_a_folder_a_clone_on_the_line_makes_says_so(tmp_path):
    repo = clone(tmp_path, {"origin": FORK})
    why = refusal("gh repo clone me/tool && cd tool && gh pr create -t T -b B", repo) or ""
    assert "a folder a clone earlier in the same command makes" in why


def test_a_refusal_with_an_r_after_an_unreadable_word_says_to_move_it(tmp_path):
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    why = refusal('gh pr merge "$PR" -R me/tool --squash', repo) or ""
    assert "put the -R right after `gh pr merge`" in why


def test_a_switch_given_on_the_line_is_no_repos_choice(tmp_path):
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    inline = (
        "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=phylax.blockGhImplicitRepo GIT_CONFIG_VALUE_0=false"
    )
    assert refusal(f"{inline} gh pr create -t T -b B", repo)


def test_the_switch_reads_its_last_value_as_git_does(tmp_path):
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    glob = tmp_path / "global"
    glob.write_text("[phylax]\n\tblockGhImplicitRepo = false\n")
    _git(repo, "config", "phylax.blockGhImplicitRepo", "true")  # the repo's own wins
    assert refusal("gh pr create -t T -b B", repo, GIT_CONFIG_GLOBAL=str(glob))


def test_the_switch_counts_only_where_the_git_variables_are_known(tmp_path):
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    _git(repo, "config", "phylax.blockGhImplicitRepo", "false")
    assert refusal("GIT_DIR=$X gh pr create -t T -b B", repo)


def test_the_switch_is_read_with_the_git_dir_gh_gets(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a = clone(tmp_path / "a", {"origin": FORK, "upstream": PARENT})
    b = clone(tmp_path / "b", {"origin": FORK, "upstream": PARENT})
    _git(b, "config", "phylax.blockGhImplicitRepo", "false")
    assert refusal(f"GIT_DIR={b}/.git gh pr create -t T -b B", a) is None
    assert refusal(f"GIT_DIR={a}/.git gh pr create -t T -b B", b)


def test_the_switch_is_read_in_the_repo_whose_remotes_gh_reads(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a = clone(tmp_path / "a", {"origin": FORK, "upstream": PARENT})
    b = clone(tmp_path / "b", {"origin": FORK, "upstream": PARENT})
    _git(b, "config", "phylax.blockGhImplicitRepo", "false")
    assert refusal(f"cd {b} && gh pr create -t T -b B", a) is None  # b turned it off
    assert refusal(f"cd {a} && gh pr create -t T -b B", b)  # a did not
    assert refusal(f"gh skill publish {a}", b)
    assert refusal(f"gh skill publish {b}", a) is None


# --- against gh itself ------------------------------------------------------------------------

GH = shutil.which("gh")
NAMES = ("upstream", "github", "origin", "fork", "mirror")  # each drawn in one of three cases
REPOS = ("me/tool", "org/tool", "Org/Tool", "other/tool")
FORMS = (
    "https://github.com/{}.git",
    "git@github.com:{}.git",
    "ssh://git@github.com/{}",
    "https://www.github.com/{}",
)
# What gh logs for the repo it resolved: GraphQL variables (gh issue list, which reads a
# `gh repo set-default` mark) or a REST path (gh variable list, which does not).
QUERIES = {
    ("issue", "list", "-L", "1"): re.compile(r'"owner":"([^"]*)","repo":"([^"]*)"'),
    ("variable", "list"): re.compile(r"Request to https://\S+?/repos/([^/]+)/([^/?]+)/actions/"),
}


def gh_base(repo: pathlib.Path, config: str, args: tuple[str, ...]) -> str | None:
    """The repo gh itself resolves in REPO for ARGS, read from its logged request. A dead proxy
    and a fake token keep it off the network; it is stopped once the request is logged."""
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("GH_")},
        "GH_CONFIG_DIR": config,
        "GH_TOKEN": "fake",
        "GH_DEBUG": "api",
        "HTTPS_PROXY": "http://127.0.0.1:9",
        "HTTP_PROXY": "http://127.0.0.1:9",
        "NO_PROXY": "",
    }
    proc = subprocess.Popen(
        [str(GH), *args],
        cwd=repo,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stderr is not None
        for line in proc.stderr:
            m = QUERIES[args].search(line)
            if m:
                return f"{m.group(1)}/{m.group(2)}"
        return None
    finally:
        proc.kill()
        proc.wait()


# URL spellings gh reads as a repo, or skips, in its own parser (git.ParseURL, ghrepo.FromURL).
URL_SPELLINGS = [
    *(
        "https://github.com/o/r",
        "file://github.com/o/r",
        "//github.com/o/r",
        "//www.github.com/o/r",
    ),
    *("ssh+git://github.com/o/r", "git+ssh://git@github.com/o/r", "git://github.com/o/r"),
    *("http://github.com/o/r", "git+https://github.com/o/r", "github.com:o/r", "/srv/x.git"),
    *("git@github.com:o/r.git", "file:///srv/x.git", "github.com/o/r", "ftp://github.com/o/r"),
    *("ssh://git@github.com:22/o/r", "https://github.com//o/r", "HTTPS://github.com/o/r"),
    *("https://u:p@github.com/o/r.git", "ssh://github.com/o/r.git/", "git@github.com:/o/r"),
    *(
        "FILE://github.com/o/r",
        "file:github.com/o/r",
        "x://github.com/o/r",
        "ftps://github.com/o/r",
    ),
    *("https://github.com/o/r?x=1", "https://github.com/o/r#y", "../o/r", "https://github.com/o"),
    *("https://github.com?x/o/r", "https://github.com#x/o/r", "https://github.com:abc/o/r"),
    *("ssh://git@github.com:abc/o/r", "https://[::1]/o/r", "https://github.com/ow%6Eer/r"),
    *("https://github.com/o/r%2Egit", "https://github.com/o%2Fx/r", "https://github.com/o/r%zz"),
    *("https://github.com:/o/r", "https://:443/o/r", "git@github.com:o/r#frag"),
]


@pytest.mark.skipif(GH is None, reason="no gh")
def test_a_remote_url_reads_as_gh_itself_reads_it(monkeypatch, tmp_path):
    # Whenever gh resolves a repo from a remote's URL, remote_repo names that repo; where gh
    # skips the URL, remote_repo skips it too or counts it unreadable (which refuses).
    (git_checks,) = load_phylax_hooks(monkeypatch, "git_checks")
    config = str(tmp_path / "gh")
    query = ("variable", "list")

    def gh_reads(k_url: tuple[int, str]) -> str | None:
        repo = tmp_path / f"u{k_url[0]}"
        repo.mkdir()
        _git(repo, "init", "-q")
        _git(repo, "remote", "add", "origin", k_url[1])
        return gh_base(repo, config, query)

    with ThreadPoolExecutor(8) as pool:
        seen = list(pool.map(gh_reads, enumerate(URL_SPELLINGS)))
    wrong = [
        (url, got, git_checks.remote_repo(url))
        for url, got in zip(URL_SPELLINGS, seen, strict=True)
        if (got and git_checks.remote_repo(url) != f"github.com/{got.lower()}")
        or (not got and git_checks.remote_repo(url) not in (None, ""))
    ]
    assert not wrong and sum(map(bool, seen)) >= 10, (wrong, seen)


@pytest.mark.skipif(GH is None, reason="no gh")
def test_whenever_the_guard_passes_gh_acts_on_that_repo(monkeypatch, tmp_path):
    # Generated remote layouts, URL spellings, local remotes and set-default marks: whenever
    # the guard lets a command that names no repo through, gh, run without a terminal as
    # Claude runs it, acts on the one repo the guard found, through both of its resolvers.
    (git_checks,) = load_phylax_hooks(monkeypatch, "git_checks")

    rng = random.Random(301)
    passed, refused = [], 0
    for i in range(60):
        names = [n for n in NAMES if rng.random() < 0.5] or ["origin"]
        names = [rng.choice((n, n.capitalize(), n.upper())) for n in names]
        pool = REPOS[:1] if i % 2 else REPOS  # half the layouts are clones of one repo
        remotes: dict[str, str] = {n: rng.choice(FORMS).format(rng.choice(pool)) for n in names}
        local = {n for n in names if rng.random() < 0.15}  # fetches from a path
        for n in local:
            remotes[n] = f"/srv/{n}.git"
        marks = {}
        if rng.random() < 0.4:
            marks[rng.choice(names)] = rng.choice(("base", *pool))
        repo = tmp_path / f"r{i}"
        repo.mkdir()
        _git(repo, "init", "-q")
        for n, url in remotes.items():
            _git(repo, "remote", "add", n, url)
        for n, value in marks.items():
            _git(repo, "config", f"remote.{n}.gh-resolved", value)
        for n in names:
            if n in local or rng.random() < 0.2:
                push = rng.choice(FORMS).format(rng.choice(pool))
                _git(repo, "remote", "set-url", "--push", n, push)
        found = git_checks.implicit_repo(repo)[0]
        if found:
            passed.append((repo, found.partition("/")[2], remotes, marks))
        else:
            refused += found is None
    with tempfile.TemporaryDirectory() as config, ThreadPoolExecutor(8) as pool:
        seen = {
            args: list(pool.map(lambda lay, a=args: gh_base(lay[0], config, a), passed))
            for args in QUERIES
        }
    wrong = [
        (r, m, want, args, s)
        for args, got in seen.items()
        for (_, want, r, m), s in zip(passed, got, strict=True)
        if (s or "").lower() != want
    ]
    assert not wrong and len(passed) >= 15 and refused >= 15, (len(passed), refused, wrong)


# --- the parsers, case by case ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "repo"),
    [
        ("ssh://git@gitlab.example/o/r", "ssh:gitlab.example/o/r"),
        ("SSH://git@gitlab.example/o/r", ""),  # gh reads a scheme it does not know as HOST:PATH
        ("ssh://git@gitlab.example:22/o/r", "ssh:gitlab.example/o/r"),
        ("git+ssh://git@h.example/o/r", "ssh:h.example/o/r"),
        ("ssh+git://h.example/o/r", ""),
        ("file://github.com/o/r", "github.com/o/r"),  # gh reads a host after file:// too
        ("//github.com/o/r", "github.com/o/r"),
        ("ftp://github.com/o/r", "github.com/o/r"),
        ("file:///srv/x.git", None),
        ("https://h.example/o/r", "h.example/o/r"),
        ("ssh://git@ssh.github.com:443/o/r", "github.com/o/r"),
        ("https://github.com/Xavier/toolX", "github.com/xavier/toolx"),
        ("https://github.com//o/r/", "github.com/o/r"),
        ("not: a url", ""),
        ("not a url", None),  # no colon: no host, a path to git, skipped by gh
        ("backup-clone", None),
        ("../mirror", None),
        ("https://github.com/o", ""),
        ("/srv/mirror.git", None),
    ],
)
def test_a_remote_url_reads_as_its_repo(monkeypatch, url, repo):
    (git_checks,) = load_phylax_hooks(monkeypatch, "git_checks")
    assert git_checks.remote_repo(url) == repo


@pytest.mark.parametrize(
    ("args", "parsed"),
    [
        (["-XPOST", "repos/o/r"], ("repos/o/r", [("-X", "POST")])),
        (["-fa", "repos/o/r"], ("repos/o/r", [("-f", "a")])),
        (["--method=POST", "repos/o/r"], ("repos/o/r", [("--method", "POST")])),
        (["-X", "POST", "repos/o/r"], ("repos/o/r", [("-X", "POST")])),
        (["repos/o/r", "-X"], ("repos/o/r", [("-X", "")])),
        (["repos/o/r", "--paginate"], ("repos/o/r", [])),
        (["repos/a/b", "repos/c/d"], ("repos/a/b", [])),
        (["--paginate", "repos/o/r"], ("repos/o/r", [])),
    ],
)
def test_gh_api_reads_its_endpoint_and_value_options(monkeypatch, args, parsed):
    (git_checks,) = load_phylax_hooks(monkeypatch, "git_checks")
    assert git_checks.parse_gh_api(args) == parsed


def test_a_clone_with_no_remote_leaves_gh_to_stop_on_its_own(monkeypatch, tmp_path):
    (git_checks,) = load_phylax_hooks(monkeypatch, "git_checks")
    assert git_checks.implicit_repo(clone(tmp_path, {})) == ("", "", "")


def test_a_remote_url_with_a_blank_is_read_by_its_last_word_as_gh_reads_it(monkeypatch, tmp_path):
    # gh's remoteRE takes the URL as the last word before `(fetch)`.
    (git_checks,) = load_phylax_hooks(monkeypatch, "git_checks")
    repo = clone(tmp_path, {"origin": "https://github.com/me/my tool.git"})
    assert git_checks.implicit_repo(repo) == ("", "", "")  # `tool.git`: no host, skipped
    (tmp_path / "t").mkdir()
    tab = clone(tmp_path / "t", {"origin": "https://github.com/me/my\ttool.git"})
    assert git_checks.implicit_repo(tab) == ("", "", "")
    (tmp_path / "two").mkdir()
    two = clone(tmp_path / "two", {"a": "/srv/x https://github.com/org/tool", "b": FORK})
    why = git_checks.implicit_repo(two)[1]
    assert "github.com/me/tool, github.com/org/tool" in why


def test_a_local_fetch_url_with_an_unreadable_push_url_still_counts(tmp_path):
    repo = clone(
        tmp_path,
        {"origin": FORK, "m": "/srv/mirror.git"},
        push={"m": "https://github.com/x/me/tool.git"},
    )
    assert "remote `m` (a URL it cannot read)" in (refusal("gh pr create -t T -b B", repo) or "")


def test_a_remote_with_a_push_url_alone_or_no_url_still_counts(tmp_path):
    (tmp_path / "a").mkdir()
    repo = clone(tmp_path / "a", {"origin": FORK})
    _git(repo, "config", "remote.p.pushurl", PARENT)
    assert "github.com/org/tool" in (refusal("gh pr create -t T -b B", repo) or "")
    (tmp_path / "b").mkdir()
    repo = clone(tmp_path / "b", {"origin": FORK})
    _git(repo, "config", "remote.q.fetch", "+refs/heads/*:refs/remotes/q/*")
    assert "remote `q` (a URL it cannot read)" in (refusal("gh pr create -t T -b B", repo) or "")


@pytest.mark.parametrize(
    ("remotes", "marks"),
    [
        ({"origin": FORK}, {"origin": "org tool"}),  # a mark is its whole value, spaces and all
        ({"origin": "https://github.com/x/me/tool.git"}, {"origin": ""}),  # an unreadable remote
    ],
)
def test_a_mark_that_cannot_name_the_one_remote_refuses(tmp_path, remotes, marks):
    assert refusal("gh pr create -t T -b B", clone(tmp_path, remotes, marks))


def test_the_refusal_says_what_gh_would_weigh_and_never_suggests_an_unreadable_origin(tmp_path):
    repo = clone(tmp_path, {"origin": "https://github.com/x/me/tool.git", "b": FORK})
    why = refusal("gh pr create -t T -b B", repo) or ""
    assert "`gh pr create` names no repo" in why
    assert "so which one gh acts on depends on its remote order, `gh repo set-default`" in why
    assert "with -R (`-R HOST/OWNER/NAME`)" in why and "origin's" not in why


@pytest.mark.parametrize(
    ("command", "says"),
    [
        (
            "gh repo archive --yes",
            "the repo it is for as its argument (origin's: `gh repo archive github.com/me/tool`)",
        ),
        ("gh repo edit --description x", "(origin's: `gh repo edit github.com/me/tool`)"),
        (
            "gh skill publish",
            "to. It reads its repo from that folder's remotes: publish from a clone of one repo",
        ),
    ],
)
def test_a_write_with_no_r_reads_no_gh_repo_and_the_refusal_says_how(tmp_path, command, says):
    # gh reads GH_REPO only where it takes -R, so following -R or GH_REPO advice here would
    # still act on the parent.
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    why = refusal(command, repo) or ""
    assert says in why and "-R github.com/me/tool" not in why
    assert refusal(f"GH_REPO=github.com/me/tool {command}", repo)
    assert refusal(f"export GH_REPO=github.com/me/tool; {command}", repo)
    assert refusal(command, repo, GH_REPO="github.com/me/tool")


def test_a_repo_write_named_by_its_argument_passes(tmp_path):
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    assert refusal("gh repo archive me/tool --yes", repo) is None


def test_the_denial_log_names_this_guard(tmp_path):
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    state = tmp_path / "state"
    assert refusal("gh pr create -t T -b B", repo, XDG_STATE_HOME=str(state))
    rows = [json.loads(line) for line in (state / "phylax" / "denied-calls.jsonl").open()]
    assert [r["guard"] for r in rows] == [KEY]


@pytest.mark.parametrize(
    ("command", "refused", "env"),
    [
        ("gh pr create -a -R me/tool -t T -b B", True, {}),  # -R is -a's value
        ("gh pr create -t T -b B -R", True, {}),  # -R with no value names nothing
        ("gh pr create -Rx/tool -t T -b B", False, {}),
        ("gh pr create -Rx -t T -b B", True, {"GH_REPO": "me/tool"}),  # -R wins over GH_REPO
        ("GH_REPO=x=y gh pr create -t T -b B", True, {"GH_REPO": "me/tool"}),
        ("X=a=b gh pr create -t T -b B", True, {}),
        ("export FOO; gh pr create -t T -b B", True, {}),
        # unset drops the export: the plain assignment after it never reaches gh
        (
            "export GH_REPO=me/tool; unset GH_REPO; GH_REPO=me/tool; gh pr create -t T -b B",
            True,
            {},
        ),
        ("gh pr create -t T -R me/tool -b B", False, {}),  # -R after another option's value
        ("gh pr create -t 'a b' -R me/tool", False, {}),  # and after a quoted one
        ("gh pr merge https://github.com/me/tool/pull/3", False, {}),
        ("gh pr create -t T -b B -l bug", True, {}),  # -l is pr create's --label
        ("gh issue develop 3", True, {}),
        ("gh issue develop 3 -l", False, {}),
        ("gh issue develop 3 --list", False, {}),
        ("gh mystery help", False, {}),  # help only reads, in a group this check does not know
        ("gh secret set X --org=myorg -b v", False, {}),
        ("gh repo deploy-key ls", False, {}),
        ("gh repo deploy-key -- list", False, {}),
        ("gh repo autolink view 1", False, {}),
        ("gh repo deploy-key", False, {}),  # the group alone prints its help
        # Options are read as gh reads them (pflag), wherever they sit.
        ("gh -d -Rme/tool label create x", True, {}),  # -d is create's --description
        ("gh -b -Rme/tool pr comment 3", True, {}),  # -b is comment's --body
        ("gh label create x -fd -Rme/tool", True, {}),  # --force, then --description's value
        ("gh pr merge 3 -sb -Rme/tool", True, {}),  # --squash, then --body's value
        ("gh label create -- -Rme/tool", True, {}),  # after --, an argument
        ("gh workflow run ci.yml -f -Rme/tool", True, {}),  # -f is run's --raw-field
        # A nested group's subcommand is found as cobra finds it: past an option's value.
        ("gh repo deploy-key -t list add key.pub", True, {}),
        ("gh repo deploy-key --title view add key.pub", True, {}),
        ("gh repo deploy-key '' list", False, {}),  # cobra skips an empty word
        ("gh issue artifact list 3", False, {}),
        ("gh issue artifact create 3", True, {}),
        # gh 2.105 groups: event only reads; skill writes only on publish; repo read-*.
        ("gh event listen --resource https://github.com/org/tool/pull/1", False, {}),
        ("gh skill list", False, {}),
        ("gh skill publish", True, {}),
        ("gh repo read-file README.md", False, {}),
        ("gh repo read-dir docs", False, {}),
        # A word is read as bash hands it to gh: a variable may hold an option.
        ('D=-d; gh label create x "$D" -Rme/tool', True, {}),
        ("D=-d; gh label create x ${D} -Rme/tool", True, {}),
        ('gh label create x "$UNKNOWN" -Rme/tool', True, {}),  # may be an option
        ('R=me/tool; gh pr create -t T -b B -R "$R"', False, {}),
        ('D=x; gh label create "$D" -Rme/tool', False, {}),
        # -R is read only up to a word whose value is unknown, grouped options too.
        ('X=$(printf %s -d); gh label create x "$X" -fRme/tool', True, {}),
        ("gh label create x `printf %s -d` -Rme/tool", True, {}),
        ('gh label create x -R "$UNKNOWN" me/tool', True, {}),
        # cobra stops at --, so no subcommand follows it; the guard reads one and refuses.
        ("gh pr -- create -t T -b B", True, {}),
        ("gh label create xd -Rme/tool", False, {}),  # an argument's letters are no options
        ("gh pr create -d=t -Rme/tool -b B", False, {}),  # -d=t ends that word's options
        ("gh pr create -R=x/tool -t T -b B", False, {}),  # gh drops the = of -R=
        ("R=me/tool; GH_REPO=$R gh pr create -t T -b B", True, {}),
        ("gh issue create -t GH_REPO=me/tool -b B", True, {}),  # an argument, not its env
        ("gh pr update-branch -c -R me/tool", False, {}),  # -c takes a value only in close
        # A -R or GH_REPO before a word whose value is unknown still names the repo.
        ('gh pr create -R me/tool -t T -b "$UNKNOWN"', False, {}),
        ('GH_REPO=me/tool gh pr create -t T -b "$UNKNOWN"', False, {}),
        # A word with a space is an argument, even after an option no table lists.
        ('gh pr create -t T -b B -R me/tool --no-such-option "-R x y"', False, {}),
        # Per-command facts come from gh's own help (gh_commands.json).
        ("gh repo edit -h https://x.dev", True, {}),  # -h is --homepage in repo edit
        ("gh repo edit --add-topic -Rme/tool", True, {}),  # -Rme/tool is the topic
        # repo edit takes no -R: gh stops on the unknown flag, so nothing is edited
        ("gh repo edit -R me/tool --description x", False, {}),
        ("gh repo edit --description x", True, {}),
        ("gh repo edit --description x me/tool", False, {}),  # the repo, after an option
        ("gh pr comment -b hi https://github.com/me/tool/pull/1", False, {}),
        ('U=https://github.com/me/tool/pull/1; gh pr comment "$U" -b hi', False, {}),
        ('gh pr create -R "" -t T -b B', False, {"GH_REPO": "me/tool"}),  # gh reads GH_REPO
        ('gh pr create -R "" -t T -b B', True, {}),
        # Variables set in a body that may never run, or by a form not followed.
        ("GH_REPO=me/tool; if false; then export GH_REPO; fi; gh pr create -t T -b B", True, {}),
        ("while false; do export GH_REPO=me/tool; done; gh pr create -t T -b B", True, {}),
        ("if true; then :; fi; export GH_REPO=me/tool; gh pr create -t T -b B", True, {}),
        ('R=me/tool; unset R; gh pr create -R "$R" -t T -b B', True, {}),
        ("export A GH_REPO=me/tool; gh pr create -t T -b B", True, {}),
        ("source env.sh; gh pr create -t T -b B", True, {"GH_REPO": "me/tool"}),
        ('read -r R < f; gh pr create -R "$R" -t T -b B', True, {}),
        ("A=archive; GH_REPO=me/tool gh repo $A --yes", True, {}),  # unknown: GH_REPO unread
        ("gh prc -R me/tool", True, {}),  # an alias: whether it takes -R is unknown
        ("GH_REPO=me/tool gh api -X POST repos/{owner}/{repo}/issues", False, {}),
        ("gh pr create -h", False, {}),
        ("gh pr create -h=false -t T -b B", True, {}),  # a switch set off is no help
        ("gh issue develop 3 --list=false", True, {}),
        ("gh repo deploy-key add key.pub -R me/tool", False, {}),
        ("gh repo deploy-key", False, {}),  # a group alone prints its help
        # GH_REPO counts only for a command the table knows reads it.
        ('GH_REPO=me/tool gh repo "$SUB" --yes', True, {}),
        ("GH_REPO=me/tool gh ra --yes", True, {}),  # an alias
        ('G=repo; GH_REPO=me/tool gh "$G" archive --yes', True, {}),
        # A quoted word stays one word whatever it holds, so a -R after it still counts.
        ("gh pr create -t T -b 'costs $5 today' -R me/tool", False, {}),
        (
            "gh pr create -t T --body \"$(cat <<'EOF'\ncosts $5 $HOME\nEOF\n)\" -R me/tool",
            False,
            {},
        ),
        ('gh pr create -t T -b "$(cat notes.md)" -R me/tool', False, {}),
        # in a value's place it is read as that value (quoting is lost; quoted is the norm)
        ("gh pr create -t T -b $UNSET_WORD -R me/tool", False, {}),
        # gh api: an endpoint or method in a variable, and placeholders in -F values.
        ("E='repos/{owner}/{repo}/labels'; gh api -X POST \"$E\" -f name=x", True, {}),
        ('gh api -X POST "$UNSET_EP" -f name=x', True, {}),
        ("gh api -X POST repos/$UNSET_O/$UNSET_R/labels -f name=x", True, {}),
        ('gh api -X "$UNSET_M" repos/{owner}/{repo}/labels', True, {}),
        ('gh api "$UNSET_EP"', True, {}),  # quoted or not is lost: it may hold -X POST
        ("gh api -iXPOST repos/{owner}/{repo}/labels", True, {}),
        ("gh api graphql -F owner='{owner}' -f query='mutation{x}'", True, {}),
        ("gh api graphql -F o=':owner' -f query='mutation{x}'", True, {}),
        ("gh api graphql -F owner='{owner}' -F query=@q.graphql", True, {}),
        ("gh api graphql -F owner='{owner}' -f query='query A {x} mutation B {y}'", True, {}),
        ("gh api graphql -F owner='{owner}' -f query='query($owner:String!){x}'", False, {}),
        ("gh api graphql -f owner='{owner}' -f query='mutation{x}'", False, {}),  # -f: raw
        ("gh api graphql -F owner=@file -f query='mutation{x}'", False, {}),  # read from file
        ("gh api repos/me/tool/labels -F name='{owner}'", True, {}),
        # A value spelled as an option is that option's value.
        ("gh issue comment 3 -b --help", True, {}),
        ("gh issue comment 3 -b -h", True, {}),
        ("gh variable set X -b -o", True, {}),
        ("gh secret set X -b -u", True, {}),
        ("gh secret set X -oORG -b y", False, {}),
        ("gh issue develop 3 -n -l", True, {}),
        ("gh label create -- -Rme/tool", True, {}),
        # Exports bash never hands gh.
        ("export GH_REPO=me/tool | cat; gh pr create -t T -b B", True, {}),
        ("export GH_REPO=me/tool & gh pr create -t T -b B", True, {}),
        ("false && export GH_REPO=me/tool; gh pr create -t T -b B", True, {}),
        ("true || export GH_REPO=me/tool && gh pr create -t T -b B", True, {}),
        ("cd . && export GH_REPO=me/tool && gh pr create -t T -b B", False, {}),
        ("cd . && export GH_REPO=me/tool || gh pr create -t T -b B", True, {}),
        ("export GH_REPO=me/tool && gh pr create -t T -b B", False, {}),
        ("(export GH_REPO=me/tool); gh pr create -t T -b B", True, {}),
        ("export GH_REPO=me/tool; gh pr create -t T -b B | cat", False, {}),
        ("export -n GH_REPO; gh pr create -t T -b B", True, {"GH_REPO": "me/tool"}),
        ("R=me/tool; export -n R GH_REPO; gh pr create -t T -b B", True, {"GH_REPO": "me/tool"}),
        # A variable a skipped command may have left unset names no repo.
        ("false && R=me/tool; GH_REPO=$R gh pr create -t T -b B", True, {}),
        ('false && R=me/tool; gh pr create -R "$R" -t T -b B', True, {}),
        ("false && R=me/tool; export GH_REPO=$R; gh pr create -t T -b B", True, {}),
        ("false || R=me/tool && GH_REPO=$R gh pr create -t T -b B", True, {}),
        ("false && R=me/tool; R=me/tool; GH_REPO=$R gh pr create -t T -b B", True, {}),
        ('cd . && R=me/tool && gh pr create -R "$R" -t T -b B', False, {}),
        ("R=me/tool && GH_REPO=$R gh pr create -t T -b B", True, {}),
        ('(false && R=me/tool); R=me/tool; gh pr create -R "$R" -t T -b B', False, {}),
        # What the words before gh do to its environment.
        ("env -u GH_REPO gh pr create -t T -b B", True, {"GH_REPO": "me/tool"}),
        ("env --unset=GH_REPO gh pr create -t T -b B", True, {"GH_REPO": "me/tool"}),
        ("env -i gh pr create -t T -b B", True, {"GH_REPO": "me/tool"}),
        ("env - gh pr create -t T -b B", True, {}),
        ("env -i GH_REPO=me/tool gh pr create -t T -b B", False, {}),
        ("GH_REPO=me/tool env -i gh pr create -t T -b B", True, {}),
        ("sudo gh pr create -t T -b B", True, {"GH_REPO": "me/tool"}),
        ("sudo -E gh pr create -t T -b B", False, {"GH_REPO": "me/tool"}),
        ("sudo --preserve-env=GH_REPO gh pr create -t T -b B", False, {"GH_REPO": "me/tool"}),
        ("sudo --preserve-env=PATH gh pr create -t T -b B", True, {"GH_REPO": "me/tool"}),
        ("GH_REPO+=x gh pr create -t T -b B", True, {"GH_REPO": "me/tool"}),
        ("sudo -E env -u GH_REPO gh pr create -t T -b B", True, {"GH_REPO": "me/tool"}),
    ],
)
def test_how_a_command_names_its_repo_or_acts_on_none(tmp_path, command, refused, env):
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    assert bool(refusal(command, repo, **env)) is refused


def test_declare_x_of_git_dir_is_read_as_unknown(tmp_path):
    repo = clone(tmp_path, {"origin": FORK})
    why = refusal("declare -x GIT_DIR=/x/.git; gh pr create -t T -b B", repo) or ""
    assert "-R OWNER/REPO" in why


def test_the_gh_guard_parses_nothing_while_it_is_off(monkeypatch, tmp_path):
    (git_checks,) = load_phylax_hooks(monkeypatch, "git_checks")
    monkeypatch.delenv("CLAUDE_PLUGIN_OPTION_" + KEY.upper(), raising=False)
    monkeypatch.setattr(git_checks, "gh_table", lambda: 1 / 0)
    guards = git_checks.Guards([])
    tokens = git_checks.tokenize("gh pr create -t T -b B")
    guards.run(git_checks.split_subcommands(tokens), clone(tmp_path, {"origin": FORK}))
    assert not guards.errors and not guards.verdict.denies


def test_gh_reads_the_remotes_of_the_clone_its_git_dir_names(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    fork = clone(tmp_path / "a", {"origin": FORK, "upstream": PARENT})
    one = clone(tmp_path / "b", {"origin": FORK})
    git_dir = fork / ".git"
    assert refusal(f"GIT_DIR={git_dir} gh pr create -t T -b B", one)
    assert refusal(f"export GIT_DIR={git_dir}; gh pr create -t T -b B", one)
    assert refusal("gh pr create -t T -b B", one, GIT_DIR=str(git_dir))
    assert refusal("env -u GIT_DIR gh pr create -t T -b B", one, GIT_DIR=str(git_dir)) is None
    assert refusal(f"GIT_DIR={one / '.git'} gh pr create -t T -b B", fork) is None
    why = refusal('GIT_DIR="$(mktemp -d)" gh pr create -t T -b B', one) or ""
    assert "-R OWNER/REPO" in why


def test_several_gh_writes_in_one_command_read_the_remotes_once(monkeypatch, tmp_path):
    (git_checks,) = load_phylax_hooks(monkeypatch, "git_checks")
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_" + KEY.upper(), "true")
    calls = []
    real = git_checks.implicit_repo
    monkeypatch.setattr(git_checks, "implicit_repo", lambda *a: calls.append(a) or real(*a))
    repo = clone(tmp_path, {"origin": FORK})
    guards = git_checks.Guards([])
    tokens = git_checks.tokenize("gh pr comment 1 -b x && gh pr comment 2 -b y; gh pr close 3")
    guards.run(git_checks.split_subcommands(tokens), repo)
    assert len(calls) == 1 and not guards.verdict.denies


def test_skill_publish_reads_the_remotes_of_the_folder_it_is_given(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    fork = clone(tmp_path / "a", {"origin": FORK, "upstream": PARENT})
    one = clone(tmp_path / "b", {"origin": FORK})
    assert refusal(f"gh skill publish {fork} --tag v1", one)
    assert refusal(f"gh skill publish {os.path.relpath(fork, one)}", one)
    assert refusal(f"gh skill publish {one} --tag v1", fork) is None
    assert refusal("gh skill publish --tag v1", one) is None
    assert "a folder this check cannot know" in (refusal('gh skill publish "$DIR"', one) or "")


@pytest.mark.skipif(shutil.which("gh") is None, reason="gh is not installed")
def test_the_command_table_is_what_the_installed_gh_says():
    """gh_commands.json is built from `gh --help`; a gh whose commands or options differ fails
    here, whatever its version, until the table is rebuilt with scripts/gh_commands.py."""
    proc = subprocess.run(
        ["uv", "run", "python", str(ROOT / "scripts" / "gh_commands.py"), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.parametrize(
    ("command", "refused"),
    [
        ("cd ../one && gh pr create -t T -b B", False),  # gh runs only where the cd took it
        ("cd ../one; gh pr create -t T -b B", False),  # a cd into a folder that exists runs
        ("cd ../one || true; gh pr create -t T -b B", True),
        ("false && cd ../one; gh pr create -t T -b B", True),  # a skipped cd
        ("true || cd ../one; gh pr create -t T -b B", True),
        ("cd . && false && cd ../one; gh pr create -t T -b B", True),
        ("cd ../one && cd . ; gh pr create -t T -b B", False),
        ("if true; then cd ../one; fi; gh pr create -t T -b B", True),
        ("{ cd ../one; }; gh pr create -t T -b B", True),  # read as a body, as after `&&`
        ("f() { cd ../one; }; gh pr create -t T -b B", True),  # a function body may not
        ("function f { cd ../one; }; gh pr create -t T -b B", True),  # never called
        ("(case x in y) cd ../one;; esac; gh pr create -t T -b B)", True),
        ("case x in y|(z)) cd ../one;; esac; gh pr create -t T -b B", True),
        ("cd ../one; true || cd .; cd -; gh pr create -t T -b B", True),
        ("pushd ../one; true || pushd .; popd; gh pr create -t T -b B", True),
        ("pushd ../one; pushd; gh pr create -t T -b B", True),  # pushd swaps back
        ("cd ../one extra; gh pr create -t T -b B", True),  # bash refuses extra words
        ("true || cd ../one; cd sub; gh pr create -t T -b B", True),
        ('for r in a b; do (cd "$r" && gh issue create -t T -b B); done', True),
        ('cd "$(git rev-parse --show-toplevel)" && gh pr create -t T -b B', True),
        ("HOME=../one; cd; gh pr create -t T -b B", True),
        ("eval 'cd ../one'; gh pr create -t T -b B", True),
        ("cd ../one; eval 'cd -'; gh pr create -t T -b B", True),
        ("false && eval 'cd ../one; gh pr create -t T -b B'", True),
        ("source x.sh; cd ../one; gh pr create -t T -b B", True),
        ("source .venv/bin/activate && cd ../one && gh pr create -t T -b B", True),  # no file
        ("cd ../one; (pushd ..; pushd ../one); popd; gh pr create -t T -b B", True),
        ("(pushd ../one); popd; gh pr create -t T -b B", True),
        ("cd ../one || exit; cd ../one && gh pr create -t T -b B", True),
        ("cd ../one && (gh pr create -t T -b B)", True),
        ("false && cd ../one && (:); gh pr create -t T -b B", True),
        ("(cd ../one); gh pr create -t T -b B", True),  # a subshell's cd stays in it
    ],
)
def test_a_cd_bash_may_skip_leaves_the_fork_clone_checked(tmp_path, command, refused):
    fork = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    one = tmp_path / "one"
    one.mkdir()
    _git(one, "init", "-q")
    _git(one, "remote", "add", "origin", FORK)
    assert bool(refusal(command, fork)) is refused


def test_a_set_in_a_brace_group_or_function_body_is_doubted(tmp_path):
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    assert refusal("f() { export GH_REPO=me/tool; }; gh pr create -t T -b B", repo)


def hooks(monkeypatch):
    (git_checks,) = load_phylax_hooks(monkeypatch, "git_checks")
    return git_checks


def run_in_process(monkeypatch, command: str, cwd: pathlib.Path, git_checks=None, **env: str):
    """The guard's run of COMMAND in this process (in GIT_CHECKS, a module a test patched), with
    the guard on and ENV set: its Guards, so a test reads the verdict and any error raised."""
    git_checks = git_checks or hooks(monkeypatch)
    for name in [n for n in os.environ if n.startswith("GH_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_" + KEY.upper(), "true")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    guards = git_checks.Guards([])
    guards.run(git_checks.split_subcommands(git_checks.tokenize(command)), cwd)
    return guards


@pytest.mark.parametrize(
    ("value", "on"),
    [
        *[(v, True) for v in (None, "1", "t", "T", "TRUE", "true", "True")],
        *[(v, False) for v in ("", "0", "false", "tRUE")],
    ],
)
def test_a_switch_is_on_as_go_reads_a_bool(monkeypatch, value, on):
    assert hooks(monkeypatch).pflag_true(value) is on


@pytest.mark.parametrize(
    ("group", "depth", "after"),
    [
        (["if", "true"], 0, 1),
        (["if", "if"], 0, 2),
        (["then", "if", "x"], 0, 1),
        (["fi"], 2, 1),
        (["fi", "done"], 2, 0),
        (["fi"], 0, 0),
        (["{"], 0, 0),  # a brace group: run reads a function's body itself
        (["case", "x", "in"], 0, 1),
        (["esac"], 1, 0),
        (["x", "if"], 0, 0),
    ],
)
def test_compound_depth_counts_the_bodies_a_command_sits_in(monkeypatch, group, depth, after):
    assert hooks(monkeypatch).compound_depth(group, depth) == after


@pytest.mark.parametrize(
    ("argv", "names"),
    [
        ([], set()),
        (["source", "f"], {"GH_REPO", "\0*"}),
        ([".", "f"], {"GH_REPO", "\0*"}),
        (["eval", "x"], {"GH_REPO", "\0*"}),
        (["read", "A"], {"A"}),
        (["read", "-r", "A", "B"], {"A", "B"}),
        (["read", "-p", "P", "A"], {"A"}),
        (["read", "-a", "ARR"], {"ARR"}),
        (["printf", "-v", "V", "%s", "x"], {"V"}),
        (["printf", "-v", "V"], {"V"}),
        (["printf", "%s", "x"], set()),
        (["echo", "-v", "X"], set()),
        (["source", ".venv/bin/activate"], {"GH_REPO", "\0*"}),  # run reads the file
        (["source"], {"GH_REPO", "\0*"}),
        (["mapfile", "-t", "-n", "3", "A"], {"A"}),
        (["readarray", "B"], {"B"}),
        (["getopts", "ab:", "OPT", "x"], {"OPT"}),
        (["getopts", "ab:"], set()),
        (["let", "A=1", "B+=C"], {"A", "B", "C"}),
    ],
)
def test_set_names_lists_what_a_command_sets_unfollowed(monkeypatch, argv, names):
    assert hooks(monkeypatch).set_names(argv) == names


@pytest.mark.parametrize(
    ("wrappers", "changes", "kept"),
    [
        ([("=", ["A=x"])], {"A": "x"}, None),
        ([("=", ["MAX+=1"])], {"MAX": "\0?"}, None),
        ([("env", ["-i"])], {}, frozenset()),
        ([("env", ["--ignore-environment"])], {}, frozenset()),
        ([("env", ["-"])], {}, frozenset()),
        ([("env", ["-u", "-"])], {"-": None}, None),
        ([("env", ["--unset=A"])], {"A": None}, None),
        ([("env", ["-S", "x"])], {}, None),
        ([("doas", [])], {}, frozenset()),
        ([("sudo", [])], {}, frozenset()),
        ([("sudo", ["-u", "-E"])], {}, frozenset()),  # -E is -u's value
        ([("sudo", ["-u", "root"])], {}, frozenset()),
        ([("sudo", ["-E"])], {"A": "x"}, None),
        ([("sudo", ["--preserve-env=A,B"])], {}, frozenset({"A", "B"})),
        ([("exec", ["-c"])], {}, frozenset()),
        ([("exec", ["-a", "-c"])], {}, None),  # -c is -a's value
    ],
)
def test_prefix_env_reads_what_the_words_before_a_command_give_it(
    monkeypatch, wrappers, changes, kept
):
    git_checks = hooks(monkeypatch)
    if wrappers[0][0] == "sudo" and wrappers[0][1] == ["-E"]:
        wrappers = [("=", ["A=x"]), *wrappers]
    assert git_checks.prefix_env(wrappers) == (changes, kept)


@pytest.mark.parametrize(
    ("argv", "out"),
    [
        (["nohup", "-"], (["-"], [], [("nohup", [])])),
        (["nohup", "-", "x"], (["-", "x"], [], [("nohup", [])])),
        (["env", "-", "gh"], (["gh"], [], [("env", ["-"])])),
        (["nice", "-n", "5", "gh"], (["gh"], [], [("nice", ["-n", "5"])])),
    ],
)
def test_unwrap_wrappers_takes_a_lone_dash_only_for_env(monkeypatch, argv, out):
    assert hooks(monkeypatch).unwrap_wrappers(argv) == out


def test_split_subcommands_marks_each_operator(monkeypatch):
    git_checks = hooks(monkeypatch)
    push, pop, sep = git_checks.PUSH, git_checks.POP, git_checks.SEP
    split = git_checks.split_subcommands
    assert split(["((", "a", "))"]) == [[push], [push], ["a"], [pop], [pop]]
    assert split(["a", "|&", "b"]) == [[push], ["a"], [pop], [push], ["b"], [pop]]
    assert split(["a", ";", "b", "&"]) == [["a"], [sep], [push], ["b"], [pop], [sep]]
    assert split(["&"]) == []


@pytest.mark.parametrize(
    ("args", "options"),
    [
        (["-"], [(None, "-")]),
        (["-d=tt"], [("-d", "tt")]),
        (["-xd=tt"], [("-x", None), ("-d", "tt")]),
    ],
)
def test_pflag_options_reads_a_lone_dash_and_a_switch_value(monkeypatch, args, options):
    assert list(hooks(monkeypatch).pflag_options(args, set())) == options


def test_gh_api_drops_a_switch_given_a_value(monkeypatch):
    assert hooks(monkeypatch).parse_gh_api(["--paginate=true", "repos/o/r"]) == ("repos/o/r", [])


def test_gh_command_reads_api_alone_and_an_alias_by_its_name(monkeypatch):
    git_checks = hooks(monkeypatch)
    key, spec, at = git_checks.gh_command(["api", "repos/x"], ["gh", "api", "repos/x"], [1, 2])
    assert (key, at) == ("api", [1]) and spec is not None
    assert git_checks.gh_command(["issue", "ls"], ["gh", "issue", "ls"], [1, 2])[0] == "issue list"


class _Proc:
    def __init__(self, stdout: str, returncode: int = 0) -> None:
        self.stdout, self.returncode = stdout, returncode


def logging_ssh(tmp_path: pathlib.Path, monkeypatch, body: str) -> pathlib.Path:
    """An `ssh` first on PATH running BODY; each run appends its argv to the returned log."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "ssh.log"
    script = bin_dir / "ssh"
    script.write_text(f'#!/bin/sh\necho "$*" >> "{log}"\n{body}\n')
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return log


@pytest.mark.parametrize(
    ("stdout", "code", "host"),
    [
        ("user git\nhostname h.example\n", 0, "h.example"),
        ("hostname  H.Example\n", 0, "h.example"),
        ("hostname ssh.github.com\n", 0, "github.com"),
        ("hostname h.example\n", 255, None),
        ("hostname \n", 0, None),
    ],
)
def test_ssh_host_reads_ssh_g_once_without_connecting(monkeypatch, tmp_path, stdout, code, host):
    git_checks = hooks(monkeypatch)
    log = logging_ssh(tmp_path, monkeypatch, f"printf {shlex.quote(stdout)}\nexit {code}")
    assert git_checks.ssh_host("alias") == host
    assert git_checks.ssh_host("alias") == host
    assert log.read_text() == "-G -- alias\n"  # one run per alias, ssh -G only


def test_ssh_host_stops_at_the_hooks_time_left_and_kills_its_group(monkeypatch, tmp_path):
    git_checks = hooks(monkeypatch)
    pid_file = tmp_path / "child.pid"
    logging_ssh(tmp_path, monkeypatch, f'sleep 30 & echo $! > "{pid_file}"\nwait')
    monkeypatch.setattr(git_checks, "time_left", lambda cap: min(cap, 0.5))
    start = time.monotonic()
    assert git_checks.ssh_host("slow") is None
    assert time.monotonic() - start < 5
    child = int(pid_file.read_text())
    for _ in range(50):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("ssh's child outlived the timeout")


def test_ssh_host_returns_when_a_helper_that_left_its_group_holds_the_pipe(monkeypatch, tmp_path):
    git_checks = hooks(monkeypatch)
    pid_file = tmp_path / "helper.pid"
    logging_ssh(tmp_path, monkeypatch, f'setsid sleep 30 & echo $! > "{pid_file}"\nsleep 30')
    monkeypatch.setattr(git_checks, "time_left", lambda cap: min(cap, 0.5))
    start = time.monotonic()
    try:
        assert git_checks.ssh_host("detached") is None
        assert time.monotonic() - start < 5
    finally:
        if pid_file.exists():
            with contextlib.suppress(OSError, ValueError):
                os.kill(int(pid_file.read_text()), 9)


def test_ssh_host_reads_none_once_the_budget_is_spent(monkeypatch, tmp_path):
    git_checks = hooks(monkeypatch)
    log = logging_ssh(tmp_path, monkeypatch, "echo hostname h.example")

    def spent(cap):
        raise TimeoutError("spent")

    monkeypatch.setattr(git_checks, "time_left", spent)
    assert git_checks.ssh_host("alias") is None
    assert not log.exists()


def test_run_git_takes_no_optional_locks(monkeypatch, tmp_path):
    git_checks = hooks(monkeypatch)
    seen = []

    def run(argv, **kwargs):
        seen.append(kwargs["env"])
        return _Proc("")

    monkeypatch.setattr(subprocess, "run", run)
    git_checks.run_git(tmp_path, [], "status")
    assert seen[0]["GIT_OPTIONAL_LOCKS"] == "0"


def test_a_mark_is_read_from_the_clone_git_dir_names(monkeypatch, tmp_path):
    git_checks = hooks(monkeypatch)
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    marked = clone(tmp_path / "a", {"origin": FORK}, marks={"origin": "org/tool"})
    plain = clone(tmp_path / "b", {"origin": FORK})
    assert git_checks.implicit_repo(plain)[0] == "github.com/me/tool"
    assert git_checks.implicit_repo(plain, {"GIT_DIR": str(marked / ".git")})[0] is None


@pytest.mark.parametrize(
    ("words", "refused"),
    [
        (["repo", "autolink", "download"], False),  # a nested read the table lacks
        (["repo", "autolink", "frob"], True),
        (["mystery", "thing"], True),  # a group this check does not know
        (["pr", "checkout"], False),
    ],
)
def test_a_command_the_table_lacks_is_read_by_its_words(monkeypatch, words, refused):
    git_checks = hooks(monkeypatch)
    table = git_checks.gh_table()
    for k in [" ".join(words), " ".join(words[:2])]:
        if k not in table["groups"]:
            monkeypatch.delitem(table["commands"], k, raising=False)
    argv = ["gh", *words]
    at = list(range(1, len(words) + 1))
    assert git_checks.Guards([]).acts_on_resolved_repo(words, argv, at, {}) is refused


@pytest.mark.parametrize(
    ("command", "refused"),
    [
        ("gh api -X POST", False),  # no endpoint: gh stops on its own
        ("gh api graphql -X GET -F owner='{owner}'", False),
        ("gh api graphql -F owner='{owner}' -f 'query=query{a(b:\"x=y\")}'", False),
        ("gh api repos/me/tool/labels -F 'name={owner}=1'", True),
        ("gh api repos/me/tool/labels --field name='{owner}'", True),
        ("gh api repos/me/tool/labels -F name=@{owner}.txt", False),  # read from that file
        ("gh repo deploy-key add me/tool", True),  # a key file, not the repo
        ("export GH_REPO=org/tool; false && GH_REPO=me/tool; gh pr create -t T -b B", True),
        ("false && R=me/tool; export GH_REPO=${R}; gh pr create -t T -b B", True),
        ("if true; then export GH_REPO=me/tool; fi; gh pr create -t T -b B", True),
        ("GH_REPO=me/tool; export GH_REPO nn; gh pr create -t T -b B", True),
        ("export GH_REPO=me/tool; export A GH_REPO=org/tool; gh pr create -t T -b B", True),
        ("GH_REPO=me/tool; declare GH_REPO; gh pr create -t T -b B", True),
        ("export GH_REPO=me/tool; export X GH_REPO+=x; gh pr create -t T -b B", True),
        ("GH_REPO=me/tool; export NOPE GH_REPO; gh pr create -t T -b B", True),
        ("GH_REPO=me/tool; true && export GH_REPO; gh pr create -t T -b B", True),
        ("GH_REPO=me/tool; export GH_REPO && gh pr create -t T -b B", True),
        # secret and variable act on an org only with one named, on the user only when on
        ('gh secret set X --body y --org ""', True),
        ("gh secret set X --body y --user=false", True),
        ("gh variable set X --body y --org=", True),
        ('gh secret set X --body y -o "$NOPE"', True),
        ("gh secret set X --body y --org myorg", False),
        ("gh secret set X --body y --user", False),
        ("gh secret set X --body y -u", False),
        # exec -c runs the command with an empty environment
        ("export GH_REPO=me/tool; exec -c gh pr create -t T -b B", True),
        ("export GH_REPO=me/tool; exec -cl gh pr create -t T -b B", True),
        ("export GH_REPO=me/tool; exec -a x gh pr create -t T -b B", False),
        # -f acts on functions, not variables
        ("GH_REPO=me/tool; export -f GH_REPO; gh pr create -t T -b B", True),
        ("export GH_REPO=me/tool; unset -f GH_REPO; gh pr create -t T -b B", False),
        ("export GH_REPO=me/tool; unset -fv GH_REPO; gh pr create -t T -b B", False),
        # builtins that assign a named variable
        ("export GH_REPO=me/tool; mapfile GH_REPO < /dev/null; gh pr create -t T -b B", True),
        ("export GH_REPO=me/tool; readarray -t GH_REPO < f; gh pr create -t T -b B", True),
        ("export GH_REPO=me/tool; getopts a GH_REPO; gh pr create -t T -b B", True),
        ("export GH_REPO=me/tool; let GH_REPO=1; gh pr create -t T -b B", True),
        ("export GH_REPO=me/tool; let n=1; gh pr create -t T -b B", True),
        ("export GH_REPO=me/tool; eval 'GH_REPO=x'; gh pr create -t T -b B", True),
        ("eval 'export GH_REPO=me/tool'; gh pr create -t T -b B", True),
        ('export GH_REPO=me/tool; eval "$CMD"; gh pr create -t T -b B', True),
        ("export GH_REPO=me/tool; source x.sh; gh pr create -t T -b B", True),
        ("echo case x in; gh pr create -t T -b B", True),
        ("echo case x in\ngh pr create -t T -b B", True),
        ("gh api repos/{owner}/{repo}/issues $OPTS", True),
        ("gh api $OPTS repos/{owner}/{repo}/issues", True),
        ('gh api repos/{owner}/{repo}/issues -f title="$T x"', True),
        ("gh api -X HEAD repos/{owner}/{repo}", False),
        ("gh api -X OPTIONS repos/{owner}/{repo}", False),
        ('if true; then eval "gh pr merge 1"; fi', True),
        ("GH_REPO=me/tool eval 'gh pr merge 1'", True),
        ("command eval 'gh pr merge 1'", True),
        ("eval 'gh pr merge 1 -R me/tool'", False),
        ('N=1; eval "gh pr merge $N -R me/tool"', False),  # the repo is named
        ('N=1; eval "gh pr merge $N"', True),
        ("gh repo delete mytool --yes", False),  # the signed-in user's repo
        ("gh repo archive mytool --yes", False),
        ("case x in esac; gh pr create -t T -b B", True),
        ("case x\nin a) :;; esac; gh pr create -R me/tool -t T -b B", False),
        # pflag keeps the last --org and --user
        ("gh variable set X -o org --org= --body y", True),
        ("gh secret set X -u --user=false --body y", True),
        ("gh secret set X --user=false -u --body y", False),
        # export of words this check cannot read
        ("export $(cat .envx) && gh pr create -t T -b B", True),
        ('export "$V"; gh pr create -t T -b B', True),
        ("export $(cat .envx) && gh pr create -R me/tool -t T -b B", False),
        # cd as bash resolves it
        ("CDPATH=/tmp cd sub && gh pr create -t T -b B", True),
        ("cd -P lnk/.. && gh pr create -t T -b B", True),
    ],
)
def test_more_ways_a_command_names_its_repo_or_acts_on_none(tmp_path, command, refused):
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    assert bool(refusal(command, repo)) is refused


def test_an_append_to_a_git_variable_in_a_mixed_export_is_unknown(tmp_path):
    repo = clone(tmp_path, {"origin": FORK})
    command = "export GIT_PREFIX=a; export Y GIT_PREFIX+=b; gh pr create -t T -b B"
    assert "-R OWNER/REPO" in (refusal(command, repo) or "")


@pytest.mark.parametrize(
    "command",
    [
        "unset NEVER_SET_X; gh pr create -R me/tool -t T -b B",
        "GH_REPO=me/tool; true && export GH_REPO; gh pr create -t T -b B",
        "gh pr create -t T -b B; gh skill publish ../a/clone",
    ],
)
def test_the_run_raises_nothing(monkeypatch, tmp_path, command):
    (tmp_path / "a").mkdir()
    clone(tmp_path / "a", {"origin": FORK, "upstream": PARENT})
    (tmp_path / "b").mkdir()
    one = clone(tmp_path / "b", {"origin": FORK})
    guards = run_in_process(monkeypatch, command, one)
    assert not guards.errors


def test_each_folder_is_read_for_its_own_remotes(monkeypatch, tmp_path):
    (tmp_path / "a").mkdir()
    clone(tmp_path / "a", {"origin": FORK, "upstream": PARENT})
    (tmp_path / "b").mkdir()
    one = clone(tmp_path / "b", {"origin": FORK})
    command = "gh pr create -t T -b B; gh skill publish ../../a/clone"
    guards = run_in_process(monkeypatch, command, one)
    assert len(guards.verdict.denies) == 1


@pytest.mark.parametrize(
    ("command", "says"),
    [
        ('gh skill publish --tag "$V"', "Write the folder out."),
        ('gh skill publish --tag "$V"', "Write the folder out."),
        ('gh skill publish "$DIR x"', "a folder this check cannot know"),
        ('GIT_DIR="$(mktemp -d)" gh pr create -t T -b B', "-R OWNER/REPO"),
    ],
)
def test_a_refusal_comes_from_this_guard_with_its_reason(monkeypatch, tmp_path, command, says):
    one = clone(tmp_path, {"origin": FORK})
    guards = run_in_process(monkeypatch, command, one)
    assert guards.verdict.guards == [KEY]
    assert says in guards.verdict.denies[0]


def test_skill_publish_reads_its_folder_past_an_option_value(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    fork = clone(tmp_path / "a", {"origin": FORK, "upstream": PARENT})
    one = clone(tmp_path / "b", {"origin": FORK})
    assert refusal(f"gh skill publish --tag v1 {fork}", one)


def test_the_refusal_for_a_command_it_cannot_know_says_why(tmp_path):
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    why = refusal("gh prc -t T -b B", repo) or ""
    assert (
        "phylax cannot tell which command this runs (a variable, an alias, an extension or a gh "
        "newer than its table), so it cannot tell whether -R or GH_REPO counts: " in why
    )


def test_a_command_with_no_r_outside_repo_says_to_run_it_in_a_clone_of_one(monkeypatch, tmp_path):
    git_checks = hooks(monkeypatch)
    monkeypatch.setitem(
        git_checks.gh_table()["commands"], "label frob", {"R": False, "h": True, "values": []}
    )
    repo = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    guards = run_in_process(monkeypatch, "gh label frob", repo, git_checks)
    assert (
        "It takes no -R: run it in a clone whose remotes name that one repo."
        in (guards.verdict.denies[0])
    )


def test_an_unknown_subcommand_word_reads_no_table_while_the_guard_is_off(monkeypatch, tmp_path):
    git_checks = hooks(monkeypatch)
    monkeypatch.delenv("CLAUDE_PLUGIN_OPTION_" + KEY.upper(), raising=False)
    monkeypatch.setattr(git_checks, "gh_table", lambda: 1 / 0)
    guards = git_checks.Guards([])
    tokens = git_checks.tokenize('gh pr "$X" 3')
    guards.run(git_checks.split_subcommands(tokens), clone(tmp_path, {"origin": FORK}))
    assert not guards.errors and not guards.verdict.denies


def test_the_body_check_reads_a_word_r_takes_as_the_repo(tmp_path):
    repo = clone(tmp_path, {"origin": FORK})
    on = ("block_long_bodies",)
    marked = "gh issue comment 3 --body '<!-- budget: 5 -->'"
    assert refusal(marked, repo, on=on)
    assert refusal("gh issue comment 3 -R --body '<!-- budget: 5 -->'", repo, on=on) is None


def test_eval_sets_the_git_dir_it_spells_out(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    fork = clone(tmp_path / "a", {"origin": FORK, "upstream": PARENT})
    one = clone(tmp_path / "b", {"origin": FORK})
    assert refusal(f"eval 'export GIT_DIR={fork}/.git'; gh pr create -t T -b B", one)
    assert refusal(f"eval 'cd {fork}'; gh pr create -t T -b B", one)
    assert refusal(f"eval 'cd {one}'; gh pr create -t T -b B", fork)  # eval: not read whole


def test_the_refusal_names_the_folder_a_skipped_cd_left(tmp_path):
    fork = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    one = tmp_path / "one"
    one.mkdir()
    _git(one, "init", "-q")
    _git(one, "remote", "add", "origin", FORK)
    why = refusal(f"cd {fork} && [ -d x ] && cd {one}; gh pr create -t T -b B", tmp_path) or ""
    assert f"a cd before it may not have run, leaving the shell in {fork}" in why
    unknown = refusal('cd "$D" && gh pr create -t T -b B', one) or ""
    assert "-R OWNER/REPO" in unknown


def test_a_plain_virtualenv_activate_script_changes_nothing_gh_reads(tmp_path):
    repo = clone(tmp_path, {"origin": FORK})
    bin_dir = repo / ".venv" / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "activate").write_text(
        "deactivate () { unset VIRTUAL_ENV; }\nVIRTUAL_ENV=/x\nexport VIRTUAL_ENV\n"
        'PATH="$VIRTUAL_ENV/bin:$PATH"\nexport PATH\n'
    )
    assert refusal("source .venv/bin/activate && gh pr create -t T -b B", repo) is None
    assert refusal(". .venv/bin/activate; gh pr create -t T -b B", repo) is None
    for risky in ("cd /tmp", "export GIT_DIR=/x/.git", "export GH_REPO=org/tool", "eval x"):
        (bin_dir / "activate").write_text(f"VIRTUAL_ENV=/x\n{risky}\n")
        assert refusal("source .venv/bin/activate && gh pr create -t T -b B", repo), risky
    (bin_dir / "other").write_text("VIRTUAL_ENV=/x\n")
    assert refusal("source .venv/bin/other && gh pr create -t T -b B", repo)


@pytest.mark.parametrize(
    ("command", "refused"),
    [
        ("f() { gh pr create -t T -b B; }; cd {fork}; f", True),
        ("for i in 1 2; do gh pr create -t T -b B; cd {fork}; done", True),
        ("while true; do gh pr create -t T -b B; cd {fork}; done", True),
        ("f()\n{ cd /tmp; }\ngh pr create -t T -b B", True),
        ("function f\n{ cd /tmp; }\ngh pr create -t T -b B", True),
        ("for i in 1 2; do gh pr create -R me/tool -t T -b B; cd {fork}; done", False),
        ("for i in 1 2; do gh issue close $i; done", True),  # no change: the folder holds
        ('for r in a; do R=me/tool; gh pr create -R "$R" -t T -b B; done', True),  # one remote
    ],
)
def test_a_loop_or_function_with_a_change_needs_the_repo_named(tmp_path, command, refused):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    fork = clone(tmp_path / "a", {"origin": FORK, "upstream": PARENT})
    one = clone(tmp_path / "b", {"origin": FORK})
    cwd = fork if "cd /tmp" in command else one
    assert bool(refusal(command.replace("{fork}", str(fork)), cwd)) is refused


def test_gh_in_a_function_run_after_unset_reads_no_gh_repo(tmp_path):
    fork = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    command = "export GH_REPO=me/tool; f() { gh pr create -t T -b B; }; unset GH_REPO; f"
    assert refusal(command, fork)


def test_a_case_with_no_pattern_hides_no_command_from_the_other_guards(tmp_path):
    repo = clone(tmp_path, {"origin": FORK})
    on = ("block_attribution_trailers",)
    body = '-b "x\n\nCo-Authored-By: Claude <noreply@anthropic.com>"'
    assert refusal(f"case x in esac; gh pr create -R me/tool -t T {body}", repo, on=on)
    assert refusal(f"echo case x in; gh pr create -R me/tool -t T {body}", repo, on=on)


def test_cdpath_or_cd_p_makes_the_folder_unknown(tmp_path):
    fork = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    (fork / "sub").mkdir()
    one = tmp_path / "one"
    one.mkdir()
    _git(one, "init", "-q")
    _git(one, "remote", "add", "origin", FORK)
    (one / "sub").mkdir()
    (one / "lnk").symlink_to(fork / "sub")
    assert refusal(f"CDPATH={fork} cd sub && gh pr create -t T -b B", one)
    assert refusal(f"export CDPATH={fork}; cd sub && gh pr create -t T -b B", one)
    assert refusal("cd -P lnk/.. && gh pr create -t T -b B", one)
    assert refusal("cd ./sub && gh pr create -t T -b B", one, CDPATH=str(fork)) is None
    assert refusal("cd sub && gh pr create -t T -b B", one) is None


@pytest.mark.parametrize(
    ("command", "refused"),
    [
        # a body after && or ||, in a pipe or in the background may not run in this shell
        ("false && { true; cd {one}; }; gh pr create -t T -b B", True),
        ("[ -n x ] && {\nexport GH_REPO=me/tool\n}\ngh pr create -t T -b B", True),
        ("{ cd {one}; } | :; gh pr create -t T -b B", True),
        ("{ cd {one}; } & gh pr create -t T -b B", True),
        ("time while false; do cd {one}; done; gh pr create -t T -b B", True),
        ("time if false; then cd {one}; fi; gh pr create -t T -b B", True),
        # what runs from other text
        ("trap 'cd {one}' ERR; false; gh pr create -t T -b B", True),
        ("trap 'rm -f x' EXIT; gh pr create -t T -b B --body-file x", True),  # the fork
        ("alias g='cd {one}'\ng\ngh pr create -t T -b B", True),
        # gh run by another command
        ("bash -c 'gh pr create -t T -b B'", True),
        ('sh -c "gh issue create -t T -b B"', True),
        ("bash -c 'gh pr create -R me/tool -t T -b B'", False),
        ("GH_REPO=me/tool bash -c 'gh pr create -t T -b B'", False),
        ("find . -name x -exec gh pr create -t T -b B \\;", True),
        ("find . -name x -execdir gh pr create -R me/tool -t T -b B \\;", False),
        ("echo 3 | xargs gh pr close", True),
        ("echo 3 | xargs gh pr close -R me/tool", False),
        ("parallel gh pr close ::: 1 2", True),
        ("GH=gh; $GH pr create -t T -b B", True),
        ("coproc gh pr create -t T -b B", True),
        # an unknown word before -R still lets -R name the repo
        ("gh pr merge $PR --squash -R me/tool", False),
        ('gh pr merge "$PR" --squash -R me/tool', False),
        ("gh pr merge $PR -R me/tool", True),  # $PR may end in an option -R is the value of
        # a change after gh, or outside any body, is read in order
        ("export GH_REPO=me/tool; gh pr create -t T -b B; for i in 1; do echo; done", True),
        ("if true; then :; fi; export GH_REPO=me/tool; gh pr create -t T -b B", True),
    ],
)
def test_round_13_shapes(tmp_path, command, refused):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    fork = clone(tmp_path / "a", {"origin": FORK, "upstream": PARENT})
    one = clone(tmp_path / "b", {"origin": FORK})
    assert bool(refusal(command.replace("{one}", str(one)), fork)) is refused


# Each shell form this check does not read whole: a gh write naming no repo on a line holding
# one refuses even in a clone of one repo, with one fix, and passes once it names the repo.
UNRESOLVED_LINES = [
    "for f in a b; do printf '%s\\n' $f; done; gh pr create -t T -b B",
    "gh pr list | while read n rest; do echo $n; done; gh pr create -t T -b B",
    "if [ -d sub ]; then cd sub; fi; gh pr create -t T -b B",
    "f() { :; }; gh pr create -t T -b B",
    "case x in x) :;; esac; gh pr create -t T -b B",
    "{ :; }; gh pr create -t T -b B",
    "(cd sub); gh pr create -t T -b B",
    "HOME=./sub; cd ~; gh pr create -t T -b B",
    "cd $D; gh pr create -t T -b B",
    "cd -; gh pr create -t T -b B",
    "pushd sub; gh pr create -t T -b B",
    "cd sub || true; gh pr create -t T -b B",
    "X=$(pwd); gh pr create -t T -b B",
    "echo `date`; gh pr create -t T -b B",
    "echo $'x'; gh pr create -t T -b B",
    "eval :; gh pr create -t T -b B",
    "source env.sh; gh pr create -t T -b B",
    "find . -maxdepth 0 -exec gh pr create -t T -b B \\;",
    "export GH_REPO; GH_REPO=me/tool; gh pr create -t T -b B",
    "export GH_REPO=$R; gh pr create -t T -b B",
    "declare -x GH_REPO=me/tool; gh pr create -t T -b B",
    "read x < /dev/null; gh pr create -t T -b B",
    "trap : EXIT; gh pr create -t T -b B",
    "sleep 1 & gh pr create -t T -b B",
    "$E gh pr create -t T -b B",
    "{env,gh} pr create -t T -b B",
    "$(echo gh) pr create -t T -b B",
    "cat <<EOF\n$(date)\nEOF\ngh pr create -t T -b B",
    # a single quote inside double quotes is a literal, so the substitution after it is live
    "echo \"'$(date)'\"; gh pr create -t T -b B",
    "echo \"'`date`'\"; gh pr create -t T -b B",
    # quoting starts afresh inside `$(...)`, and a comment's quote is a literal
    'echo "$(cat "it\'s")"; echo $(date); gh pr create -t \'T\' -b B',
    "echo hi # don't\necho $(date) # won't\ngh pr create -t T -b B",
]


@pytest.mark.parametrize(
    ("text", "live"),
    [
        ("x='$(a)' \"$(b)\" \\$(c) \"'$(d)'\"", ["$(b)", "$(d)"]),
        ('echo "$(cat "it\'s")"; x=$(d)\'y\'', ["$(ca", "$(d)"]),
        ("echo \"$(cat f)'\"; x=$(d)'y'", ["$(ca", "$(d)"]),
        ('"$(echo ")")" \'$(e)\' $(f)', ["$(ec", "$(f)"]),
        ("'a $(b)", ["$(b)"]),
        ("# don't\n$(d) # won't $(e)", ["$(d)"]),
        ("a#'b' ${#x} '$(y)' $(z)", ["$(z)"]),
        ('echo "x #" $(c)', ["$(c)"]),
    ],
)
def test_live_starts_reads_quotes_and_comments_as_bash(monkeypatch, text, live):
    starts = hooks(monkeypatch).live_starts(text, "$(")
    assert [text[i : i + 4][: len(w)] for i, w in zip(starts, live, strict=False)] == live
    assert len(starts) == len(live)


@pytest.mark.parametrize("command", UNRESOLVED_LINES)
def test_a_line_this_check_does_not_read_whole_needs_the_repo_named(tmp_path, command):
    one = clone(tmp_path, {"origin": FORK})
    (one / "sub").mkdir()
    why = refusal(command, one) or ""
    assert "-R OWNER/REPO" in why, why
    hidden = "$(echo gh)" in command or "{env,gh}" in command
    if not hidden:  # naming the repo is the one fix
        named = command.replace("gh pr create", "gh pr create -R me/tool")
        assert refusal(named, one) is None, refusal(named, one)


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create -t T -b B",
        "cd sub && gh pr create -t T -b B",
        "npm test && gh pr create -t T -b B",
        "export X=1; unset Y; Z=2 gh pr create -t T -b B",
        'gh pr create -t T -b "$(cat body.md)"',
        "gh pr create -t T --body \"$(cat <<'EOF'\nhello\nEOF\n)\"",
        "echo x | gh pr create -t T -F -",
        '"$VENV/bin/python" x && gh pr create -t T -b B',
        "for i in 1; do gh pr view 3; done",
        # a command run by another cannot change this shell
        "bash -c 'gh pr create -t T -b B'",
        "env -S 'gh pr create -t T -b B'",
        "env GH_REPO=me/tool gh pr create -t T -b B",
        "sudo -E gh pr create -t T -b B",
        "nice gh pr create -t T -b B",
        "xargs gh pr create -t T -b B < /dev/null",
        "uv run pytest -q && gh pr create -t T -b B",
        "timeout 600 make test; gh pr create -t T -b B",
        "bash scripts/check.sh && gh pr create -t T -b B",
        "set -euo pipefail; gh pr create -t T -b B",
    ],
)
def test_a_line_read_whole_still_passes_in_a_clone_of_one_repo(tmp_path, command):
    one = clone(tmp_path, {"origin": FORK})
    (one / "sub").mkdir()
    assert refusal(command, one) is None, refusal(command, one)


@pytest.mark.parametrize(
    ("command", "refused"),
    [
        # a gh word no form on the line can run: an argument, a branch name, a literal
        ("ls ~/.config/gh; echo $(date)", False),
        ("git checkout gh-pages && x=$(git rev-parse HEAD)", False),
        ("git push origin HEAD:gh-pages &", False),
        ('echo "$(gh pr view 3 --json url)"', False),
        ("x='$(gh pr create -t T -b B)'; echo $(date)", False),
        ('echo "\\`gh pr create -t T -b B\\`"; echo $(date)', False),
        # forms read as commands, or that move only the shell, run no unread word
        ("(ls ~/.config/gh)", False),
        ("ls ~/.config/gh &", False),
        ("cd sub || true; ls ~/.config/gh", False),
        ("X=$HOME; ls ~/.config/gh", False),
        ("cd $D; ls ~/.config/gh", False),
        ("export X; ls ~/.config/gh", False),
        ("for i in 1; do ls ~/.config/gh; done", False),
        ("echo main | xargs git push origin gh-pages", False),
        # a gh word a runner, an expansion or an unread body may run
        ("echo gh | xargs -I{} {} pr create -t T -b B", True),
        ("$(echo gh) pr create -t T -b B", True),
        ("bash <<'EOF'\ngh pr create -t T -b B\nEOF", True),
        ("x=`echo hi`; ls ~/.config/gh", False),
        ("echo $'x'; ls ~/.config/gh", False),
        ("cat <<EOF\n$(date)\nEOF\nls ~/.config/gh", True),
        ("sudo ls ~/.config/gh", False),
        ("find ~/.config/gh -exec cat {} \\;", False),
        ('"$X" ls ~/.config/gh', True),
        ("ls ~/.config/gh 'x", True),  # quoting this check cannot read
    ],
)
def test_a_gh_word_never_checked_refuses_only_where_something_may_run_it(
    tmp_path, command, refused
):
    for remotes in ({"origin": FORK, "upstream": PARENT}, {"origin": FORK}):
        (tmp_path / "x").mkdir()
        repo = clone(tmp_path / "x", remotes)
        why = refusal(command, repo)
        assert bool(why) is refused, why
        if refused:
            assert "-R OWNER/REPO" in (why or ""), why
        shutil.rmtree(tmp_path / "x")


@pytest.mark.parametrize(
    ("command", "where", "refused"),
    [
        # the repo's own opt-out turns off the fail-closed refusals too
        ("for x in 1; do gh pr create -t T -b B; done", "off", False),
        ("gh pr create -t T -b B && echo $(date)", "off", False),
        ("git status; $(echo gh) pr create -t T -b B", "off", True),  # it may be a cd
        ("ls ~/.config/gh | xargs echo; gh pr create -t T -b B", "off", False),
        ("ls ~/.config/gh | xargs echo", "fork", False),  # xargs runs echo
        ("for x in 1; do gh pr create -t T -b B; done", "fork", True),
        # an underscore is part of a word
        ("uv run pytest tests/test_gh_target.py", "fork", False),
        ("uv run pytest -k gh_target", "fork", False),
        # a gh read twice does not hide one never read
        ('bash -c "echo $(gh pr view 1)"; $(echo gh) pr create -t T -b B', "fork", True),
        # git may run gh: an alias, `rebase --exec`, `bisect run`
        ("git -c alias.p='!gh pr create -t T -b B' p", "fork", True),
        ("git rebase --exec 'gh pr create -t T -b B' HEAD~1", "fork", True),
        ("git bisect run gh pr create -t T -b B", "fork", True),
        ("git -C . rebase -x 'gh pr create -t T -b B' HEAD~1", "fork", True),
        ("git commit -m 'fix gh bug' && gh pr view 3", "fork", False),
        ("git -c user.name=x commit -m m && gh pr create -t T -b B -R me/tool", "one", False),
        # a loop body is read as commands: its prose runs nothing
        ('for f in a b; do echo $f; done; git commit -m "fix gh bug"', "fork", False),
        # only a `$'` bash reads as one is ANSI-C quoting
        ("git commit -m 'costs 5$' && gh pr create -t T -b B", "one", False),
        ("echo $'x' && gh pr create -t T -b B", "one", True),
        # `set` with plain switches exports nothing; -a or -k may
        ("set -euo pipefail; gh pr create -t T -b B", "one", False),
        ("set -e -o pipefail -- a b; gh pr create -t T -b B", "one", False),
        ("set -a; gh pr create -t T -b B", "one", True),
        ("set -o allexport; gh pr create -t T -b B", "one", True),
        ("set -ek; gh pr create -t T -b B", "one", True),
        ("set -o onecmd; gh pr create -t T -b B", "one", True),
        ("cd $D; gh pr create -t T -b B", "off", True),  # a folder whose repo it cannot know
        ("read x < /dev/null; ls ~/.config/gh", "fork", False),  # read runs nothing
        ("git -c user.name=x commit -m m && gh pr create -t T -b B", "one", False),
        ("git -c core.pager='gh pr create -t T -b B' log", "fork", True),
        ("git -C ~/.config/gh status", "fork", False),
        # `$((...))` runs no command; a `$(cat ...)` spanning a line or a redirect may
        ("echo $((1 + 2)); gh pr create -t T -b B", "one", False),
        ("echo $(cat a\ntouch b); gh pr create -t T -b B", "one", True),
        ("echo $(cat a > b); gh pr create -t T -b B", "one", True),
        ("echo $(< a); gh pr create -t T -b B", "one", False),
    ],
)
def test_round_29_shapes(tmp_path, command, where, refused):
    remotes = {"origin": FORK} if where == "one" else {"origin": FORK, "upstream": PARENT}
    repo = clone(tmp_path, remotes)
    if where == "off":
        _git(repo, "config", "phylax.blockGhImplicitRepo", "false")
    why = refusal(command, repo)
    assert bool(why) is refused, why


@pytest.mark.parametrize(
    ("command", "where", "refused"),
    [
        # a gh some runner may run, beside a gh read twice, is still unread
        ("parallel gh pr view ::: 1 2; uv run gh pr create -t T -b B", "fork", True),
        ('bash -c "echo $(gh pr view 1)"; npx gh pr create -t T -b B', "fork", True),
        ("G=gh; $G pr view 1; $G pr view 2; npx gh pr create -t T -b B", "fork", True),
        ('bash -c "echo $(gh pr view 1)"; $(echo gh) pr create -t T -b B', "fork", True),
        ("echo gh pr create -t T | xargs -I{} sh -c {}; gh pr create -R me/tool -t T", "one", True),
        ("uv run gh pr view 3", "one", True),
        ("su -c 'gh pr view 3'", "one", True),
        # gh only as text, beside a loop, if, xargs, find -exec, sudo or $'...'
        ("sudo apt install gh", "fork", False),
        ("for f in a b; do git add $f; done; git commit -m 'gh: x'", "fork", False),
        ('grep -rl "gh pr" docs | xargs sed -i "s/a/b/"', "fork", False),
        ('find . -name "*.md" -exec grep -l "gh api" {} +', "fork", False),
        ('if grep -q "gh pr create" README.md; then echo yes; fi', "fork", False),
        ("git commit -m $'phylax: gh fix\\n\\nbody'", "fork", False),
        # a gh the check read through a word it resolved counts as read
        ("$E gh pr view 3", "fork", False),
        ("busybox sh -c 'gh pr view 3'", "fork", False),
        # a command run by another process cannot change this shell
        ("npx prettier -w . && gh pr create -t T -b B", "one", False),
        ("env FOO=1 make && gh pr create -t T -b B", "one", False),
        ("echo a | xargs rm -f && gh pr create -t T -b B", "one", False),
        ("source .venv/bin/activate && gh pr create -t T -b B", "one", True),  # not there
        # a gh in a substitution or arithmetic is read as its own command, or is a name
        ('"$X" ls; echo "Created $(gh pr view 3)"', "fork", False),
        ('"$X" ls; echo "made `gh pr view 3`"', "fork", False),
        ('"$X" ls; echo "$((gh + 1))"', "fork", False),
        # what may turn text into a command: parallel's input, a shell xargs runs, eval of
        # an expansion, a script or sourced file the line writes, an unreadable -c text
        ("echo gh | parallel '{} pr create -t T -b B'", "fork", True),
        ("echo 'gh pr create -t T -b B' | xargs -0 sh -c", "fork", True),
        ("eval true; git commit -m 'fix gh'", "fork", False),
        ("echo 'gh pr create -t T -b B' > x.sh; source x.sh", "fork", True),
        ("echo 'gh pr create -t T -b B' | tee x.sh; bash x.sh", "fork", True),
        ("bash x.sh && git commit -m 'fix gh'", "fork", False),
        ("""bash -c 'gh pr create -t "T'""", "fork", True),
    ],
)
def test_round_30_shapes(tmp_path, command, where, refused):
    remotes = {"origin": FORK} if where == "one" else {"origin": FORK, "upstream": PARENT}
    why = refusal(command, clone(tmp_path, remotes))
    assert bool(why) is refused, why


@pytest.mark.parametrize(
    ("command", "form"),
    [
        ("x=$(date); gh pr create -t T -b B", "a command substitution"),
        ("f() { :; }; gh pr create -t T -b B", "a function"),
        ("(cd sub); gh pr create -t T -b B", "a subshell"),
    ],
)
def test_a_refusal_names_the_form_it_cannot_read(tmp_path, command, form):
    why = refusal(command, clone(tmp_path, {"origin": FORK})) or ""
    assert f"on a line with {form}," in why, why


@pytest.mark.parametrize(
    ("argv", "dests"),
    [
        ("git clone https://github.com/me/tool", ["tool"]),
        ("git clone --bare https://github.com/me/tool", ["tool.git"]),
        ("git clone --mirror https://github.com/me/tool.git", ["tool.git"]),
        ("git clone --mirror https://github.com/me/tool d", ["d"]),
        ("gh repo clone me/tool", ["tool"]),
        ("gh repo clone me/tool -- --bare", ["tool.git"]),
        ("gh repo clone me/tool -- --mirror", ["tool.git"]),
        ("gh repo clone me/tool dir -- --depth 1", ["dir"]),
        ("gh repo clone me/tool -- --depth 1 dir", None),  # a folder among git's flags
    ],
)
def test_clone_dests_names_the_folder_a_clone_makes(monkeypatch, argv, dests):
    assert hooks(monkeypatch).clone_dests(argv.split()) == dests


def test_a_cd_reads_its_own_home_or_oldpwd(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    fork = clone(tmp_path / "a", {"origin": FORK, "upstream": PARENT})
    one = clone(tmp_path / "b", {"origin": FORK})
    assert refusal(f"HOME={fork} cd; gh pr create -t T -b B", one)
    assert refusal(f"OLDPWD={fork} cd -; gh pr create -t T -b B", one)
    assert refusal(f"HOME={one} cd; gh pr create -t T -b B", fork)  # a cd with no folder


def test_a_refusal_after_source_or_eval_says_so(tmp_path):
    one = clone(tmp_path, {"origin": FORK})
    why = refusal("source x.sh; gh pr create -t T -b B", one) or ""
    assert "`source`" in why and "-R OWNER/REPO" in why


@pytest.mark.parametrize(
    ("command", "refused"),
    [
        ("bash -lc 'gh pr create -t T -b B'", True),
        ("bash -ec 'gh pr create -t T -b B'", True),
        ("sh -euc 'gh pr create -t T -b B'", True),
        ("bash -o pipefail -c 'gh pr create -t T -b B'", True),
        ("bash +x -c 'gh pr create -t T -b B'", True),
        ("bash -c -e 'gh pr create -t T -b B'", True),
        ("bash -lc 'gh pr create -R me/tool -t T -b B'", False),
        ("bash script.sh -c x", False),  # a script's own -c
        ('gh issue create -t "$TITLE" -R me/tool -F body.md', False),
        ('gh pr create -b B -t "$TITLE" --repo=me/tool', False),
        ("pushd +1; gh pr create -t T -b B", True),
    ],
)
def test_round_14_shapes(tmp_path, command, refused):
    fork = clone(tmp_path, {"origin": FORK, "upstream": PARENT})
    assert bool(refusal(command, fork)) is refused


@pytest.mark.parametrize(
    ("command", "text"),
    [
        (["bash", "-c", "x"], "x"),
        (["bash", "-lc", "x"], "x"),
        (["sh", "-o", "pipefail", "-c", "x"], "x"),
        (["bash", "-c", "-e", "x"], "x"),
        (["bash", "--norc", "-c", "x"], "x"),
        (["bash", "-c", "--", "x"], "x"),
        (["bash", "--rcfile", "f", "-c", "x"], "x"),
        (["bash", "script.sh"], None),
        (["bash", "-e", "script.sh"], None),
        (["bash", "-c"], None),
        (["python", "-c", "x"], None),
    ],
)
def test_shell_c_text_reads_bash_options(monkeypatch, command, text):
    assert hooks(monkeypatch).shell_c_text(command) == text


def test_the_table_holds_every_command_a_body_check_reads(monkeypatch):
    git_checks = hooks(monkeypatch)
    commands = git_checks.gh_table()["commands"]
    for key in ("pr create", "pr new", "pr edit", "pr comment", "pr review", "pr merge"):
        assert commands.get(key, {}).get("values"), key
    for key in ("issue create", "issue new", "issue edit", "issue comment", "api"):
        assert commands.get(key, {}).get("values"), key


@pytest.mark.parametrize(
    ("command", "where", "refused"),
    [
        ("function f { gh pr comment 1 -b hi; }; f", "fork", True),
        ("function f { cd {fork}; }; f; gh pr comment 1 -b hi", "one", True),
        ("find . -maxdepth 0 -exec sh -c 'gh pr comment 1 -b hi' \\;", "fork", True),
        ("find . -maxdepth 0 -exec env -C {fork} gh pr comment 1 -b hi \\;", "one", True),
        ("ls | parallel sh -c 'gh pr comment {} -b hi'", "fork", True),
        ("ls | parallel -j 2 gh pr comment {} -R me/tool -b hi", "fork", False),
        ("bash -euo pipefail -c 'gh pr comment 1 -b hi'", "fork", True),
        ("f() { gh pr create -t x -b y; }; mkdir -p nd; cd nd; cd ../../a/clone; f", "one", True),
        ("for i in 1 2; do gh pr create -t x -b y; OLDPWD={fork}; cd -; done", "one", True),
        ("f(){ gh pr create -t x -b y; }; OLDPWD={fork} cd -; f", "one", True),
        ("pushd -n {fork}; pushd; gh pr create -t x -b y", "one", True),
        ("DIRSTACK[1]={fork}; pushd; gh pr create -t x -b y", "one", True),
        ("coproc X { gh pr comment 1 -b hi; }", "fork", True),
        ("for n in 1 2; do gh pr comment $n -R github.com/me/tool -b hi; done", "fork", False),
        ('for n in 1 2; do gh pr comment "$n" -R me/tool -b hi; done', "fork", False),
        ("for n in -b x; do gh pr comment $n -R me/tool -b hi; done", "fork", True),
        ("trap 'rm -f \"$tmp\"' EXIT ERR; gh pr create -t T -b B", "one", True),
        ("trap 'rm -f x' EXIT INT TERM; gh pr create -t T -b B", "one", True),
        ("trap 'cd {fork}' ERR; false; gh pr create -t T -b B", "one", True),
        ("trap 'cd {fork}' USR1; gh pr create -t T -b B", "one", True),  # a signal it lacks
    ],
)
def test_round_14_reader_shapes(tmp_path, command, where, refused):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    fork = clone(tmp_path / "a", {"origin": FORK, "upstream": PARENT})
    one = clone(tmp_path / "b", {"origin": FORK})
    cwd = fork if where == "fork" else one
    line = command.replace("{fork}", str(fork)).replace("{one}", str(one))
    assert bool(refusal(line, cwd)) is refused


def test_a_long_line_of_loops_that_cd_stays_fast(tmp_path):
    import time

    one = clone(tmp_path, {"origin": FORK})
    for n in range(20):
        (one / f"sub{n}").mkdir()
    line = "; ".join(
        f"for p in 1 2; do cd sub{n % 20}; gh pr comment $p -b hi; cd ..; done" for n in range(400)
    )
    start = time.monotonic()
    assert refusal(line, one)  # loops: not read whole
    assert time.monotonic() - start < 20


@pytest.mark.parametrize(
    ("command", "where", "env", "refused"),
    [
        ("gh repo fork", "fork", {}, True),  # forks the repo gh picks
        ("gh repo fork me/tool", "fork", {}, False),
        ("trap 'cd {fork}' INT; gh pr create -t T -b B", "one", {}, True),
        ("trap 'cd {fork}' EXIT; gh pr create -t T -b B", "one", {}, True),
        ("find . -maxdepth 0 -exec true \\; -exec gh pr comment 1 -b hi \\;", "fork", {}, True),
        ("find . -maxdepth 0 -exec true ';' -exec gh pr comment 1 -b hi ';'", "fork", {}, True),
        ("find . -exec true \\; -exec gh pr comment 1 -R me/tool -b hi \\;", "fork", {}, False),
        ("ls | parallel --wd {fork} gh pr comment {} -b hi", "one", {}, True),
        ("ls | parallel --colsep , gh pr comment {1} -b hi", "fork", {}, True),
        ("ls | parallel --colsep , gh pr comment {1} -R me/tool -b hi", "fork", {}, False),
        ("busybox sh -c 'gh pr create -t T -b B'", "fork", {}, True),
        ("ash -c 'gh pr create -t T -b B'", "fork", {}, True),
        ("bash -oc pipefail 'gh pr create -t T -b B'", "fork", {}, True),
        (
            "declare -n R=GH_REPO; unset R; gh pr create -t T -b B",
            "fork",
            {"GH_REPO": "me/tool"},
            True,
        ),
        ("wait -p GH_REPO; gh pr create -t T -b B", "fork", {"GH_REPO": "me/tool"}, True),
        (
            "for GH_REPO in x; do :; done; gh pr create -t T -b B",
            "fork",
            {"GH_REPO": "me/tool"},
            True,
        ),
        (
            "select GH_REPO in x; do break; done; gh pr create -t T -b B",
            "fork",
            {"GH_REPO": "me/tool"},
            True,
        ),
        ("gh pr create -t T -b B", "fork", {"GH_REPO": "me/tool"}, False),
        ("gh pr comment 1 -b ';' -R me/tool", "fork", {}, False),
        ("echo ';'; gh pr comment 1 -b hi", "fork", {}, True),
    ],
)
def test_round_15_shapes(tmp_path, command, where, env, refused):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    fork = clone(tmp_path / "a", {"origin": FORK, "upstream": PARENT})
    one = clone(tmp_path / "b", {"origin": FORK})
    cwd = fork if where == "fork" else one
    assert bool(refusal(command.replace("{fork}", str(fork)), cwd, **env)) is refused


@pytest.mark.parametrize(
    ("command", "text"),
    [
        (["bash", "-oc", "pipefail", "x"], "x"),
        (["bash", "-co", "pipefail", "x"], "x"),
        (["bash", "-oo", "pipefail", "errexit", "-c", "x"], "x"),
        (["busybox", "sh", "-c", "x"], "x"),
        (["busybox", "ls", "-c", "x"], None),
        (["ash", "-c", "x"], "x"),
        (["bash", "--login", "-c", "x"], "x"),
        (["bash", "--noprofile", "script.sh"], None),
    ],
)
def test_shell_c_text_reads_option_values_and_more_shells(monkeypatch, command, text):
    assert hooks(monkeypatch).shell_c_text(command) == text


@pytest.mark.parametrize(
    ("line", "groups"),
    [
        ("find . -exec a \\; -exec b \\;", [["find", ".", "-exec", "a", ";", "-exec", "b", ";"]]),
        ("echo ';' '&&' \"|\"", [["echo", ";", "&&", "|"]]),
        ("echo 'a;b' && ls", [["echo", "a;b"], ["\0&&"], ["ls"]]),
        ('echo "x\\"y;" ; ls', [["echo", 'x"y;'], ["\0;"], ["ls"]]),
        ("echo a; ls", [["echo", "a"], ["\0;"], ["ls"]]),
    ],
)
def test_a_quoted_or_escaped_operator_is_a_word(monkeypatch, line, groups):
    git_checks = hooks(monkeypatch)
    tokens = git_checks.tokenize(line)
    assert git_checks.split_subcommands(tokens) == groups
    if "\\;" in line:  # find's escaped terminators stay words
        assert [isinstance(t, git_checks.Word) for t in tokens if t == ";"] == [True, True]


def test_the_tokenizer_splits_commands_where_bash_does(monkeypatch, tmp_path):
    # Generated lines of a logging command `c` whose words hold quoted and escaped operator
    # characters, joined by real operators: each line's commands, as bash runs them, match
    # the groups split_subcommands reads.
    git_checks = hooks(monkeypatch)
    words = ["x", "';'", r"\;", '"a;b"', "'&&'", '"|"', "'('", r"\&", r"\|", r'"x\"y;"']
    words += ["'it''s;'", r"\(", r"\)", "'a b;'", '";"', '"&&;"']
    rng = random.Random(15)
    lines = []
    for _ in range(200):
        parts = []
        for k in range(rng.randint(1, 4)):
            if k:
                parts.append(rng.choice([";", "&&", "|", "\n"]))
            parts.append(" ".join(["c", *rng.choices(words, k=rng.randint(0, 4))]))
        lines.append(" ".join(parts))
    log = tmp_path / "log"
    # One write per command, so pipeline stages logging at once never interleave.
    script = 'c() { local s; s=$(printf \'%s\\037\' c "$@"); printf \'%s\\036\' "$s" >>"$LOG"; }\n'
    script += "".join(f"{line}\nprintf '\\035' >>\"$LOG\"\n" for line in lines)
    subprocess.run(["bash", "-c", script], env={**os.environ, "LOG": str(log)}, check=True)
    ran = [
        sorted(tuple(cmd.split("\x1f")[:-1]) for cmd in chunk.split("\x1e")[:-1])
        for chunk in log.read_text().split("\x1d")[:-1]
    ]
    read = [
        sorted(
            tuple(g)
            for g in git_checks.split_subcommands(git_checks.tokenize(line) or [])
            if g[:1] == ["c"]
        )
        for line in lines
    ]
    wrong = [(line, r, b) for line, r, b in zip(lines, read, ran, strict=True) if r != b]
    assert not wrong, wrong[:3]


@pytest.mark.parametrize(
    ("command", "where", "refused"),
    [
        # a change to the remotes or the set-default mark on the same line, before or after gh
        ("gh repo fork --remote && gh pr create -t T -b B", "one", True),
        (
            "git remote add upstream https://github.com/org/tool; gh pr create -t T -b B",
            "one",
            True,
        ),
        ("git remote set-url origin https://github.com/org/tool && gh pr merge 3", "one", True),
        ("git -C . remote rename origin up; gh pr create -t T -b B", "one", True),
        ("gh repo set-default org/tool && gh pr create -t T -b B", "one", True),
        ("git config remote.origin.gh-resolved org/tool; gh pr create -t T -b B", "one", True),
        ("git config --edit; gh pr create -t T -b B", "one", True),
        ("f() { gh pr create -t T -b B; }; git remote add up {fork}; f", "one", True),
        ("gh pr create -t T -b B -R me/tool; git remote add up x", "one", False),
        ("git remote remove origin; gh pr create -t T -b B", "one", True),
        ("git remote rm origin; gh pr create -t T -b B", "one", True),
        ("git config Remote.origin.url x; gh pr create -t T -b B", "one", True),
        ("git config -e; gh pr create -t T -b B", "one", True),
        ("git config edit; gh pr create -t T -b B", "one", True),
        ("git config --unset remote.origin.gh-resolved; gh pr create -t T -b B", "one", True),
        ("git config --get-all remote.origin.url; gh pr create -t T -b B", "one", False),
        ("git config --get-regexp remote.origin; gh pr create -t T -b B", "one", False),
        ("gh repo set-default -v; gh pr create -t T -b B", "one", False),
        ("gh repo set-default --unset; gh pr create -t T -b B", "one", True),
        ("gh project link 1 --owner me --repo me/tool", "fork", False),
        ("gh project link 1 --owner me --team $T", "fork", True),
        ("git remote -v; gh pr create -t T -b B", "one", False),
        ("git remote get-url origin; gh pr create -t T -b B", "one", False),
        ("git config --get remote.origin.url; gh pr create -t T -b B", "one", False),
        ("git config get remote.origin.url; gh pr create -t T -b B", "one", False),
        ("gh repo set-default --view; gh pr create -t T -b B", "one", False),
        ("gh repo fork", "one", False),
        # commands that name their target their own way
        ("gh project link 1 --owner me --repo tool", "fork", False),
        ("gh project link 1 --owner me --team devs", "fork", False),
        ("gh project unlink 1 --owner me -T devs", "fork", False),
        ("gh project link 1 --owner me", "fork", True),
        ("gh project link 1 --owner me --repo bad:name", "fork", True),
        ("gh project link 1 --owner me --repo $R", "fork", True),
        ("gh issue develop 3 --issue-repo me/tool -n b", "fork", False),
        ("gh issue develop 3 --issue-repo me/tool -R ''", "fork", True),
        ("gh issue develop 3 -n b", "fork", True),
        # gh reads options before the subcommand too
        ("gh -X DELETE api repos/{owner}/{repo}/labels/x", "fork", True),
        ("gh --method DELETE api repos/{owner}/{repo}/labels/x", "fork", True),
        ("gh -f body=hi api repos/{owner}/{repo}/issues/3/comments", "fork", True),
        ("gh -X GET api repos/{owner}/{repo}/labels", "fork", False),
        # config keys that rewrite the URLs gh reads, and git's global options before config
        ("git config url.https://github.com/org/.insteadOf x; gh pr create -t T -b B", "one", True),
        ("git config includeIf.gitdir:~/.path x; gh pr create -t T -b B", "one", True),
        ("git config include.path x; gh pr create -t T -b B", "one", True),
        ("git config --get url.x.insteadOf; gh pr create -t T -b B", "one", False),
        ("git --git-dir=.git remote add up x; gh pr create -t T -b B", "one", True),
        ("git -c a.b=c remote add up x; gh pr create -t T -b B", "one", True),
        ("git -C . config remote.origin.url x; gh pr create -t T -b B", "one", True),
        # parallel's working folder in each spelling
        ("parallel --wd={fork} gh pr comment {} -b hi ::: 1", "one", True),
        ("parallel --workdir {fork} gh pr comment {} -b hi ::: 1", "one", True),
        ("parallel --workdir={fork} gh pr comment {} -b hi ::: 1", "one", True),
        ("parallel --work-dir {fork} gh pr comment {} -b hi ::: 1", "one", True),
        ("parallel --work-dir={fork} gh pr comment {} -b hi ::: 1", "one", True),
        ("parallel --workd {fork} gh pr comment {} -b hi ::: 1", "one", True),
        ("parallel --wor={fork} gh pr comment {} -b hi ::: 1", "one", True),
        # a remote change parallel runs
        (
            "parallel git remote add {} https://github.com/org/tool.git ::: upstream; "
            "gh pr comment 5 -b hi",
            "one",
            True,
        ),
        (
            "parallel -j1 git config remote.{}.url x ::: origin && gh pr create -t T -b B",
            "one",
            True,
        ),
        # a substitution in a subshell is placed in it, after its cd
        ('(cd {fork}; echo "$(gh pr comment 5 -b hi)")', "one", True),
        # a `&` in a compound backgrounds only the compound's own list, not a cd before it
        ("cd {fork} && { npm start & }; gh pr create -t T -b B", "one", True),
        ("cd {fork} && { true && false & }; gh pr create -t T -b B", "one", True),
        ("cd {fork} && { { true & } }; gh pr create -t T -b B", "one", True),
        ("cd {fork} && { true & wait; }; gh pr create -t T -b B", "one", True),
        ("cd {fork} && f() { true & }; gh pr create -t T -b B", "one", True),
        ("cd {fork} && function f { true & }; gh pr create -t T -b B", "one", True),
        ("cd {fork} && case x in x) true & ;; esac; gh pr create -t T -b B", "one", True),
        ("cd {fork} && if true & then :; fi; gh pr create -t T -b B", "one", True),
        ("x | { cd {fork}; gh pr create -t T -b B & }", "one", True),
        ("f() { true & cd {fork}; }; f; gh pr create -t T -b B", "one", True),
        # an array GH_REPO is never exported, whatever an earlier export said
        ("export GH_REPO=me/tool; GH_REPO[0]=me/tool; gh pr create -t T -b B", "fork", True),
        ("export GH_REPO=me/tool; unset 'GH_REPO[0]'; gh pr create -t T -b B", "fork", True),
        ("export GH_REPO=me/tool; declare -a GH_REPO; gh pr create -t T -b B", "fork", True),
        ("export GH_REPO=me/tool; GH_REPO+=(a); gh pr create -t T -b B", "fork", True),
        ("export GH_REPO=me/tool; A=(x y); gh pr create -t T -b B", "fork", True),
        # a wrapper's short options grouped or with a value attached
        ("env -vu X gh pr create -t T -b B", "fork", True),
        ("sudo -Eu me gh pr create -t T -b B", "fork", True),
        ("timeout -vk 1 5 gh pr create -t T -b B", "fork", True),
        ("timeout -sKILL 5 gh pr create -R me/tool -t T -b B", "fork", False),
        ("env -C{fork} gh pr create -t T -b B", "one", True),
        ("env -vC {fork} gh pr create -t T -b B", "one", True),
        # gh's aliases listed on one line (`gh agent-tasks, gh agent`)
        ("gh agent list", "fork", False),
        ("gh agent create -R me/tool x", "fork", False),
        ("gh agent create x", "fork", True),
        # a closing word as an argument closes nothing; after `time`, a case still has patterns
        ("echo } fi done esac; gh pr comment 5 -b hi", "one", False),
        ("time case x in x) : ;; esac; gh pr comment 5 -b hi", "one", True),
        # the unknown folder -execdir gives is no command: a RUN_DIR set on the line names none
        ("RUN_DIR=/tmp; find . -maxdepth 0 -execdir gh pr comment 5 -b hi \\;", "fork", True),
        # a closing word right after a compound ends (`esac }`, `[[ x ]] }`)
        ("cd {fork}; cd .. && { case x in x) :;; esac } & gh pr comment 5 -b hi", "one", True),
        ("cd {fork}; cd .. && { [[ -n x ]] } & gh pr comment 5 -b hi", "one", True),
        # a backquoted substitution's operators are its own
        ("cd {fork} && echo `true & true` && gh pr comment 5 -b hi", "one", True),
        ("cd {fork} && x=`true & true`; gh pr comment 5 -b hi", "one", True),
        ("echo `gh pr comment 5 -b hi`", "fork", True),
        ("echo `for i in 1; do :; done`; gh pr comment 5 -b hi", "one", True),
        # an array's words are text, never compound words
        ("a=( fi ); gh pr comment 5 -b hi", "one", True),
        ("declare -a x=( done ); gh pr comment 5 -b hi", "one", True),
        ("cd {fork} && coproc C { if :; then :; fi & }; gh pr comment 5 -b hi", "one", True),
        # an export in a compound after `time` is read as one in a compound
        ("time if true; then export GH_REPO=me/tool; fi; gh pr create -t T -b B", "fork", True),
        # a backquoted substitution is one word, blanks and all
        ("cd {fork}; T=`date +%s` gh pr comment 5 -b hi", "one", True),
        ("cd {fork}; nice -n `echo 1` gh pr comment 5 -b hi", "one", True),
        ("x=`echo a` gh pr comment 5 -b hi", "one", True),
        # a compound word right after `]]` ends the test, as after a `;`
        ("if [[ x ]] then cd {fork}; fi; gh pr comment 5 -b hi", "one", True),
        ("if ! [[ -z x ]] then cd {fork}; fi; gh pr comment 5 -b hi", "one", True),
        ("while [[ x ]] do cd {fork}; break; done; gh pr comment 5 -b hi", "one", True),
        ("echo [[ x ]] then; gh pr comment 5 -b hi", "one", False),
        # a wrapper's long option by a unique prefix, as getopt_long reads it
        ("env --chd {fork} gh pr comment 5 -b hi", "one", True),
        ("timeout --kill 1 5 env -C {fork} gh pr comment 5 -b hi", "one", True),
        ("export GH_REPO=me/tool; env --uns GH_REPO gh pr create -t T -b B", "fork", True),
        # an element of GH_REPO set anywhere on the line makes it an array, never exported
        (
            "export GH_REPO=me/tool; read 'GH_REPO[1]' </dev/null; gh pr create -t T -b B",
            "fork",
            True,
        ),
        ("export GH_REPO=me/tool; ((GH_REPO[1]=2)); gh pr create -t T -b B", "fork", True),
        ("export GH_REPO=me/tool; : ${GH_REPO[1]:=x}; gh pr create -t T -b B", "fork", True),
        ("export GH_REPO=me/tool; A[1]=x; gh pr create -t T -b B", "fork", False),
        # `env -S` splits its text into the command
        ("env -S 'gh pr comment 5 -b hi'", "fork", True),
        ("env -iS 'gh pr comment 5 -b hi'", "fork", True),
        ("sudo -E env --split-s='gh pr comment 5 -b hi'", "fork", True),
        ("env -S 'gh pr comment 5 -R me/tool -b hi'", "fork", False),
        # prose naming an element is no assignment; ionice -p runs no command
        ("export GH_REPO=me/tool; gh pr create -t T -b 'set GH_REPO[0] first'", "fork", False),
        ("export GH_REPO=me/tool; ((x=1,GH_REPO[1]=2)); gh pr create -t T -b B", "fork", True),
        ("ionice -p 123 gh pr comment 5 -b hi", "fork", False),
        # an element assignment before a command is refused by bash, which still runs it
        ("cd {fork}; x[0]=1 gh pr comment 5 -b hi", "one", True),
        ("GH_REPO[0]=me/tool gh pr comment 5 -b hi", "fork", True),
        # cd - to an OLDPWD the line set by read or as an element; cd from a variable
        ("read OLDPWD <<< {fork}; cd -; gh pr comment 5 -b hi", "one", True),
        ("OLDPWD[0]={fork}; cd -; gh pr comment 5 -b hi", "one", True),
        ("OLDPWD={fork}; cd -; gh pr comment 5 -b hi", "one", True),
        ("C=cd; $C {fork}; gh pr comment 5 -b hi", "one", True),
        ('C=cd; "$C" {fork}; gh pr comment 5 -b hi', "one", True),
        # any command word from a variable may be cd or source; one with a `/` runs a file
        ("P=python3; $P -c 1; gh pr comment 5 -b hi", "one", True),
        ("C=python; (true); C=cd; $C {fork}; gh pr comment 5 -b hi", "one", True),
        ("C=python; f() { $C {fork}; }; C=cd; f; gh pr comment 5 -b hi", "one", True),
        ("C=.; $C x.sh; gh pr comment 5 -b hi", "one", True),
        ('"$VENV/bin/python" x && gh pr comment 5 -b hi', "one", False),
        # xargs' -e, -i and -l take only an attached value
        ("echo 5 | xargs -eI gh pr comment -b hi", "fork", True),
        # an endpoint that spells its owner and repo out names them, whatever follows
        ("gh api repos/me/tool/issues/$N/comments -f body=x", "fork", False),
        ("for n in 3 4; do gh api repos/me/tool/issues/$n/comments -f body=x; done", "fork", False),
        ("gh api repos/$O/tool/issues -f title=x", "fork", True),
        # a clone gives a folder remotes a later cd may enter
        ("gh repo clone me/tool && cd tool && gh pr create -t T -b B", "one", True),
        ("git clone https://github.com/me/tool x && gh pr create -t T -b B", "one", False),
        ("git clone https://github.com/org/tool /tmp/x && gh pr create -t T -b B", "one", False),
        ("gh repo clone me/tool sub && cd sub && gh pr create -t T -b B", "one", True),
        (
            "cd {fork} && gh repo clone me/tool ../x && cd ../x && gh pr create -t T -b B",
            "one",
            True,
        ),
        ("git clone u $(pwd) && gh pr create -t T -b B", "one", True),
        ("gh repo create foo --clone=false && gh pr create -t T -b B", "one", False),
        ("gh repo create foo --public --clone && cd foo && gh pr create -t T -b B", "one", True),
        ("gh repo set-default --view=true && gh pr create -t T -b B", "one", False),
        # env reads its -S text again, options and shells too
        ("env -S '-C {fork} gh pr comment 5 -b hi'", "one", True),
        ("env -S'-C {fork}' gh pr comment 5 -b hi", "one", True),
        ("env -S '-S \"-C {fork}\" gh pr comment 5 -b hi'", "one", True),
        ("env -S 'sh -c \"cd {fork}; gh pr comment 5 -b hi\"'", "one", True),
        # `${NAME:=x}` assigns where it expands
        (": ${GIT_DIR:={fork}/.git}; export GIT_DIR; gh pr comment 5 -b hi", "one", True),
        ("unset OLDPWD; : ${OLDPWD:={fork}}; cd -; gh pr comment 5 -b hi", "one", True),
        (": $[GIT_DIR[1]=0]; gh pr comment 5 -b hi", "fork", True),
        ("env -S '#x' -C {fork} gh pr comment 5 -b hi", "one", True),  # `#`: a comment
        ("cd {fork}; cd ..; pushd - >/dev/null; gh pr comment 5 -b hi", "one", True),
        # a `/` inside an expansion is no path's
        ("C=cd; ${C/x/} {fork}; gh pr comment 5 -b hi", "one", True),
        ("`basename /x/cd` {fork}; gh pr comment 5 -b hi", "one", True),
        # env -S's own grammar
        ("cd {fork} && env -S 'X=1#2 gh pr comment 5 -b hi'", "one", True),
        ("env -S 'gh\\_pr\\_comment 5 -b hi' -C {fork}", "one", True),
        ("cd {fork} && env -S 'gh pr comment 5 -b hi \\c -R me/tool'", "one", True),
        # a name export marks while unset is exported once assigned; set -a exports all
        ("export GIT_DIR; GIT_DIR={fork}/.git; gh pr comment 5 -b hi", "one", True),
        ("declare -x GIT_DIR; GIT_DIR={fork}/.git; gh pr comment 5 -b hi", "one", True),
        ("set -a; GIT_DIR={fork}/.git; gh pr comment 5 -b hi", "one", True),
        ("(export GIT_DIR); GIT_DIR={fork}/.git; gh pr comment 5 -b hi", "one", True),
        ("(export GH_REPO); GH_REPO=me/tool; gh pr create -t T -b B", "fork", True),
        ("env -S'-C\\_{fork}\\_gh\\_pr\\_comment 5 -b hi'", "one", True),  # `_` parts words
        ("cd {fork} && env -S 'A#=1 gh pr comment 5 -b hi'", "one", True),  # env sets A#
        (
            'export GIT_DIR; v=GIT_DIR; printf -v "$v" {fork}/.git; gh pr comment 5 -b hi',
            "one",
            True,
        ),
        # what bash expands in a double-quoted -S text, env never refuses
        ('env -S "gh pr comment 5 -b $B"', "fork", True),
        ('env -S "gh pr comment 5 -b $(date)"', "fork", True),
        # an export bash may skip marks nothing for sure
        ("false && export GH_REPO; GH_REPO=me/tool; gh pr create -t T -b B", "fork", True),
        ("false && declare -x GH_REPO; GH_REPO=me/tool; gh pr create -t T -b B", "fork", True),
        ("false && export GIT_DIR; GIT_DIR={fork}/.git; gh pr comment 5 -b hi", "one", True),
        ("export GH_REPO; GH_REPO=me/tool; gh pr create -t T -b B", "fork", True),
        # every NAME=VALUE among env's operands
        ("env A=1 B#=2 gh pr create -t T -b B", "fork", True),
        # env -C DIR keeps DIR as its value, so a -S after it is still read
        ('env -C {fork} -S "gh pr comment 5 -b hi"', "one", True),
        ('env --chdir {fork} -S "gh pr comment 5 -b hi"', "one", True),
        # an empty or unknown word before gh may leave gh the command
        ("$U gh pr create -t T -b B", "fork", True),
        ("DRY=; $DRY gh pr create -t T -b B", "fork", True),
        ("X=echo; $X gh pr view 3", "fork", True),
        # brace expansion and ANSI-C quoting in a command word, as bash reads them
        ("{gh,pr} create -t T -b B", "fork", True),
        ("{cd,{fork}} && gh pr comment 5 -b hi", "one", True),
        ("$'\\x63d' {fork} && gh pr comment 5 -b hi", "one", True),
        # readonly -x is an error, no export
        ("readonly -x GH_REPO; GH_REPO=me/tool; gh pr create -t T -b B", "fork", True),
        # a -S text env_split cannot read still loses its quotes
        ("""env -S "'gh' pr create -t T -b $B\"""", "fork", True),
        # every gh repo create value option, from gh's table; an unknown git clone option both ways
        (
            "gh repo create --gitignore Python foo --clone && cd foo && gh pr create -t T -b B",
            "one",
            True,
        ),
        ("gh repo create -l mit foo --clone && cd foo && gh pr create -t T -b B", "one", True),
        (
            "git clone --revision abc https://h/o/tool x && cd x && gh pr create -t T -b B",
            "one",
            True,
        ),
        (
            "git clone --new-opt abc https://h/o/tool x && cd x && gh pr create -t T -b B",
            "one",
            True,
        ),
        # an export after a maybe-mark is an export
        ("true && export GH_REPO; export GH_REPO=me/tool; gh pr create -t T -b B", "fork", True),
        # gh's GIT_DIR in a folder a clone makes, or not there at all
        ("gh repo clone me/tool d && GIT_DIR=d/.git gh pr create -t T -b B", "one", True),
        ("GIT_DIR=nowhere/.git gh pr create -t T -b B", "one", True),
        # words that may vanish before wrappers; brace words before gh
        ("$E command gh pr create -t T -b B", "fork", True),
        ("`true` nice gh pr create -t T -b B", "fork", True),
        ("{env,gh} pr create -t T -b B", "fork", True),
        ("{,gh} pr create -t T -b B", "fork", True),
        ("$E gh pr view 3", "fork", False),
        # known values in the words before gh, read as wrappers again
        ("S=env; GH_REPO=me/tool $S -u GH_REPO gh pr create -t T -b B", "fork", True),
        ("E=-u; export GH_REPO=me/tool; env $E GH_REPO gh pr create -t T -b B", "fork", True),
        ("R=me/tool; GH_REPO=$R gh pr create -t T -b B", "fork", True),
        # a quoted brace word never moves the shell; wrappers between vanishing words count
        ("cd {fork}; '{cd,..}'; gh pr comment 5 -b hi", "one", True),
        ("$A env -C {fork} $B gh pr comment 5 -b hi", "one", True),
        ("$A env -u GH_REPO $B gh pr create -t T -b B", "fork", True),
        ("{gh,p{r,}} create -t T -b B", "fork", True),
        ("'{gh,pr}' view 3", "fork", False),
        # a quoted brace is text; a known value holding gh is gh
        ("env -u '{X,y}' gh pr create -t T -b B", "fork", True),
        ("S='gh pr'; $S create -t T -b B", "fork", True),
        ("S='nice gh'; $S pr create -t T -b B", "fork", True),
        # gh repo clone's folder, as gh's parseCloneArgs finds it
        ("gh repo clone me/tool -- mydir && cd mydir && gh pr create -t T -b B", "one", True),
        ("gh repo clone me/tool -- --bare && cd tool.git && gh pr create -t T -b B", "one", True),
        # skill publish --dry-run and --fix publish nothing
        ("gh skill publish --dry-run", "fork", False),
        ("gh skill publish --fix=false", "fork", True),
        # an element assignment whose subscript holds a blank, before a command
        ("cd {fork}; a[0 ]=1 gh pr comment 5 -b hi", "one", True),
        # a `&` after a compound backgrounds the whole and-or list it ends
        ("cd {fork} && { true; } & gh pr create -t T -b B", "one", True),
        ("cd {fork} && if true; then :; fi & gh pr create -t T -b B", "one", True),
        # the same substitution text twice, a cd between: each read where it runs
        (
            'echo "x$(gh pr create -t T -b B)"; cd {fork}; echo "$(gh pr create -t T -b B)"',
            "one",
            True,
        ),
        # a substitution is read where bash runs it: before its command, at its own place
        ('echo "gh pr create -t T"; cd {fork} && url="$(gh pr create -t T)"', "one", True),
        ('(cd {one}; echo "gh pr create -t T"); url="$(gh pr create -t T)"', "fork", True),
        ('X="$(gh pr create -t T -b B)" cd {one}', "fork", True),
        ('cd {one} 2>"$(gh pr create -t T -b B)"', "fork", True),
        ('url="$(gh pr create -t T -b B)" ; cd {fork}', "one", True),
        # the scanner's quote and escape handling
        ('''echo "$(echo ')'; gh pr create -t T -b B)"''', "fork", True),
        ('echo "$(echo ")"; gh pr create -t T -b B)"', "fork", True),
        ("""echo '"$(gh pr create -t T -b B)"'""", "fork", False),
        ("""trap 'u="$(gh pr create -t T -b B)"' EXIT""", "fork", True),
        ("git status; $GH pr create -t T -b B", "fork", True),
        # parallel: an option value naming a shell, gh joined to shell syntax
        ("parallel --tagstring 'sh {}' gh pr comment {} -b hi ::: 1", "fork", True),
        ("parallel 'cd {}&&gh pr close 1' ::: a", "fork", True),
        ("parallel 'x=$(gh pr comment {} -b hi)' ::: 1", "fork", True),
        # a fork after another change refuses, a second fork too; one read twice refuses
        ("gh repo fork --remote && gh repo fork --remote", "one", True),
        ('bash -c "echo $(gh repo fork --remote)"', "one", True),
        # parallel's working folder after a start word; a substitution in a pipeline stage
        ('parallel --tagstring "sh x" --wd {fork} gh pr comment 5 -b hi ::: a', "one", True),
        ('cd {fork} && echo "$(gh pr comment 5 -b hi)" | cat; cd {one}', "one", True),
        # more commands that give the clone remotes or change them
        ("gh repo create new --source=. --remote=upstream; gh pr create -t T -b B", "one", True),
        ("gh repo create new -s . -r upstream --push && gh issue create -t T -b B", "one", True),
        ("gh repo create new --public; gh pr create -t T -b B", "one", False),
        ("gh repo clone me/tool . && gh pr create -t T -b B", "one", True),
        ("gh repo clone me/tool other && gh pr create -t T -b B", "one", False),
        ("git clone https://github.com/me/tool . && gh pr create -t T -b B", "one", True),
        ("gh repo rename new; gh pr create -t T -b B", "one", True),
        ("git remote add upstream https://github.com/org/tool; gh repo fork", "one", True),
        ("gh repo set-default org/tool; gh repo fork --remote", "one", True),
        # parallel runs its command words through a shell, quoted or not
        ("parallel 'gh pr comment {} -b hi' ::: 1 2", "fork", True),
        ("ls | parallel 'cd {fork} && gh pr close {}'", "one", True),
        ("parallel 'gh pr comment {} -b hi -R me/tool' ::: 1", "fork", False),
        # -execdir, -okdir and parallel --wd run gh in a folder unknown here
        ("find . -name x -execdir gh pr create -t T -b B \\;", "one", True),
        ("find . -name x -okdir gh pr create -t T -b B \\;", "one", True),
        ("find . -name x -exec gh pr create -t T -b B \\;", "one", True),
        ("parallel --wd /tmp gh pr close ::: 1 2", "one", True),
        ("parallel gh pr close ::: 1 2", "one", True),
        # a gh command word held in a variable, in a loop that changes folder
        ("G=gh; for d in /tmp/x /tmp/y; do $G pr create -t T -b B; cd $d; done", "one", True),
        ("G=gh; for d in 1 2; do $G pr create -t T -b B; done", "one", True),
        # command substitutions tokenize keeps inside a word
        ('url="$(gh pr create -t T -b B)"', "fork", True),
        ('echo "Created $(gh pr create -t T -b B)"', "fork", True),
        ('gh pr view "$(gh pr create -t T -b B)"', "fork", True),
        ("x=`gh pr create -t T -b B`", "fork", True),
        ("echo `gh pr create -t T -b B`", "fork", True),
        ("bash -c 'u=\"$(gh pr create -t T -b B)\"'", "fork", True),
        ('cd {fork} && url="$(gh pr create -t T -b B)"', "one", True),
        ('url="$(cd {fork} && gh pr create -t T -b B)"', "one", True),
        ('url="$(gh pr create -t T -b B)"; cd {fork}', "one", True),
        ('url="$(gh pr create -t T -b B -R me/tool)"', "fork", False),
        ("x='$(gh pr create -t T -b B)'", "fork", False),
        ('echo "\\$(gh pr create -t T -b B)"', "fork", False),
        ('echo "$((1 + 2))"; gh pr view 3', "fork", False),
        (
            "gh pr create -R me/tool -t T --body \"$(cat <<'EOF'\nrun `gh pr create`\nEOF\n)\"",
            "fork",
            False,
        ),
    ],
)
def test_round_16_shapes(tmp_path, command, where, refused):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    fork = clone(tmp_path / "a", {"origin": FORK, "upstream": PARENT})
    one = clone(tmp_path / "b", {"origin": FORK})
    cwd = fork if where == "fork" else one
    line = command.replace("{fork}", str(fork)).replace("{one}", str(one))
    assert bool(refusal(line, cwd)) is refused


def test_a_refusal_after_a_remote_change_names_it(tmp_path):
    one = clone(tmp_path, {"origin": FORK})
    why = refusal("gh repo fork --remote && gh pr create -t T -b B", one) or ""
    assert "`gh repo fork` in the same command changes the remotes" in why


def test_the_table_builder_hides_the_users_extensions(monkeypatch):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "gh_commands", ROOT / "scripts" / "gh_commands.py"
    )
    assert spec and spec.loader
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    seen = {}

    def fake_run(args, **kw):
        seen.update(kw["env"])
        return subprocess.CompletedProcess(args, 0, stdout="")

    monkeypatch.setenv("GH_DATA_DIR", "/elsewhere")
    monkeypatch.setattr(builder.subprocess, "run", fake_run)
    builder.run_help(("pr",), "/empty")
    assert seen["XDG_DATA_HOME"] == seen["GH_CONFIG_DIR"] == "/empty"
    assert not any(
        k.startswith("GH_") and k not in ("GH_CONFIG_DIR", "GH_PAGER", "GH_NO_UPDATE_NOTIFIER")
        for k in seen
    )


def test_a_partial_clone_fetch_url_is_read_as_gh_reads_it(tmp_path):
    # git prints `URL (fetch) [blob:none]` for a partial clone; gh's remoteRE still reads URL.
    fork = clone(tmp_path, {"origin": PARENT, "fork": FORK}, push={"origin": FORK})
    _git(fork, "config", "remote.origin.partialclonefilter", "blob:none")
    _git(fork, "config", "remote.origin.promisor", "true")
    listing = subprocess.run(["git", "remote", "-v"], cwd=fork, capture_output=True, text=True)
    assert "(fetch) [blob:none]" in listing.stdout
    assert refusal("gh pr create -t T -b B", fork)


def test_every_listed_read_is_a_read_at_every_depth(monkeypatch):
    # acts_on_resolved_repo answers a listed read before it loads gh's table, so a listed
    # read that is a nested group (`gh repo license`) must hold only reads.
    (git_checks,) = load_phylax_hooks(monkeypatch, "git_checks")
    table = git_checks.gh_table()
    pairs = [f"{g} {s}" for g, subs in git_checks.GH_REPO_READS.items() for s in subs]
    nested = [p for p in pairs if p in table["groups"]]
    children = [k for k in table["commands"] for p in nested if k.startswith(p + " ")]
    assert children
    assert not [k for k in children if k.split()[2] not in git_checks.GH_NESTED_READS]


def compound_line(rng: random.Random, depth: int = 0) -> str:
    """A random line of cds and no-ops joined by every list operator, in subshells, brace
    groups, functions, case arms, ifs and loops, with `&` inside and after them."""
    atoms = ["cd fork", "cd {one}", "true", "false", ":"]
    kind = rng.random()
    if depth > 2 or kind < 0.35:
        return rng.choice(atoms)
    a, b = compound_line(rng, depth + 1), compound_line(rng, depth + 1)
    op = rng.choice([";", " && ", " || ", " | ", "\n", " & "])
    forms = [
        f"{a}{op}{b}",
        f"( {a}{op}{b} )",
        f"{{ {a}{op}{b}; }}",
        f"{{ {a}{op}{b} & }}",
        f"g{depth}() {{ {a}{op}{b} & }}; g{depth}",
        f"case x in x) {a}{op}{b} & ;; esac",
        f"if {a}; then {b} & fi",
        f"{{ {a}; }} & {b}",
        f"{{ {a}{op}{b}; }} | cat",
        f"for i in 1; do {a}{op}{b} & done",
        f"{a} && {{ {b} & }}",
        f"{a} && g{depth}() {{ {b} & }}",
        f"{a} && case x in x) {b} & ;; esac",
    ]
    return forms[min(int((kind - 0.35) / 0.65 * len(forms)), len(forms) - 1)]


def test_gh_is_read_in_the_folder_bash_runs_it_in(monkeypatch, tmp_path):
    # A differential against bash: a gh stub logs the folder each gh runs in; the guard must
    # refuse every line where one ran in the fork clone, and pass those where all ran in ONE.
    one = clone(tmp_path, {"origin": FORK})
    fork = one / "fork"
    fork.mkdir()
    _git(fork, "init", "-q")
    _git(fork, "remote", "add", "origin", FORK)
    _git(fork, "remote", "add", "upstream", PARENT)
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "gh").write_text('#!/bin/sh\npwd >> "$GHLOG"\n')
    (stub / "gh").chmod(0o755)
    rng = random.Random(19)
    lines = [f"cd fork{op}gh pr comment 5 -b hi" for op in (";", " && ", " & ", " | ", "\n")]
    # Each compound after a cd, with a `&` or a pipe inside it or after it.
    compounds = [
        "{ true & }", "{ true && false & }", "{ { true & } }", "{ true & wait; }",
        "g() { true & }; g", "function g { true & }", "case x in x) true & ;; esac",
        "if true & then :; fi", "for i in 1; do true & done", "until true & do :; done",
        "{ true | true; }", "{ true; } &", "if true; then :; fi &", "{ true; } | cat",
        "time { true & }", "time -p { true & }", "coproc { true & }", "coproc C { true & }",
        "! { true & }", "if true; then time { true; } & fi", "{ true; } && time { true & }",
        "function h { { :; } & }", "function h { if :; then :; fi & }",
        "function a { function b { :; } & }", "{ time { :; } & }", "{ coproc { :; } & }",
        "for i in 1; do time { :; } & done", "{ time case x in x) : ;; esac & }",
        "! time { true & }", "time case x in x) true & ;; esac",
    ]  # fmt: skip
    lines += [f"cd fork && {c}{op}gh pr comment 5 -b hi" for c in compounds for op in (";", " ")]
    # A test's `]]` ending before a compound word; a backquoted word with blanks.
    lines += [
        "if [[ x ]] then cd fork; fi; gh pr comment 5 -b hi",
        "while ! [[ -z x ]] do cd fork; break; done; gh pr comment 5 -b hi",
        "{ [[ x ]] } && cd fork; gh pr comment 5 -b hi",
        "cd fork; T=`date +%s` gh pr comment 5 -b hi",
        "cd fork; x=`echo a b` gh pr comment 5 -b hi",
    ]
    for _ in range(150):
        parts = [compound_line(rng) for _ in range(rng.randint(1, 3))]
        parts.insert(rng.randint(0, len(parts)), "gh pr comment 5 -b hi")
        line = parts[0]
        for part in parts[1:]:
            line += rng.choice([";", " && ", " || ", " | ", "\n"]) + part
        lines.append(line.replace("{one}", str(one)))
    git_checks = hooks(monkeypatch)
    for name in [n for n in os.environ if n.startswith("GH_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_" + KEY.upper(), "true")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    wrong, checked = [], []
    for k, line in enumerate(dict.fromkeys(lines)):
        log = tmp_path / f"gh{k}.log"
        env = {**os.environ, "PATH": f"{stub}{os.pathsep}{os.environ['PATH']}", "GHLOG": str(log)}
        subprocess.run(["bash", "-c", line], cwd=one, env=env, capture_output=True, timeout=10)
        ran = set(log.read_text().split()) if log.exists() else set()
        if not ran:
            continue
        guards = git_checks.Guards([])
        guards.run(git_checks.command_groups(line) or [], one)
        refused = KEY in guards.verdict.guards
        checked.append((line, ran, refused))
        if refused != (str(fork) in ran):
            wrong.append((line, sorted(ran), refused))
    # The guard may refuse where gh ran only in ONE when a loop, case, function, if or `{ }` on the
    # line changes the folder (it reads those bodies as run any number of times or maybe not
    # at all); nowhere else, and it never passes a gh that ran in the fork.
    shaped = ("for i in", "case x in", "() {", "{ ", "; then ")

    def not_whole(line: str) -> bool:
        text, bodies = git_checks.strip_heredocs(line)
        groups = git_checks.split_subcommands(git_checks.tokenize(text) or [])
        return bool(git_checks.unresolved_form(groups, text, bodies, line))

    odd = [w for w in wrong if not w[2] or not (any(s in w[0] for s in shaped) or not_whole(w[0]))]
    assert not odd, odd[:5]
    # The check sees both outcomes: lines with gh in the fork, and plain lines that pass.
    # Lines read exactly, without the leeway, show both outcomes: a refusal and a pass.
    plain = [c for c in checked if not any(s in c[0] for s in shaped)]
    assert any(str(fork) in r for _, r, _ in plain) and any(not d for _, _, d in plain)


@pytest.mark.parametrize(
    ("line", "groups"),
    [
        # the words that open a compound stay outside the subshell a `&` in it makes
        ("cd x && { a & }", [["cd", "x"], ["&&"], ["{"], ["("], ["a"], [")"], [";"], ["}"]]),
        ("f() { a & }", [["f"], ["("], [")"], ["{"], ["("], ["a"], [")"], [";"], ["}"]]),
        ("{ { a & } }", [["{", "{"], ["("], ["a"], [")"], [";"], ["}", "}"]]),
        (
            "time { a | b; }",
            [["time", "{"], ["("], ["a"], [")"], ["("], ["b"], [")"], [";"], ["}"]],
        ),
        (
            "time case y in y) a & ;; esac",
            [["time", "case", "y", "in"], ["("], ["a"], [")"], [";"], ["esac"]],
        ),
        (
            "cd x && case y in y) b; a & ;; esac",
            [
                ["cd", "x"],
                ["&&"],
                ["case", "y", "in"],
                ["b"],
                [";"],
                ["("],
                ["a"],
                [")"],
                [";"],
                ["esac"],
            ],
        ),
        # a group a pipe feeds is one stage: its lists run in that one subshell
        (
            "x | { a; b; } | y",
            [
                ["("],
                ["x"],
                [")"],
                ["("],
                ["{", "a"],
                [";"],
                ["b"],
                [";"],
                ["}"],
                [")"],
                ["("],
                ["y"],
                [")"],
            ],
        ),
        # after it closes, a `&` takes the compound and the list before it
        (
            "cd x && { a; } & b",
            [["("], ["cd", "x"], ["&&"], ["{", "a"], [";"], ["}"], [")"], [";"], ["b"]],
        ),
        # a closing word that is not the open compound's leaves the folder unknown
        (
            "cd x && { a; fi & }",
            [
                ["?"],
                ["cd", "x"],
                ["&&"],
                ["{", "a"],
                [";"],
                ["("],
                ["fi"],
                [")"],
                [";"],
                ["}"],
            ],
        ),
        # a compound after `function NAME {`, time or coproc scopes its own lists
        (
            "function f { { a & } }",
            [["function", "f", "{", "{"], ["("], ["a"], [")"], [";"], ["}", "}"]],
        ),
        (
            "coproc C { if b; then :; fi & }",
            [
                ["coproc", "C", "{"],
                ["("],
                ["if", "b"],
                [";"],
                ["then", ":"],
                [";"],
                ["fi"],
                [")"],
                [";"],
                ["}"],
            ],
        ),
        ("time -p { a & }", [["time", "-p", "{"], ["("], ["a"], [")"], [";"], ["}"]]),
        ("coproc C { a & }", [["coproc", "C", "{"], ["("], ["a"], [")"], [";"], ["}"]]),
    ],
)
def test_a_compound_scopes_the_subshells_its_lists_make(monkeypatch, line, groups):
    git_checks = hooks(monkeypatch)
    names = {git_checks.PUSH: "(", git_checks.POP: ")", git_checks.SEP: ";", git_checks.AND: "&&"}
    names[git_checks.SOMEWHERE] = "?"
    got = [
        [names.get(t, t) for t in g]
        for g in git_checks.split_subcommands(git_checks.tokenize(line))
    ]
    assert got == groups


@pytest.mark.parametrize(
    ("words", "tok", "starts"),
    [
        ([], "{", True),
        (["!"], "if", True),
        (["!", "x"], "{", False),
        (["time"], "{", True),
        (["time", "-p"], "{", True),
        (["time", "--"], "{", True),
        (["time", "-p", "x"], "{", False),
        (["time", "x"], "{", False),
        (["!", "time", "-p"], "while", True),
        (["function", "f"], "{", True),
        (["function", "f"], "if", True),
        (["function"], "{", False),
        (["function", "f", "x"], "{", False),
        (["x", "function", "f"], "{", False),
        (["coproc"], "{", True),
        (["coproc", "C"], "{", True),
        (["coproc", "C", "{"], "if", True),
        (["coproc", "!"], "{", True),
        (["coproc", "C", "D"], "{", False),
        (["!", "coproc", "C", "D"], "{", False),
        (["echo"], "{", False),
        (["time"], "echo", False),
        ([], "}", True),
        (["}"], "}", True),
        (["esac"], "}", True),
        (["fi", "esac"], "done", True),
        (["[[", "a", "]]"], "}", True),
        (["[[", "]]"], "fi", True),
        (["[[", "a"], "}", False),
        (["a", "]]"], "}", False),
        (["[[", "a", "]]", "b"], "}", False),
        (["echo"], "}", False),
        (["{", "a"], "}", False),
        (["time"], "}", False),
        (["coproc"], "fi", False),
        (["function", "f"], "}", False),
    ],
)
def test_a_compound_word_starts_a_command_only_where_bash_reads_one(
    monkeypatch, words, tok, starts
):
    assert hooks(monkeypatch).compound_may_start(words, tok) is starts


@pytest.mark.parametrize(
    ("tok", "lead"),
    [
        *[("!", True), ("{", True), ("time", True), ("-p", True), ("coproc", True)],
        *[("-P", False), ("COPROC", False), ("x", False), ("function", False)],
    ],
)
def test_is_lead_names_the_words_before_a_compound(monkeypatch, tok, lead):
    assert hooks(monkeypatch).is_lead(tok) is lead


@pytest.mark.parametrize(
    ("name", "wd"),
    [
        *[("--wd", True), ("--wo", True), ("--work", True), ("--workdir", True)],
        *[("--work-dir", True), ("--w", False), ("--wdx", False), ("--wait", False)],
        *[("--workdirs", False), ("-wd", False)],
    ],
)
def test_parallel_reads_its_working_folder_option_and_abbreviations(monkeypatch, name, wd):
    assert hooks(monkeypatch).is_parallel_wd(name) is wd


def test_env_split_reads_text_as_gnu_env_s_does(monkeypatch, tmp_path):
    # A differential against env itself: for generated -S texts env runs, env_split gives the
    # words env passes (with ${NAME} filled as env fills it); where env refuses, it runs nothing.
    git_checks = hooks(monkeypatch)
    printer = tmp_path / "args"
    printer.write_text("#!/bin/sh\nfor a; do printf '%s\\0' \"$a\"; done\n")
    printer.chmod(0o755)
    pieces = ["a", "b c", "\\_", "\\c", "#", "\\#", "'", '"', "\\'", '\\"', "\\\\", "\\t"]
    pieces += [" ", "\t", "${V}", "$V", "\\q", "x#y", "''", '""', "\\$"]
    rng = random.Random(25)
    texts = ["".join(rng.choices(pieces, k=rng.randint(1, 6))) for _ in range(300)]
    wrong = []
    for text in dict.fromkeys(texts):
        proc = subprocess.run(
            ["env", "-i", "V=v w", "env", "-S", f"{printer} {text}"],
            capture_output=True,
            check=False,
        )
        got = git_checks.env_split(f"{printer} {text}")
        if proc.returncode:
            continue  # env refused the text: nothing ran, whatever env_split read
        ran = proc.stdout.decode().split("\0")[:-1]
        read = [w.replace("${V}", "v w") for w in got[1:]] if got else None
        if read != ran:
            wrong.append((text, ran, got))
    assert not wrong, wrong[:5]


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("$'\\x63d'", ["cd"]),
        ("$'\\143d'", ["cd"]),
        ("$'\\u0063d'", ["cd"]),
        ("$'\\U00110000' x", ["\\U00110000", "x"]),  # past Unicode: kept as written
        ("echo $'\\c' && gh pr view 3", ["echo", "\\c", "&&", "gh", "pr", "view", "3"]),
        ("$'\\q'", ["\\q"]),
    ],
)
def test_ansi_c_quoting_reads_as_bash_reads_it(monkeypatch, text, words):
    git_checks = hooks(monkeypatch)
    assert git_checks.tokenize(git_checks.strip_heredocs(text)[0]) == words


def test_ansi_c_strings_and_braces_read_as_bash_reads_them(monkeypatch):
    # A differential against bash: generated `$'...'` strings (escapes and quotes mixed, the
    # closing quote among them) and brace words read to the words bash makes of them.
    git_checks = hooks(monkeypatch)
    rng = random.Random(27)
    esc = [
        "\\c",
        "\\\\",
        "\\'",
        "\\x63",
        "\\143",
        "\\u0064",
        "\\n",
        "\\q",
        "a",
        "'",
        " ",
        "\\c\\\\",
    ]
    ansi = ["$'" + "".join(rng.choices(esc, k=rng.randint(0, 4))) + "'" for _ in range(150)]
    parts = ["a", "", "gh", "{", "}", ",", "b", "'{'", "','", '"}"', "\\{", "\\,", "${x}"]
    braces = ["".join(rng.choices(parts, k=rng.randint(1, 7))) for _ in range(150)]
    for kind, lines in (("ansi", ansi), ("brace", braces)):
        for line in dict.fromkeys(lines):
            proc = subprocess.run(
                ["bash", "-c", f"x='${{x}}'; printf '%s\\x1f' {line} END"],
                capture_output=True,
                check=False,
            )
            if proc.returncode:
                continue  # bash could not read it either
            ran = proc.stdout.decode("utf-8", "replace").split("\x1f")[:-2]
            if kind == "ansi":
                toks = git_checks.tokenize(git_checks.strip_heredocs(f"{line} END")[0]) or []
                read = [t for t in toks[:-1]]
            else:
                # a quoted or escaped brace or comma makes the token a Word, never expanded
                toks = git_checks.tokenize(line) or []
                read = [
                    w
                    for t in toks
                    for w in ([t] if isinstance(t, git_checks.Word) else git_checks.brace_expand(t))
                ]
            assert read == ran, (kind, line, read, ran)


@pytest.mark.parametrize(
    ("word", "words"),
    [
        ("${X,,}", ["${X,,}"]),  # a parameter, never braces
        ("{x{env,}}", ["{xenv}", "{x}"]),
        ("{1..3}", ["{1..3}"]),  # a sequence stays as written
        ("{a,b}" * 7, ["{a,b}" * 7]),  # 128 words: past the limit, as written
        (
            "{a,b}" * 6,
            [w for w in ("".join(p) for p in __import__("itertools").product("ab", repeat=6))],
        ),
    ],
)
def test_brace_expansion_is_bounded_and_skips_parameters(monkeypatch, word, words):
    assert hooks(monkeypatch).brace_expand(word) == words


def test_clone_dests_read_no_switches_and_clusters(monkeypatch):
    git_checks = hooks(monkeypatch)
    assert git_checks.clone_dests(["git", "clone", "--no-progress", "https://h/o/tool"]) == ["tool"]
    assert git_checks.clone_dests(["git", "clone", "-qn", "https://h/o/tool", "d"]) == ["d"]
    assert set(git_checks.clone_dests(["git", "clone", "-qZ", "v", "https://h/o/tool"]) or []) == {
        "https://h/o/tool",
        "tool",
    }
