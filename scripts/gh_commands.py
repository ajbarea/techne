"""Build phylax's table of gh commands from the installed gh's own help.

For every command in a gh group that phylax's repo guard checks (a group outside
git_checks.GH_NO_REPO), the table records whether the command takes `-R/--repo`, whether its
`-h` is help (in `gh repo edit` it is `--homepage`), and which of its options take a value,
so the guard reads a command's options as gh does. gh runs with empty config and data folders,
so a user's aliases and extensions (found under XDG_DATA_HOME) never enter the table or run.

    uv run python scripts/gh_commands.py           # rewrite the table
    uv run python scripts/gh_commands.py --check   # exit 1 when gh's help says otherwise
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
HOOKS = ROOT / "plugins" / "phylax" / "hooks"
TABLE = HOOKS / "gh_commands.json"
sys.path.insert(0, str(HOOKS))
from git_checks import GH_HELP_TOPICS, GH_NO_REPO  # noqa: E402  # ty: ignore[import-not-found]

# `-h, --homepage URL   Repository home page URL`, `--fill[=true|false]   ...`: a flag takes a
# value when a type word follows it; `[=...]` marks one that takes a value only after `=`.
FLAG_RE = re.compile(r"^\s+(?:-(\w), )?--([\w-]+)(\[=[^\]]*\])?(?: (\S+))?(?:\s{2,}|$)")
ENTRY_RE = re.compile(r"^\s+([\w-]+):\s")
# Value options cobra hides from help (MarkDeprecated), read from gh's source.
HIDDEN_VALUES = {"issue develop": ["--issue-repo"]}


def run_help(path: tuple[str, ...], config: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GH_")}
    env.update(GH_CONFIG_DIR=config, XDG_DATA_HOME=config, GH_PAGER="cat", NO_COLOR="1")
    env.update(GH_NO_UPDATE_NOTIFIER="1")
    try:
        out = subprocess.run(
            ["gh", *path, "--help"], capture_output=True, text=True, env=env, timeout=30
        )
    except subprocess.TimeoutExpired:
        sys.exit(f"gh {' '.join(path)} --help ran past 30 s")
    if out.returncode:
        sys.exit(f"gh {' '.join(path)} --help exited {out.returncode}: {out.stderr.strip()}")
    return out.stdout


def sections(text: str) -> dict[str, list[str]]:
    """The help text's sections by heading (an unindented upper-case line)."""
    out: dict[str, list[str]] = {}
    head = ""
    for line in text.splitlines():
        if line and not line[0].isspace() and line.upper() == line and line.strip():
            head = line.strip()
            out[head] = []
        elif head:
            out[head].append(line)
    return out


def subcommands(secs: dict[str, list[str]]) -> list[str]:
    names = []
    for head, lines in secs.items():
        if "COMMANDS" in head and head != "ALIAS COMMANDS":
            names += [m.group(1) for line in lines if (m := ENTRY_RE.match(line))]
    return names


def aliases(secs: dict[str, list[str]]) -> list[str]:
    """The names an ALIASES section gives the command: `gh agent-tasks, gh agent` is two."""
    return [
        part.split()[-1]
        for line in secs.get("ALIASES", [])
        for part in line.split(",")
        if part.strip()
    ]


def leaf(secs: dict[str, list[str]], path: str) -> dict[str, object]:
    """One command's facts: R (it takes -R/--repo), h (its -h is help), values (its options
    that take a value), and `is`, the command's own name when PATH reaches it by an alias."""
    repo, help_h, values = False, True, set(HIDDEN_VALUES.get(path, []))
    for line in secs.get("FLAGS", []) + secs.get("INHERITED FLAGS", []):
        m = FLAG_RE.match(line)
        if not m:
            continue
        short, name, optional, kind = m.groups()
        if name == "repo" and short == "R":
            repo = True
            continue
        if name == "help":
            continue
        if short == "h":
            help_h = False
        if kind and not optional:
            values |= {f"--{name}", *([f"-{short}"] if short else [])}
    return {"R": repo, "h": help_h, "values": sorted(values)}


def build() -> dict[str, object]:
    version = subprocess.run(["gh", "--version"], capture_output=True, text=True, check=True)
    with tempfile.TemporaryDirectory() as config:
        top = subcommands(sections(run_help((), config)))
        commands: dict[str, dict[str, object]] = {}
        groups: list[str] = []
        # Each command as reached (an alias of it or of its group) and by its own name.
        level = [((g,), (g,)) for g in top if g not in GH_NO_REPO]
        with ThreadPoolExecutor(8) as pool:
            while level:
                # A command reached by several aliases has one help text: run it once.
                owns = list(dict.fromkeys(own for _, own in level))
                helps = dict(zip(owns, pool.map(lambda o: run_help(o, config), owns), strict=True))
                nxt = []
                for path, own in level:
                    text = helps[own]
                    secs = sections(text)
                    subs = subcommands(secs)
                    for name in [path[-1], *aliases(secs)]:
                        reached = (*path[:-1], name)
                        if subs:
                            groups.append(" ".join(reached))
                            nxt += [((*reached, s), (*own, s)) for s in subs]
                            continue
                        spec = leaf(secs, " ".join(own))
                        if reached != own:
                            spec["is"] = " ".join(own)
                        commands[" ".join(reached)] = spec
                level = nxt
    return {
        "gh": version.stdout.split()[2],
        "groups": sorted(groups),
        "commands": dict(sorted(commands.items())),
    }


def no_repo_gaps() -> list[str]:
    """What GH_NO_REPO gets wrong for this gh: an alias of a group it lists (`at` for
    attestation) that it lacks, and a help topic GH_HELP_TOPICS lacks or names wrongly (a
    topic that became a command group would otherwise go unchecked)."""
    with tempfile.TemporaryDirectory() as config:
        top = sections(run_help((), config))
        topics = {m.group(1) for line in top.get("HELP TOPICS", []) if (m := ENTRY_RE.match(line))}
        listed = [g for g in subcommands(top) if g in GH_NO_REPO]
        with ThreadPoolExecutor(8) as pool:
            names = {a for text in pool.map(lambda g: run_help((g,), config), listed)
                     for a in aliases(sections(text))}  # fmt: skip
    return sorted((names - GH_NO_REPO) | (topics ^ GH_HELP_TOPICS))


def dump(table: dict[str, object]) -> str:
    return json.dumps(table, indent=1) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail when the table differs")
    args = parser.parse_args()
    table = build()
    if args.check:
        # The version stamp says which gh it was read from; only what gh's help says counts.
        held = json.loads(TABLE.read_text())
        same = {**held, "gh": ""} == {**table, "gh": ""}
        print("gh_commands.json matches" if same else "gh_commands.json differs; rebuild it")
        gaps = no_repo_gaps()
        if gaps:
            print(f"GH_NO_REPO or GH_HELP_TOPICS in git_checks.py is wrong about {', '.join(gaps)}")
        return 0 if same and not gaps else 1
    text = dump(table)
    TABLE.write_text(text)
    print(f"wrote {TABLE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
