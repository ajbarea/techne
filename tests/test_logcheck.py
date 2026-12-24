"""Tests for techne:logging's check, logcheck.py.

Each test builds a real git repository, since the check reads tracked files only, and asserts
on the rule ids the check reports. A rule is tested on the input that should trip it and on the
nearest input that should not, so a rule that cannot fail shows up as a red test.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import LOGCHECK_SCRIPT, ROOT

GOOD_RUFF = '[tool.ruff.lint]\nselect = ["E", "G", "LOG"]\n'
GOOD_CARGO = (
    '[package]\nname = "x"\nversion = "0.1.0"\n\n[lints.clippy]\n'
    'print_stdout = "warn"\nprint_stderr = "warn"\ndbg_macro = "warn"\n'
)
GOOD_ESLINT = (
    "export default [{ rules: { 'no-console': ['error', { allow: ['warn', 'error'] }] } }];\n"
)


def make_repo(tmp_path: Path, files: dict[str, str], name: str = "r") -> Path:
    root = tmp_path / name
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    if files:
        subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    return root


def run(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(LOGCHECK_SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=root,
        check=False,
    )


def findings(tmp_path: Path, files: dict[str, str]) -> list[tuple[str, int, str]]:
    """(path, line, rule) per finding, from the JSON output."""
    root = make_repo(tmp_path, files)
    out = run(root, "--format", "json")
    assert out.returncode in (0, 1), out.stderr
    return [(f["path"], f["line"], f["rule"]) for f in json.loads(out.stdout)]


def rules(tmp_path: Path, files: dict[str, str]) -> list[str]:
    return [rule for _, _, rule in findings(tmp_path, files)]


# --- lint-python: ruff selects the G and LOG families ---------------------------------------


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        ({"pyproject.toml": GOOD_RUFF}, []),
        ({"pyproject.toml": '[tool.ruff.lint]\nextend-select = ["G", "LOG"]\n'}, []),
        ({"pyproject.toml": '[tool.ruff.lint]\nselect = ["ALL"]\n'}, []),
        ({"pyproject.toml": '[tool.ruff]\nselect = ["G", "LOG"]\n'}, []),
        ({"ruff.toml": '[lint]\nselect = ["G", "LOG"]\n'}, []),
        ({".ruff.toml": 'select = ["G", "LOG"]\n'}, []),
        ({"pyproject.toml": '[project]\nname = "x"\n'}, ["lint-python"]),
        ({}, ["lint-python"]),
        ({"pyproject.toml": '[tool.ruff.lint]\nselect = ["E"]\n'}, ["lint-python"]),
        ({"pyproject.toml": '[tool.ruff.lint]\nselect = ["G004", "LOG"]\n'}, ["lint-python"]),
        (
            {"pyproject.toml": '[tool.ruff.lint]\nselect = ["ALL"]\nignore = ["G"]\n'},
            ["lint-python"],
        ),
    ],
    ids=[
        "select",
        "extend-select",
        "all",
        "legacy-top-level",
        "ruff-toml",
        "dot-ruff-toml",
        "no-ruff-table",
        "no-config",
        "missing-families",
        "single-code-not-family",
        "family-ignored",
    ],
)
def test_lint_python(tmp_path: Path, config: dict[str, str], expected: list[str]) -> None:
    assert rules(tmp_path, {"app.py": "x = 1\n", **config}) == expected


def test_lint_python_names_the_missing_families(tmp_path: Path) -> None:
    root = make_repo(
        tmp_path, {"app.py": "x = 1\n", "pyproject.toml": '[tool.ruff.lint]\nselect = ["G"]\n'}
    )
    out = run(root)
    assert '"LOG"' in out.stdout
    assert '"G"' not in out.stdout


def test_lint_python_uses_the_closest_ruff_config(tmp_path: Path) -> None:
    files = {
        "pyproject.toml": GOOD_RUFF,
        "app.py": "x = 1\n",
        "sub/pyproject.toml": '[tool.ruff.lint]\nselect = ["E"]\n',
        "sub/mod.py": "x = 1\n",
        # A pyproject without a ruff table does not stop the walk up.
        "other/pyproject.toml": '[project]\nname = "o"\n',
        "other/mod.py": "x = 1\n",
    }
    assert findings(tmp_path, files) == [("sub/pyproject.toml", 1, "lint-python")]


def test_lint_python_follows_extend(tmp_path: Path) -> None:
    files = {
        "pyproject.toml": GOOD_RUFF,
        "sub/ruff.toml": 'extend = "../pyproject.toml"\n',
        "sub/mod.py": "x = 1\n",
    }
    assert rules(tmp_path, files) == []


def test_no_python_no_lint_python(tmp_path: Path) -> None:
    assert rules(tmp_path, {"README.md": "hi\n"}) == []


# --- lint-rust: clippy's print and dbg lints are on ------------------------------------------


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"Cargo.toml": GOOD_CARGO}, []),
        ({"Cargo.toml": '[package]\nname = "x"\nversion = "0.1.0"\n'}, ["lint-rust"]),
        (
            {
                "Cargo.toml": GOOD_CARGO.replace('dbg_macro = "warn"', 'dbg_macro = "allow"'),
            },
            ["lint-rust"],
        ),
        (
            {
                "Cargo.toml": (
                    '[package]\nname = "x"\nversion = "0.1.0"\n\n[lints.clippy]\n'
                    'print_stdout = { level = "deny", priority = 1 }\n'
                    'print_stderr = "forbid"\ndbg_macro = "warn"\n'
                ),
            },
            [],
        ),
        (
            {
                "Cargo.toml": (
                    '[workspace]\nmembers = ["app"]\n\n[workspace.lints.clippy]\n'
                    'print_stdout = "warn"\nprint_stderr = "warn"\ndbg_macro = "warn"\n'
                ),
                "app/Cargo.toml": (
                    '[package]\nname = "app"\nversion = "0.1.0"\n\n[lints]\nworkspace = true\n'
                ),
            },
            [],
        ),
        (
            {
                "Cargo.toml": '[workspace]\nmembers = ["app"]\n',
                "app/Cargo.toml": '[package]\nname = "app"\nversion = "0.1.0"\n',
            },
            ["lint-rust"],
        ),
    ],
    ids=["all-warn", "no-lints", "allowed", "table-levels", "workspace-inherit", "member-bare"],
)
def test_lint_rust(tmp_path: Path, files: dict[str, str], expected: list[str]) -> None:
    assert rules(tmp_path, files) == expected


# --- lint-js: a lint rule bans console.log ----------------------------------------------------

JS_SRC = {"package.json": '{"name": "x"}\n', "src/app.ts": "export const x = 1;\n"}


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({**JS_SRC, "eslint.config.js": GOOD_ESLINT}, []),
        (JS_SRC, ["lint-js"]),
        (
            {
                **JS_SRC,
                "eslint.config.mjs": "export default [{ rules: { 'no-console': 'off' } }];\n",
            },
            ["lint-js"],
        ),
        (
            {**JS_SRC, "eslint.config.js": "export default [{ rules: { 'no-console': 0 } }];\n"},
            ["lint-js"],
        ),
        (
            {
                **JS_SRC,
                "biome.json": (
                    '{"linter": {"rules": {"suspicious": {"noConsole": '
                    '{"level": "error", "options": {"allow": ["warn", "error"]}}}}}}\n'
                ),
            },
            [],
        ),
        (
            {
                **JS_SRC,
                "biome.jsonc": '{"linter": {"rules": {"suspicious": {"noConsole": "warn"}}}}\n',
            },
            [],
        ),
        (
            {
                **JS_SRC,
                "biome.json": '{"linter": {"rules": {"suspicious": {"noConsole": "off"}}}}\n',
            },
            ["lint-js"],
        ),
        (
            {
                "package.json": (
                    '{"name": "x", "eslintConfig": {"rules": {"no-console": "warn"}}}\n'
                ),
                "src/app.ts": "export const x = 1;\n",
            },
            [],
        ),
        ({"package.json": '{"name": "x"}\n', "src/app.test.ts": "export {};\n"}, []),
        ({"src/app.js": "export const x = 1;\n"}, []),
        ({"tool/package.json": '{"name": "t"}\n', "web/app.js": "export {};\n"}, []),
        ({"package.json": '{"name": "x"}\n', "types/index.d.ts": "export {};\n"}, []),
        (
            {
                "eslint.config.js": GOOD_ESLINT,
                "app/package.json": '{"name": "a"}\n',
                "app/src/main.ts": "export {};\n",
            },
            [],
        ),
    ],
    ids=[
        "eslint-on",
        "no-config",
        "eslint-off",
        "eslint-zero",
        "biome-on",
        "biome-jsonc",
        "biome-off",
        "package-eslintconfig",
        "tests-only",
        "no-package-json",
        "source-outside-package",
        "declarations-only",
        "config-above-package",
    ],
)
def test_lint_js(tmp_path: Path, files: dict[str, str], expected: list[str]) -> None:
    assert rules(tmp_path, files) == expected


# docs_hooks/render.mjs as docs-site's sync writes it.
SYNCED_HOOKS = "plugins/techne/skills/docs-site/templates/shared/"
SYNCED_JS = (ROOT / SYNCED_HOOKS / "docs_hooks" / "render.mjs").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"docs_hooks/render.mjs": SYNCED_JS}, []),
        (
            {"docs_hooks/render.mjs": SYNCED_JS, "docs_hooks/own.mjs": "export {};\n"},
            ["docs_hooks/package.json"],
        ),
        ({"docs_hooks/render.mjs": "export {};\n"}, ["docs_hooks/package.json"]),
        (
            {
                f"{SYNCED_HOOKS}docs_hooks/package.json": '{"name": "docs-hooks"}\n',
                f"{SYNCED_HOOKS}docs_hooks/render.mjs": SYNCED_JS + "console.log(1);\n",
            },
            [f"{SYNCED_HOOKS}docs_hooks/package.json"],
        ),
        (
            {"docs_hooks/render.mjs": SYNCED_JS, "a/package.json": "{}\n", "a/x.ts": "let a;\n"},
            ["a/package.json"],
        ),
        (
            {"docs_hooks/a.mjs": "// The canonical copy is in techne (somewhere)\nexport {};\n"},
            ["docs_hooks/package.json"],
        ),
    ],
    ids=["synced", "own-file-beside", "own-file", "canonical", "own-package", "no-folder-named"],
)
def test_lint_js_leaves_a_file_synced_from_techne_to_techne(
    tmp_path: Path, files: dict[str, str], expected: list[str]
) -> None:
    got = findings(tmp_path, {"docs_hooks/package.json": '{"name": "docs-hooks"}\n', **files})
    assert got == [(path, 1, "lint-js") for path in expected]


NODE = 'import { readFileSync } from "node:fs";\n'


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (SYNCED_JS, []),
        (NODE + 'process.stdout.write("x");\n', []),
        ('#!/usr/bin/env node\nprocess.stdout.write("x");\n', []),
        ('const fs = require("node:fs");\nconsole.error("bad");\n', []),
        (NODE + 'console.log("x");\n', ["lint-js"]),
        (NODE + "console . debug(1);\n", ["lint-js"]),
        (NODE + 'console["log"](1);\n', ["lint-js"]),
        (NODE + "console.table(x);\n", ["lint-js"]),
        (NODE + "work().then(console.log);\n", ["lint-js"]),
        (NODE + "const { log } = console;\n", ["lint-js"]),
        (NODE + "console.error(1); console.warn(2);\n", []),
        ('import {\n  a,\n  b,\n} from "node:fs";\n', []),
        ('export { a } from "node:fs";\n', []),
        ('const fs = await import("node:fs");\n', []),
        ('// uses "node:fs" once\nexport const x = 1;\n', ["lint-js"]),
        ("export const x = 1;\n", ["lint-js"]),
    ],
    ids=[
        "technes-own", "import", "shebang", "require", "logs", "logs-spaced", "logs-by-key",
        "table", "callback", "alias", "errors-only", "import-over-lines", "export-from",
        "import-call", "comment", "browser",
    ],
)  # fmt: skip
def test_lint_js_leaves_a_node_script_that_never_logs_to_the_console(
    tmp_path: Path, source: str, expected: list[str]
) -> None:
    assert rules(tmp_path, {"package.json": '{"name": "t"}\n', "tool.mjs": source}) == expected


def test_lint_js_reports_each_package_once(tmp_path: Path) -> None:
    files = {
        "a/package.json": '{"name": "a"}\n',
        "a/x.ts": "export {};\n",
        "a/y.ts": "export {};\n",
        "b/package.json": '{"name": "b"}\n',
        "b/x.ts": "export {};\n",
        "b/eslint.config.js": GOOD_ESLINT,
    }
    assert findings(tmp_path, files) == [("a/package.json", 1, "lint-js")]


# --- no-log-setup: a program's lines go somewhere ----------------------------------------------

COMMAND = GOOD_RUFF + '[project]\nname = "x"\n[project.scripts]\nx = "app.cli:main"\n'
LOGS = 'import logging\nlog = logging.getLogger(__name__)\nlog.info("up")\n'
APPLOG = (LOGCHECK_SCRIPT.parents[1] / "templates/shared/applog.py").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"src/app/cli.py": LOGS}, 1),
        ({"src/app/cli.py": "import subprocess\n"}, 1),
        ({"src/app/cli.py": "def f():\n    from urllib.request import urlopen\n"}, 1),
        ({"app.py": "import httpx\n"}, 1),
        ({"src/app/cli.py": "import json\nprint(json.dumps({}))\n"}, 0),
        ({"src/app/cli.py": LOGS, "src/app/log.py": "import logging\nlogging.basicConfig()\n"}, 0),
        ({"src/app/cli.py": LOGS + "log.addHandler(logging.StreamHandler())\n"}, 0),
        ({"src/app/cli.py": LOGS + "log.addHandler(logging.NullHandler())\n"}, 1),
        ({"src/app/cli.py": "from logging.config import dictConfig\ndictConfig({})\n" + LOGS}, 0),
        ({"src/app/cli.py": "import structlog, httpx\nstructlog.configure()\n"}, 0),
        ({"src/app/cli.py": "import httpx\nfrom loguru import logger\n"}, 0),
        ({"src/app/cli.py": LOGS + "from mcp.server.fastmcp import FastMCP\nFastMCP('x')\n"}, 0),
        ({"src/app/cli.py": LOGS + "from mcp.server import MCPServer\nMCPServer('x')\n"}, 0),
        (
            {
                "src/app/cli.py": LOGS
                + "from mcp.server import MCPServer\nMCPServer('x', log_level=None)\n"
            },
            1,
        ),
        ({"src/app/cli.py": LOGS + "import mcp.server\nmcp.server.MCPServer('x')\n"}, 0),
        (
            {
                "src/app/cli.py": LOGS
                + "from logging.config import dictConfig as dc\ndc({'version': 1})\n"
            },
            0,
        ),
        ({"src/app/cli.py": LOGS + "import applog as al\nal.setup('a', '1')\n"}, 0),
        ({"src/app/cli.py": LOGS + "import structlog as sl\nsl.configure()\n"}, 0),
        ({"src/app/cli.py": LOGS + "from structlog import configure\nconfigure()\n"}, 0),
        ({"src/app/cli.py": LOGS + "from mcp.server import fastmcp\nfastmcp.FastMCP('x')\n"}, 0),
        ({"src/app/cli.py": LOGS + "from fastmcp import FastMCP\nFastMCP('x')\n"}, 1),
        ({"src/app/cli.py": LOGS, "src/app/applog.py": APPLOG}, 1),
        ({"src/app/cli.py": LOGS + "from app import applog\napplog.setup('x', '1')\n"}, 0),
        ({"src/app/cli.py": LOGS + "from .applog import setup\nsetup('x', '1')\n"}, 0),
        ({"src/app/cli.py": LOGS + "from setuptools import setup\nsetup()\n"}, 1),
        ({"src/app/cli.py": LOGS, "scripts/x.py": "import logging\nlogging.basicConfig()\n"}, 1),
        ({"src/app/cli.py": LOGS, "tests/x.py": "import logging\nlogging.basicConfig()\n"}, 1),
        ({"src/app/cli.py": "", "scripts/x.py": "import subprocess\n"}, 0),
    ],
    ids=[
        "loggers", "child-process", "network-inside-a-function", "module", "prints-only",
        "basic-config", "handler", "null-handler", "dict-config", "structlog", "loguru",
        "sdk-fastmcp", "sdk-2", "sdk-2-off", "sdk-by-module", "alias",
        "applog-alias", "structlog-alias", "structlog-name", "sdk-submodule", "fastmcp-package",
        "copied-not-set-up", "applog-module", "applog-name", "another-setup", "set-up-in-a-script",
        "set-up-in-a-test", "work-in-a-script",
    ],
)  # fmt: skip
def test_an_installed_command_that_does_work_sets_logging_up(
    tmp_path: Path, files: dict[str, str], expected: int
) -> None:
    got = findings(tmp_path, {"pyproject.toml": COMMAND, **files})
    assert got == [("pyproject.toml", 1, "no-log-setup")] * expected


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"sweep.py": "import subprocess\nif __name__ == '__main__':\n    print(1)\n"}, []),
        ({"lib/x.py": LOGS, "release.py": "if __name__ == '__main__':\n    print(1)\n"}, []),
        ({"run.py": LOGS + "if __name__ == '__main__':\n    pass\n"}, [("run.py", 2)]),
        ({"svc/__main__.py": LOGS}, [("svc/__main__.py", 2)]),
        ({"run.py": LOGS + "if '__main__' == __name__:\n    logging.basicConfig()\n"}, []),
    ],
    ids=[
        "script-prints",
        "library-beside-a-script",
        "script-logs",
        "package-main",
        "script-set-up",
    ],
)
def test_a_script_is_asked_for_logging_only_when_it_logs(
    tmp_path: Path, files: dict[str, str], expected: list[tuple[str, int]]
) -> None:
    got = findings(tmp_path, {"pyproject.toml": GOOD_RUFF, **files})
    assert got == [(path, line, "no-log-setup") for path, line in expected]


@pytest.mark.parametrize(
    "bad", ["x = (\n", "\0", "x = " + "(" * 3000 + ")" * 3000, "x = " + "1+" * 50000 + "1"]
)
def test_a_file_that_cannot_be_parsed_does_not_hide_the_others(tmp_path: Path, bad: str) -> None:
    files = {"pyproject.toml": COMMAND, "src/app/bad.py": bad, "src/app/cli.py": LOGS}
    assert findings(tmp_path, files) == [("pyproject.toml", 1, "no-log-setup")]


@pytest.mark.parametrize("scripts", ['scripts = ["a"]', "scripts = {x = 3}", 'scripts = {x = ""}'])
def test_a_malformed_command_table_is_no_command(tmp_path: Path, scripts: str) -> None:
    project = GOOD_RUFF + f'[project]\nname = "x"\n{scripts}\n'
    assert rules(tmp_path, {"pyproject.toml": project, "app/x.py": "import socket\n"}) == []


@pytest.mark.parametrize(
    "call",
    [
        "from app import applog as al\nal.setup('x', '1')\n",
        "import app.applog as lg\nlg.setup('x', '1')\n",
        "from app.applog import setup as start\nstart('x', '1')\n",
        "import app.applog\napp.applog.setup('x', '1')\n",
    ],
)
def test_the_shared_logger_is_known_by_any_name(tmp_path: Path, call: str) -> None:
    assert rules(tmp_path, {"pyproject.toml": COMMAND, "src/app/cli.py": LOGS + call}) == []


def test_each_project_answers_for_its_own_logging(tmp_path: Path) -> None:
    files = {
        "a/pyproject.toml": COMMAND,
        "a/app/cli.py": LOGS,
        "b/pyproject.toml": COMMAND,
        "b/app/cli.py": LOGS + "logging.basicConfig()\n",
    }
    assert findings(tmp_path, files) == [("a/pyproject.toml", 1, "no-log-setup")]


def test_a_project_in_a_folder_does_not_speak_for_the_one_above(tmp_path: Path) -> None:
    files = {
        "pyproject.toml": COMMAND,
        "app/cli.py": LOGS,
        "demo/pyproject.toml": GOOD_RUFF,
        "demo/app/x.py": "import logging\nlogging.basicConfig()\n",
    }
    assert findings(tmp_path, files) == [("pyproject.toml", 1, "no-log-setup")]


@pytest.mark.parametrize(
    "table",
    [
        '[project]\nname = "x"\n[project.gui-scripts]\nx = "app:main"\n',
        '[project]\nname = "x"\n[project.entry-points.console_scripts]\nx = "app:main"\n',
        '[tool.poetry.scripts]\nx = "app:main"\n',
    ],
)
def test_a_command_is_found_wherever_it_is_declared(tmp_path: Path, table: str) -> None:
    files = {"pyproject.toml": GOOD_RUFF + table, "app/cli.py": LOGS}
    assert rules(tmp_path, files) == ["no-log-setup"]


@pytest.mark.parametrize(
    "text",
    [
        "from urllib.parse import quote\n",
        "import urllib.parse\n",
        "from http import HTTPStatus\n",
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import httpx\n",
        "from . import socket\n",
    ],
)
def test_an_import_that_does_no_work_asks_for_no_log(tmp_path: Path, text: str) -> None:
    assert rules(tmp_path, {"pyproject.toml": COMMAND, "app/cli.py": text}) == []


def test_a_script_is_judged_by_the_files_its_imports_lead_to(tmp_path: Path) -> None:
    main = "if __name__ == '__main__':\n    pass\n"
    files = {
        "pyproject.toml": GOOD_RUFF,
        "good.py": "from lib import app\n" + LOGS + main,
        "lib/__init__.py": "",
        "lib/app.py": "from . import out\n",
        "lib/out.py": "import logging\nlogging.basicConfig()\n",
        "bad.py": LOGS + main,
    }
    assert findings(tmp_path, files) == [("bad.py", 2, "no-log-setup")]


def test_the_message_names_the_command_and_what_it_does(tmp_path: Path) -> None:
    root = make_repo(
        tmp_path, {"pyproject.toml": COMMAND, "src/app/net.py": "\nimport httpx.client\n"}
    )
    out = run(root).stdout
    assert "command x" in out and "src/app/net.py:2 imports httpx" in out


def test_a_repo_opts_out_of_no_log_setup(tmp_path: Path) -> None:
    files = {
        "pyproject.toml": COMMAND,
        "src/app/cli.py": LOGS,
        ".claude/skill-context.md": "## logging\n\n- ignore: no-log-setup (a library's demo)\n",
    }
    assert rules(tmp_path, files) == []


# --- secret-in-log ----------------------------------------------------------------------------

PY_OK = {"pyproject.toml": GOOD_RUFF}


@pytest.mark.parametrize(
    ("line", "hit"),
    [
        ('logger.info("key %s", api_key)', True),
        ('log.debug(f"t={token}")', True),
        ('logging.warning("%s", self.password)', True),
        ("print(secret)", True),
        ('self._logger.error("%s", os.environ["GITHUB_TOKEN"])', True),
        ('logger.info("%s", headers["Authorization"])', True),
        ('logger.info("%s", accessToken)', True),
        ('logger.info("n=%d", len(token))', False),
        ('logger.info("set=%s", token is not None)', False),
        ('logger.info("%d", max_tokens)', False),
        ('logger.info("%s", token_count)', False),
        ('logger.info("%s", token_path)', False),
        ('logger.info("%s", pad_token_id)', False),
        ('logger.info("session %s", session_id)', False),
        ("send(token)", False),
        ("parser.error(token)", False),
        ('logger.info("token refreshed")', False),
        ('logger.info("%s", password)  # logcheck: ignore[secret-in-log]', False),
        ('logger.info("%s", password)  # logcheck: ignore', False),
        ('logger.info("%s", password)  # logcheck: ignore[stderr-for-errors]', True),
    ],
)
def test_secret_in_log_python(tmp_path: Path, line: str, hit: bool) -> None:
    files = {**PY_OK, "app.py": f"import logging, os\n{line}\n"}
    assert findings(tmp_path, files) == ([("app.py", 2, "secret-in-log")] if hit else [])


def test_secret_in_log_python_multiline_suppressed_on_any_line(tmp_path: Path) -> None:
    src = 'logger.info(\n    "%s",\n    password,  # logcheck: ignore[secret-in-log]\n)\n'
    assert rules(tmp_path, {**PY_OK, "app.py": src}) == []


def test_secret_in_log_skips_tests_and_unparsable_python(tmp_path: Path) -> None:
    files = {
        **PY_OK,
        "tests/test_app.py": "print(password)\n",
        "app_test.py": "print(password)\n",
        "broken.py": "def (:\n",
    }
    assert rules(tmp_path, files) == []


RS_OK = {"Cargo.toml": GOOD_CARGO}


@pytest.mark.parametrize(
    ("line", "hit"),
    [
        ('info!("token {}", token);', True),
        ('eprintln!("{api_key}");', True),
        ('tracing::warn!(token = %tok, "refreshed");', True),
        ('info!("len {}", token.len());', False),
        ('info!("k {}", redact(&api_key));', False),
        ('info!("k {} {}", redact(&api_key), api_key);', True),
        ('info!("token refreshed");', False),
        ('info!("{}", max_tokens);', False),
    ],
)
def test_secret_in_log_rust(tmp_path: Path, line: str, hit: bool) -> None:
    files = {**RS_OK, "src/lib.rs": f"pub fn f() {{\n    {line}\n}}\n"}
    assert findings(tmp_path, files) == ([("src/lib.rs", 2, "secret-in-log")] if hit else [])


def test_rust_test_module_is_skipped(tmp_path: Path) -> None:
    src = (
        'pub fn f() {}\n\n#[cfg(test)]\nmod tests {\n    fn t() { println!("{}", password); }\n}\n'
    )
    assert rules(tmp_path, {**RS_OK, "src/lib.rs": src}) == []


def test_rust_macro_spanning_lines(tmp_path: Path) -> None:
    src = 'pub fn f() {\n    info!(\n        "k {}",\n        api_key\n    );\n}\n'
    assert findings(tmp_path, {**RS_OK, "src/lib.rs": src}) == [("src/lib.rs", 2, "secret-in-log")]


JS_OK = {**JS_SRC, "eslint.config.js": GOOD_ESLINT}


@pytest.mark.parametrize(
    ("line", "hit"),
    [
        ("console.error(password);", True),
        ("logger.info(`k ${apiKey}`);", True),
        ('console.warn("token refreshed");', False),
        ("console.error(tokenCount);", False),
        ("console.error(mask(password));", False),
    ],
)
def test_secret_in_log_js(tmp_path: Path, line: str, hit: bool) -> None:
    files = {**JS_OK, "src/app.ts": f"export const x = 1;\n{line}\n"}
    assert findings(tmp_path, files) == ([("src/app.ts", 2, "secret-in-log")] if hit else [])


@pytest.mark.parametrize(
    ("line", "hit"),
    [
        ('echo "token: $GITHUB_TOKEN"', True),
        ('printf "%s\\n" "${API_KEY}"', True),
        ('echo "::add-mask::$TOKEN"', False),
        ('echo "$PWD"', False),
        ('echo "$CLAUDE_SESSION_ID"', False),
        ('echo "token set"', False),
        ("echo 'literal $TOKEN'", False),
        ('echo "$TOKEN" | gh auth login --with-token', False),
        ('echo "TOKEN=$TOKEN" >> "$GITHUB_ENV"', False),
    ],
)
def test_secret_in_log_shell(tmp_path: Path, line: str, hit: bool) -> None:
    files = {"scripts/run.sh": f"#!/usr/bin/env bash\n{line}\n"}
    assert findings(tmp_path, files) == ([("scripts/run.sh", 2, "secret-in-log")] if hit else [])


def test_secret_in_log_workflow(tmp_path: Path) -> None:
    wf = (
        "on: push\njobs:\n  a:\n    runs-on: ubuntu-latest\n    env:\n"
        "      TOKEN: ${{ secrets.NPM_TOKEN }}\n    steps:\n"
        '      - run: echo "${{ secrets.NPM_TOKEN }}"\n'
    )
    assert findings(tmp_path, {".github/workflows/ci.yml": wf}) == [
        (".github/workflows/ci.yml", 8, "secret-in-log")
    ]


# --- unbounded-log-file -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "hit"),
    [
        ('logging.FileHandler("app.log")', True),
        ('RotatingFileHandler("a.log")', True),
        ('RotatingFileHandler("a.log", maxBytes=1_000_000, backupCount=3)', False),
        ('RotatingFileHandler("a.log", "a", 1_000_000, 3)', False),
        ('RotatingFileHandler("a.log", maxBytes=0, backupCount=3)', True),
        ('logging.handlers.TimedRotatingFileHandler("a.log", when="D")', True),
        ('TimedRotatingFileHandler("a.log", when="D", backupCount=7)', False),
        ('logging.basicConfig(filename="a.log")', True),
        ("logging.basicConfig(level=logging.INFO)", False),
        ('logging.handlers.WatchedFileHandler("a.log")', False),
        ('cfg = {"class": "logging.FileHandler", "filename": "a.log"}', True),
        (
            'cfg = {"class": "logging.handlers.RotatingFileHandler", "maxBytes": 10, '
            '"backupCount": 2}',
            False,
        ),
    ],
)
def test_unbounded_log_file_python(tmp_path: Path, line: str, hit: bool) -> None:
    files = {**PY_OK, "app.py": f"import logging\n{line}\n"}
    assert findings(tmp_path, files) == ([("app.py", 2, "unbounded-log-file")] if hit else [])


@pytest.mark.parametrize(
    ("src", "hit"),
    [
        ('let a = tracing_appender::rolling::daily("logs", "app.log");', True),
        ('let a = rolling::never("logs", "app.log");', True),
        (
            "let a = RollingFileAppender::builder()\n        .rotation(Rotation::DAILY)\n"
            '        .max_log_files(7)\n        .build("logs");',
            False,
        ),
        (
            "let a = RollingFileAppender::builder()\n        .rotation(Rotation::DAILY)\n"
            '        .build("logs");',
            True,
        ),
        ("let b = Builder::new().rotation_strategy(RotationStrategy::KeepAll);", True),
        ("let b = Builder::new().rotation_strategy(RotationStrategy::KeepSome(5));", False),
    ],
)
def test_unbounded_log_file_rust(tmp_path: Path, src: str, hit: bool) -> None:
    files = {**RS_OK, "src/lib.rs": f"pub fn f() {{\n    {src}\n}}\n"}
    assert findings(tmp_path, files) == ([("src/lib.rs", 2, "unbounded-log-file")] if hit else [])


# --- stderr-for-errors ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "hit"),
    [
        ('echo "error: no repo"', True),
        ('echo "error: no repo" >&2', False),
        ('echo "error: no repo" 1>&2', False),
        ("printf 'FAIL: %s\\n' \"$x\"", True),
        ('echo "no errors found"', False),
        ('echo "$0: error: bad"', True),
        ('echo "Warning: low disk"', True),
        ('echo "::error::bad"', False),
        ('echo "FAIL  $x"', False),
        ('echo "FAIL: $f uses <skill-dir>"', True),
        ('echo "FAIL: $f" > report.txt', False),
        ('echo "failed to start"', False),
        ('echo "error: x"  # logcheck: ignore[stderr-for-errors]', False),
    ],
)
def test_stderr_for_errors_shell(tmp_path: Path, line: str, hit: bool) -> None:
    files = {"run.sh": f"#!/bin/sh\n{line}\n"}
    assert findings(tmp_path, files) == ([("run.sh", 2, "stderr-for-errors")] if hit else [])


@pytest.mark.parametrize(
    ("src", "hit"),
    [
        ('{ echo "fetch failed, stopping"; exit 1; }', True),
        ('cmd || { echo "fetch failed, stopping"; exit 1; }', True),
        ('echo "fetch failed, stopping"\nexit 2', True),
        ('if [ -z "$x" ]; then\n  echo "x is empty"\n  exit 1\nfi', True),
        ('{ echo "fetch failed, stopping" >&2; exit 1; }', False),
        ('echo "done"; exit 0', False),
        ('echo "done"\nexit "$rc"', False),
        ('echo "starting"\nrun_it\nexit 1', False),
        ('{ echo "x failed"; exit 1; }  # logcheck: ignore[stderr-for-errors] usage text', False),
        ('echo "fetch failed"\nexit 1  # bail', True),
        ('echo "fetch failed"\nexit 1;', True),
        ('echo "fetch failed" && exit 1', True),
        ('[ -n "$x" ] && echo "using $x" || exit 1', False),
        ('cmd && echo ok || { echo "failed" >&2; exit 1; }', False),
        ('x=$(echo "captured"); exit 1', False),
    ],
    ids=[
        "group",
        "after-or",
        "next-line",
        "if-block",
        "to-stderr",
        "exit-0",
        "exit-var",
        "not-adjacent",
        "ignored",
        "next-line-comment",
        "next-line-semicolon",
        "and-exit",
        "success-branch",
        "success-before-handler",
        "captured",
    ],
)
def test_echo_before_a_failing_exit_goes_to_stderr(tmp_path: Path, src: str, hit: bool) -> None:
    assert rules(tmp_path, {"run.sh": f"#!/bin/sh\n{src}\n"}) == (
        ["stderr-for-errors"] if hit else []
    )


def test_echo_before_a_failing_exit_in_a_workflow_asks_for_an_annotation(tmp_path: Path) -> None:
    wf = (
        "on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n      - run: |\n"
        '          echo "Pin actions to full commit SHAs."\n          exit 1\n'
    )
    root = make_repo(tmp_path, {".github/workflows/ci.yml": wf})
    out = run(root)
    assert ".github/workflows/ci.yml:7: stderr-for-errors:" in out.stdout
    assert "::error::" in out.stdout


@pytest.mark.parametrize(
    ("body", "line"),
    [
        ('    print("no manifest; freeze first")\n    return 1\n', 2),
        ("    for p in problems:\n        print(p)\n    return 1\n", 3),
        ('    print("bad")\n    sys.exit(2)\n', 2),
        ('    print("bad")\n    raise SystemExit(1)\n', 2),
        ('    print("bad")\n    return -1\n', 2),
        ('    print("bad")\n    exit(1)\n', 2),
        ('    print("bad")\n    os._exit(2)\n', 2),
        ('    print("hint", file=sys.stderr)\n    print("more")\n    raise SystemExit("x")\n', 3),
        ('    print("bad", file=sys.stderr)\n    return 1\n', None),
        ('    print("done")\n    return 0\n', None),
        ('    print("done")\n    return True\n', None),
        ('    print("done")\n    sys.exit(0)\n', None),
        ('    print("starting")\n    run()\n    return 1\n', None),
        ('    print("x")  # logcheck: ignore[stderr-for-errors] the report\n    return 1\n', None),
    ],
    ids=[
        "return-1",
        "loop",
        "sys-exit",
        "system-exit",
        "return-minus-1",
        "builtin-exit",
        "os-exit",
        "after-stderr",
        "to-stderr",
        "return-0",
        "return-bool",
        "exit-0",
        "not-adjacent",
        "ignored",
    ],
)
def test_print_before_a_failing_exit_goes_to_stderr(
    tmp_path: Path, body: str, line: int | None
) -> None:
    files = {"pyproject.toml": GOOD_RUFF, "tool.py": f"import sys\ndef main():\n{body}"}
    got = findings(tmp_path, files)
    assert got == ([("tool.py", line + 1, "stderr-for-errors")] if line else [])


def test_a_printed_summary_before_a_failing_exit_is_one_finding(tmp_path: Path) -> None:
    body = '    print("=" * 60)\n    print("2 suites failed")\n    print("=" * 60)\n    return 1\n'
    files = {"pyproject.toml": GOOD_RUFF, "tool.py": f"def main():\n{body}"}
    assert findings(tmp_path, files) == [("tool.py", 2, "stderr-for-errors")]


def test_tests_are_not_read_for_failure_prints(tmp_path: Path) -> None:
    files = {
        "pyproject.toml": GOOD_RUFF,
        "tests/test_x.py": 'def f():\n    print("x")\n    return 1\n',
    }
    assert findings(tmp_path, files) == []


@pytest.mark.parametrize(
    ("end", "expected"), [("", ["stderr-for-errors"]), (" >&2", [])], ids=["stdout", "stderr"]
)
def test_a_log_only_script_still_sends_errors_to_stderr(
    tmp_path: Path, end: str, expected: list[str]
) -> None:
    """`exec >>log 2>&1` is no exemption: v=$(get) takes stdout from the log."""
    src = f'exec >>"$log" 2>&1\nget() {{\n  echo "error: x"{end}\n  return 1\n}}\nv=$(get)\n'
    assert rules(tmp_path, {"run.sh": f"#!/bin/bash\n{src}"}) == expected


@pytest.mark.parametrize(
    ("body", "hit"),
    [
        ('    print("::error::no manifest")\n    return 1\n', False),
        ('    print(f"::error file={p}::bad")\n    return 1\n', False),
        ('    print("::group::build")\n    print("build failed")\n    return 1\n', True),
        ('    print("error::bad")\n    return 1\n', True),
        ('    print(f"{p}::error::bad")\n    return 1\n', True),
        ("    print()\n    return 1\n", True),
        ('    print("::group::tests failed")\n    return 1\n', True),
        ('    print(":: build failed")\n    return 1\n', True),
    ],
    ids=[
        "literal",
        "f-string",
        "beside-a-message",
        "no-colons",
        "value-first",
        "bare",
        "group",
        "not-a-command",
    ],
)
def test_a_printed_annotation_is_not_error_text(tmp_path: Path, body: str, hit: bool) -> None:
    files = {"pyproject.toml": GOOD_RUFF, "tool.py": f"def main(p):\n{body}"}
    assert rules(tmp_path, files) == (["stderr-for-errors"] if hit else [])


def test_continued_command_is_read_whole(tmp_path: Path) -> None:
    src = (
        "#!/bin/sh\nprintf 'FAIL: %s\\n' \\\n    \"$x\" >&2\nprintf 'FAIL: %s\\n' \\\n    \"$x\"\n"
    )
    assert findings(tmp_path, {"run.sh": src}) == [("run.sh", 4, "stderr-for-errors")]


def test_shebang_script_without_extension_is_scanned(tmp_path: Path) -> None:
    files = {"bin/tool": '#!/usr/bin/env bash\necho "error: x"\n', "bin/data": 'echo "error: x"\n'}
    assert findings(tmp_path, files) == [("bin/tool", 2, "stderr-for-errors")]


def test_stderr_for_errors_workflow_asks_for_an_annotation(tmp_path: Path) -> None:
    wf = (
        "on: push\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n"
        '      - run: |\n          echo "error: bad"\n          echo "::error::bad"\n'
    )
    root = make_repo(tmp_path, {".github/workflows/ci.yml": wf})
    out = run(root)
    assert ".github/workflows/ci.yml:7: stderr-for-errors:" in out.stdout
    assert "::error::" in out.stdout
    assert ":8:" not in out.stdout


# --- ci-logs-not-uploaded ---------------------------------------------------------------------

WF_HEAD = "on: push\njobs:\n"
WRITES = (
    "  test:\n    runs-on: ubuntu-latest\n    steps:\n"
    "      - run: make test 2>&1 | tee logs/test.log\n"
)


def upload(cond: str | None) -> str:
    step = "      - uses: actions/upload-artifact@v7\n"
    if cond is not None:
        step += f"        if: {cond}\n"
    return step + "        with:\n          name: logs\n          path: logs/\n"


@pytest.mark.parametrize(
    ("body", "hit"),
    [
        (WRITES, True),
        (WRITES + upload("failure()"), False),
        (WRITES + upload("${{ always() }}"), False),
        (WRITES + upload("'!cancelled()'"), False),
        (WRITES + upload(None), True),
        (
            WRITES + "  other:\n    runs-on: ubuntu-latest\n    steps:\n" + upload("failure()"),
            True,
        ),
        (
            "  test:\n    runs-on: ubuntu-latest\n    steps:\n"
            "      - run: pytest --log-file=pytest.log\n",
            True,
        ),
        ("  test:\n    runs-on: ubuntu-latest\n    steps:\n      - run: make test\n", False),
    ],
    ids=[
        "no-upload",
        "on-failure",
        "always",
        "not-cancelled",
        "success-only",
        "other-job-uploads",
        "log-file-flag",
        "no-log-written",
    ],
)
def test_ci_logs_not_uploaded(tmp_path: Path, body: str, hit: bool) -> None:
    got = findings(tmp_path, {".github/workflows/ci.yml": WF_HEAD + body})
    assert [r for _, _, r in got] == (["ci-logs-not-uploaded"] if hit else [])


# --- log-file-tracked -------------------------------------------------------------------------


def test_log_file_tracked(tmp_path: Path) -> None:
    files = {
        "build.log": "x\n",
        "tests/fixtures/run.log": "x\n",
        "fixtures/a.log": "x\n",
        "datasets/logs/a.log": "x\n",
        "datasets/logs/run-1/b.log": "x\n",
    }
    root = make_repo(tmp_path, files)
    (root / "untracked.log").write_text("x\n")
    out = run(root, "--format", "json")
    got = [(f["path"], f["rule"], f["message"]) for f in json.loads(out.stdout)]
    assert [(p, r) for p, r, _ in got] == [
        ("build.log", "log-file-tracked"),
        ("datasets/logs/a.log", "log-file-tracked"),
    ]
    assert got[0][2] == "a log file is committed → delete it and ignore *.log"
    assert "2 log files are committed under datasets/logs/" in got[1][2]
    assert '"- skip: datasets/logs/"' in got[1][2]


# --- scope: vendored paths and the skill-context section --------------------------------------


def test_vendored_paths_are_skipped(tmp_path: Path) -> None:
    files = {
        **JS_OK,
        "node_modules/x/index.js": "console.log(password);\n",
        "dist/app.js": "console.log(password);\n",
        "site/app.js": "console.log(password);\n",
        "vendor/x.sh": 'echo "error: x"\n',
    }
    assert rules(tmp_path, files) == []


def test_skill_context_ignores_rules_and_skips_paths(tmp_path: Path) -> None:
    files = {
        **JS_SRC,
        "legacy/run.sh": '#!/bin/sh\necho "error: x"\n',
        "run.sh": '#!/bin/sh\necho "error: x"\n',
        ".claude/skill-context.md": (
            "## repo\n\nA repo.\n\n## logging\n\n"
            "- ignore: lint-js (the site ships no runtime JS logging)\n"
            "- skip: legacy/\n\n## audit\n\n- ignore: stderr-for-errors\n"
        ),
    }
    assert findings(tmp_path, files) == [("run.sh", 2, "stderr-for-errors")]


# --- the command line -------------------------------------------------------------------------


def test_clean_repo_exits_zero(tmp_path: Path) -> None:
    root = make_repo(
        tmp_path, {**PY_OK, "app.py": "import logging\nlogger = logging.getLogger(__name__)\n"}
    )
    out = run(root)
    assert out.returncode == 0
    assert out.stdout.strip() == "logging standard ✓"


def test_findings_exit_one_sorted(tmp_path: Path) -> None:
    root = make_repo(
        tmp_path,
        {
            "b.sh": '#!/bin/sh\necho "error: b"\n',
            "a.sh": '#!/bin/sh\necho "x"\necho "error: a"\necho "error: c"\n',
        },
    )
    out = run(root)
    assert out.returncode == 1
    lines = out.stdout.strip().splitlines()
    assert [ln.split(" ", 1)[0] for ln in lines[:-1]] == ["a.sh:3:", "a.sh:4:", "b.sh:2:"]
    assert lines[-1] == "3 findings"


def test_not_a_repo_exits_two(tmp_path: Path) -> None:
    out = run(tmp_path)
    assert out.returncode == 2
    assert "not a git repository" in out.stderr


def test_github_format_escapes(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"a,b.sh": '#!/bin/sh\necho "error: 100%"\n'})
    out = run(root, "--format", "github")
    line = out.stdout.strip().splitlines()[0]
    assert line.startswith("::warning file=a%2Cb.sh,line=2,title=logcheck stderr-for-errors::")
    assert out.returncode == 1


def test_summary_covers_every_repo_and_exits_zero(tmp_path: Path) -> None:
    good = make_repo(tmp_path, {**PY_OK, "app.py": "x = 1\n"}, name="good")
    bad = make_repo(
        tmp_path, {"run.sh": '#!/bin/sh\necho "error: x"\necho "fail: y"\n'}, name="bad"
    )
    out = run(tmp_path, "--summary", str(good), str(bad), str(tmp_path / "missing"))
    assert out.returncode == 0
    assert out.stdout.splitlines() == [
        "good: logging standard ✓",
        "bad: 2 findings (stderr-for-errors 2) → run /techne:logging there",
        f"missing: not a git repository at {tmp_path / 'missing'}",
    ]


def test_undecodable_file_is_skipped(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {})
    (root / "x.sh").write_bytes(b'#!/bin/sh\necho "error: \xff"\n')
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    assert run(root).returncode == 0


# --- reproduced edge cases --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "src"),
    [
        ("src/app.tsx", 'export const A = () => <p>Don\'t panic</p>;\nconsole.log("t", token);\n'),
        ("src/app.ts", 'const r = /"/g;\nconsole.log("t", token);\n'),
        ("src/lib.rs", 'pub fn f() {\n    let q = \'"\';\n    info!("{}", api_key);\n}\n'),
    ],
    ids=["jsx-apostrophe", "js-regex-quote", "rust-char-quote"],
)
def test_a_stray_quote_does_not_hide_later_calls(tmp_path: Path, path: str, src: str) -> None:
    files = {**JS_OK, **RS_OK, path: src}
    got = [(p, r) for p, _, r in findings(tmp_path, files)]
    assert got == [(path, "secret-in-log")]


def test_cfg_test_hides_only_the_item_it_marks(tmp_path: Path) -> None:
    src = (
        "#[cfg(test)]\nmod tests;\n\n#[cfg(test)]\nmod more {\n"
        '    fn t() { info!("{}", password); }\n}\n'
        'pub fn f() {\n    info!("{}", api_key);\n}\n'
    )
    assert findings(tmp_path, {**RS_OK, "src/lib.rs": src}) == [("src/lib.rs", 9, "secret-in-log")]


def test_skip_keeps_a_leading_dot(tmp_path: Path) -> None:
    wf = 'on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n      - run: echo "error: x"\n'
    files = {
        ".github/workflows/ci.yml": wf,
        ".claude/skill-context.md": "## logging\n\n- skip: .github/\n",
    }
    assert rules(tmp_path, files) == []


def test_template_placeholders_and_unknown_rules_are_left_out_loudly(tmp_path: Path) -> None:
    files = {
        "out/run.sh": '#!/bin/sh\necho "error: x"\n',
        ".claude/skill-context.md": (
            "## logging\n- ignore: <rule>, ... (<why this repo opts out>)\n"
            "- skip: <path prefix the check leaves out, e.g. legacy/>\n- ignore: no-such-rule\n"
        ),
    }
    root = make_repo(tmp_path, files)
    out = run(root)
    assert "out/run.sh:2: stderr-for-errors" in out.stdout
    assert "placeholder" in out.stderr
    assert "'no-such-rule' is not a logcheck rule" in out.stderr


@pytest.mark.parametrize(
    ("line", "hit"),
    [
        ('print("set" if token else "unset")', False),
        ('logger.info("%s", token.startswith("ghp_"))', False),
        ('logger.info("%s", hash(token))', False),
        ('logger.info("%d", CHARS_PER_TOKEN)', False),
        ('log.info("login", password=pw)', True),
        ('log.info("login", password="***")', False),
        ('log.info("login", password=redact(pw))', False),
    ],
)
def test_secret_in_log_python_round_one(tmp_path: Path, line: str, hit: bool) -> None:
    files = {**PY_OK, "app.py": f"{line}\n"}
    assert findings(tmp_path, files) == ([("app.py", 1, "secret-in-log")] if hit else [])


@pytest.mark.parametrize(
    ("path", "line", "hit"),
    [
        ("src/lib.rs", 'info!(token = %redact(t), "x");', False),
        ("src/app.ts", "console.log({ token: redact(t) });", False),
        ("src/app.ts", "console.log({ token: t });", True),
        ("src/app.ts", "this.logger.info(token);", True),
        ("src/app.ts", "this.log.debug(apiKey);", True),
    ],
)
def test_field_names_and_member_loggers(tmp_path: Path, path: str, line: str, hit: bool) -> None:
    body = f"pub fn f() {{\n    {line}\n}}\n" if path.endswith(".rs") else f"export {{}};\n{line}\n"
    got = findings(tmp_path, {**JS_OK, **RS_OK, path: body})
    assert got == ([(path, 2, "secret-in-log")] if hit else [])


def test_shell_secret_names_are_environment_variables(tmp_path: Path) -> None:
    src = '#!/bin/sh\nfor token in a b; do\n  echo "$token"\ndone\necho "$API_TOKEN"\n'
    assert findings(tmp_path, {"run.sh": src}) == [("run.sh", 5, "secret-in-log")]


def test_a_symlink_or_device_is_not_read(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {})
    (root / "zero.sh").symlink_to("/dev/zero")
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    out = subprocess.run(
        [sys.executable, str(LOGCHECK_SCRIPT)], cwd=root, capture_output=True, text=True,
        timeout=30, check=False,
    )  # fmt: skip
    assert out.returncode == 0


def test_a_file_too_deep_to_parse_is_named_not_fatal(tmp_path: Path) -> None:
    deep = "logger.info(" + " + ".join(["a"] * 5000) + ")\n"
    root = make_repo(tmp_path, {**PY_OK, "deep.py": deep, "run.sh": '#!/bin/sh\necho "error: x"\n'})
    out = run(root)
    assert "run.sh:2: stderr-for-errors" in out.stdout
    assert out.returncode == 1


@pytest.mark.parametrize(
    ("src", "hit"),
    [
        ('{ echo "error: x"; exit 1; } >&2', False),
        ('{\n  echo "error: x"\n  exit 1\n} >&2', False),
        ('cat <<EOT\necho "error: x"\nEOT', False),
        ('cat <<\'EOT\'\necho "error: x"\nEOT\necho "error: y"', True),
    ],
    ids=["group-one-line", "group-multi-line", "heredoc", "after-heredoc"],
)
def test_stderr_groups_and_heredocs(tmp_path: Path, src: str, hit: bool) -> None:
    got = rules(tmp_path, {"run.sh": f"#!/bin/sh\n{src}\n"})
    assert got == (["stderr-for-errors"] if hit else [])


def test_workflow_error_to_stderr_still_needs_an_annotation(tmp_path: Path) -> None:
    wf = 'on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n      - run: echo "error: x" >&2\n'
    assert rules(tmp_path, {".github/workflows/ci.yml": wf}) == ["stderr-for-errors"]


def test_upload_before_the_log_is_written_does_not_count(tmp_path: Path) -> None:
    body = (
        "  test:\n    runs-on: x\n    steps:\n" + upload("failure()") + WRITES.split("steps:\n")[1]
    )
    got = findings(tmp_path, {".github/workflows/ci.yml": WF_HEAD + body})
    assert [r for _, _, r in got] == ["ci-logs-not-uploaded"]


@pytest.mark.parametrize(
    ("src", "hit"),
    [
        ('let a = rolling::Builder::new().rotation(Rotation::DAILY).build("l");', True),
        (
            "let a = rolling::Builder::new().rotation(Rotation::DAILY)"
            '.max_log_files(3).build("l");',
            False,
        ),
        (
            "let a = RollingFileAppender::builder().rotation(Rotation::NEVER)"
            '.max_log_files(5).build("l");',
            True,
        ),
    ],
)
def test_unbounded_rust_round_one(tmp_path: Path, src: str, hit: bool) -> None:
    files = {**RS_OK, "src/lib.rs": f"pub fn f() {{\n    {src}\n}}\n"}
    assert rules(tmp_path, files) == (["unbounded-log-file"] if hit else [])


def test_unbalanced_code_stays_fast(tmp_path: Path) -> None:
    # Both shapes: a call cut off by a `;`, and one never closed at all.
    src = "export {};\n" + "console.log(a, (b;\n" * 10000 + "console.log(a, (b\n" * 10000
    root = make_repo(tmp_path, {**JS_OK, "src/app.ts": src})
    out = subprocess.run(
        [sys.executable, str(LOGCHECK_SCRIPT)], cwd=root, capture_output=True, text=True,
        timeout=20, check=False,
    )  # fmt: skip
    assert out.returncode == 0


def test_a_symlink_to_a_file_outside_the_repo_is_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside.sh"
    outside.write_text('#!/bin/sh\necho "error: x"\n')
    root = make_repo(tmp_path, {})
    (root / "link.sh").symlink_to(outside)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    assert run(root).returncode == 0


# --- heredocs, symlinked configs, more secret shapes ------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "mask=$(( 1 << bits ))",
        'y="a << EOF b"',
        "# cat <<EOF",
        'echo "usage <<file>>"',
    ],
    ids=["arithmetic", "quoted", "comment", "quoted-echo"],
)
def test_a_double_angle_that_is_not_a_heredoc(tmp_path: Path, line: str) -> None:
    src = f'#!/bin/bash\n{line}\necho "error: x"\n'
    assert findings(tmp_path, {"run.sh": src}) == [("run.sh", 3, "stderr-for-errors")]


def test_a_heredoc_in_one_run_block_does_not_reach_the_next(tmp_path: Path) -> None:
    wf = (
        "on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n"
        "      - run: |\n          cat <<EOF\n          body\n"
        '      - run: echo "error: bad"\n'
    )
    assert findings(tmp_path, {".github/workflows/ci.yml": wf}) == [
        (".github/workflows/ci.yml", 9, "stderr-for-errors")
    ]


@pytest.mark.parametrize("target", ["Cargo.toml", ".claude/skill-context.md", "pyproject.toml"])
def test_a_config_symlinked_to_a_device_is_not_read(tmp_path: Path, target: str) -> None:
    root = make_repo(tmp_path, {"app.py": "x = 1\n", "src/lib.rs": "pub fn f() {}\n"})
    (root / target).parent.mkdir(parents=True, exist_ok=True)
    (root / target).symlink_to("/dev/zero")
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    out = subprocess.run(
        [sys.executable, str(LOGCHECK_SCRIPT)], cwd=root, capture_output=True, text=True,
        timeout=30, check=False,
    )  # fmt: skip
    assert out.returncode in (0, 1)


@pytest.mark.parametrize(
    ("line", "hit"),
    [
        ('logger.info("n", token=token_count)', False),
        ('logger.info("n", api_key=settings.api_key_set)', False),
        ('logger.info("n", password=None if x else "***")', False),
        ('logger.info("x", extra={"token": tok})', True),
        ('logger.info("x", extra={"token": len(tok)})', False),
        ('logger.info("%s", id_token)', True),
        ('logger.info("%d", id_token_count)', False),
    ],
)
def test_secret_in_log_python_round_two(tmp_path: Path, line: str, hit: bool) -> None:
    files = {**PY_OK, "app.py": f"{line}\n"}
    assert findings(tmp_path, files) == ([("app.py", 1, "secret-in-log")] if hit else [])


@pytest.mark.parametrize(
    ("line", "hit"),
    [
        ("console.log({ token: token.length });", False),
        ("console.log({ token: tokenCount });", False),
        ('console.log(token ? "set" : "unset");', False),
        ("console.log(user.password === undefined);", False),
        ("console.log(apiKey!);", True),
    ],
)
def test_secret_in_log_js_round_two(tmp_path: Path, line: str, hit: bool) -> None:
    files = {**JS_OK, "src/app.ts": f"export {{}};\n{line}\n"}
    assert findings(tmp_path, files) == ([("src/app.ts", 2, "secret-in-log")] if hit else [])


def test_rust_comparison_is_not_logged(tmp_path: Path) -> None:
    src = 'pub fn f() {\n    info!("{}", token == expected);\n}\n'
    assert rules(tmp_path, {**RS_OK, "src/lib.rs": src}) == []


def test_an_escaped_quote_does_not_hide_a_heredoc(tmp_path: Path) -> None:
    src = '#!/bin/bash\necho don\\\'t && cat <<EOF\necho "error: body"\nEOF\n'
    assert rules(tmp_path, {"run.sh": src}) == []


# --- refusal-without-inputs: a refusal names what it compared -------------------------------

BARE = "refusal-without-inputs"


def refusal_hits(tmp_path: Path, files: dict[str, str], path: str) -> list[int]:
    return [line for p, line, rule in findings(tmp_path, files) if p == path and rule == BARE]


@pytest.mark.parametrize(
    ("line", "hit"),
    [
        ('log.warning("refused: pane belongs to another session")', True),
        ('log.warning("pane %s != %s: refused", want, got)', False),
        ('log.warning("refused", extra={"want": want, "got": got})', False),
        ('log.warning("refused", want=want, got=got)', False),
        ('log.info("refused", extra={"want": want})', True),
        ('log.debug("request denied: %s", reason)', True),
        ('log.log(logging.WARNING, "access denied")', True),
        ('log.exception("rejected")', False),
        ('print("refusing to export: gate failed", file=sys.stderr)', True),
        ('print(f"refusing to export: {gate} failed", file=sys.stderr)', False),
        ('print(f"refusing to export", file=sys.stderr)', True),
        ('sys.stderr.write("checksum mismatch\\n")', True),
        ('print("non-blocking read")', False),
        ('print("well-formed input")', False),
        ('print("job un-blocked")', False),
        ('print("blocked-list reloaded")', False),
        ("log.warning(message)", False),
        ('log.warning("refused")  # logcheck: ignore[refusal-without-inputs]', False),
        ('log.info("%d sent, %d blocked", sent, blocked)', False),
        ('log.info("rejected %d duplicate rows", n)', False),
        ('log.info(f"{n} rejected")', False),
        ('print("NOT blocked (unexpected)")', False),
        ('log.warning("signature mismatch: %s", name)', False),
        ('print(f"refused {path}")', False),
    ],
)
def test_refusal_without_inputs_python(tmp_path: Path, line: str, hit: bool) -> None:
    files = {**PY_OK, "app.py": f"import logging, sys\n{line}\n"}
    assert refusal_hits(tmp_path, files, "app.py") == ([2] if hit else [])


@pytest.mark.parametrize(
    ("line", "hit"),
    [
        ('tracing::warn!("refused: pane taken");', True),
        ('warn!(pane = %pane, owner = %owner, "refused: pane taken");', False),
        ('warn!("refused: pane {pane} taken by {owner}");', False),
        ('warn!("refused: {} != {}", a, b);', False),
        ('info!(pane = %pane, "refused");', True),
        ('eprintln!(r#"permission denied"#);', True),
        ('eprintln!("{{literal}} denied");', True),
        ('eprintln!("unblocked");', False),
        ('dbg!("refused");', False),
        ('info!("{n} rejected");', False),
    ],
)
def test_refusal_without_inputs_rust(tmp_path: Path, line: str, hit: bool) -> None:
    files = {**RS_OK, "src/lib.rs": f"pub fn f() {{\n    {line}\n}}\n"}
    assert refusal_hits(tmp_path, files, "src/lib.rs") == ([2] if hit else [])


@pytest.mark.parametrize(
    ("line", "hit"),
    [
        ('console.warn("request rejected");', True),
        ("console.warn(`request rejected: ${reason}`);", False),
        ('console.error("request rejected:", reason);', False),
        ('logger.info("request rejected", { reason });', True),
        ('console.log("request rejected", reason);', True),
        ('console.warn("request " + "rejected");', True),
        ('console.warn("request accepted");', False),
        ("console.log(`mismatch=${n}`);", False),
    ],
)
def test_refusal_without_inputs_js(tmp_path: Path, line: str, hit: bool) -> None:
    files = {**JS_OK, "src/app.ts": f"export {{}};\n{line}\n"}
    assert refusal_hits(tmp_path, files, "src/app.ts") == ([2] if hit else [])


@pytest.mark.parametrize(
    ("line", "hit"),
    [
        ('echo "launch refused: --settings sets a credential" >&2', True),
        ('echo "launch refused: $KEY is set" >&2', False),
        ("printf 'refused %s\\n' \"$1\" >&2", False),
        ('echo "refused: $(id -u) is root" >&2', False),
        ("echo 'refused: $X is literal' >&2", True),
        ('echo "::error::refused, pane taken"', True),
        ('echo "unblocked" >&2', False),
        ("echo denied; return", False),
        ('echo "denied" >&2', True),
        ("{ echo denied; } >&2", True),
        ('echo "  -d   deny all requests"', False),
        ('msg=$(echo "access denied")', False),
        ('echo "blocked=$n"', False),
        ('echo "access denied" 1>&2', True),
        ('echo "access denied" 2>>err.log >&2', True),
        ('echo "ok: the crons joined (a refusal is sent to you)"', False),
        ('echo "done, nothing refused"', False),
        ('echo "access denied" 1>&2  # see the docs', True),
        ('echo "denied" 2>/dev/null', False),
        ('echo "access denied" 2>&1 >&2' + " 2>/dev/null" * 9, True),
        ('echo "access denied" 2>> err.log >&2', True),
        (
            'echo "ladder 1080>720>480>360>240>144>120>100>90>80>70>60>50>40>30>20>10>12>14"',
            False,
        ),
    ],
)
def test_refusal_without_inputs_shell(tmp_path: Path, line: str, hit: bool) -> None:
    files = {"run.sh": f"#!/bin/sh\n{line}\n"}
    assert refusal_hits(tmp_path, files, "run.sh") == ([2] if hit else [])


def test_a_success_word_does_not_hide_a_python_refusal(tmp_path: Path) -> None:
    files = {
        "app.py": "import logging\nlog = logging.getLogger(__name__)\n"
        'log.warning("ok: request refused")\n'
    }
    assert refusal_hits(tmp_path, files, "app.py") == [3]


@pytest.mark.serial
def test_a_long_line_of_arrows_is_read_in_linear_time(tmp_path: Path) -> None:
    import time

    lines = [
        'echo "denied' + " >a" * 16000 + '"',
        'echo "denied" ' + "1" * 100000 + ">",
        'echo "access denied"' + " " * 100000 + "x",
    ]
    files: dict[str, str] = {"run.sh": "#!/bin/sh\n" + "\n".join(lines) + "\n"}
    start = time.perf_counter()
    refusal_hits(tmp_path, files, "run.sh")
    assert time.perf_counter() - start < 2.0


def test_a_refusal_in_a_test_file_is_not_read(tmp_path: Path) -> None:
    files = {**PY_OK, "tests/test_app.py": 'print("refused")\n'}
    assert refusal_hits(tmp_path, files, "tests/test_app.py") == []


@pytest.mark.parametrize("name", ["test_push.sh", "fleet/test_ci.bash", "run_test.sh", "x.bats"])
def test_a_shell_test_file_is_not_read(tmp_path: Path, name: str) -> None:
    files = {name: '#!/bin/sh\necho "the push is refused"\n'}
    assert refusal_hits(tmp_path, files, name) == []


def test_a_shell_test_file_is_still_checked_for_secrets(tmp_path: Path) -> None:
    files = {"test_deploy.sh": '#!/bin/sh\necho "token is $API_TOKEN"\necho "refused"\n'}
    assert findings(tmp_path, files) == [("test_deploy.sh", 2, "secret-in-log")]


def test_a_workflow_one_word_refusal_is_a_message(tmp_path: Path) -> None:
    wf = (
        "on: push\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n"
        '      - run: echo "denied"\n'
    )
    assert refusal_hits(tmp_path, {".github/workflows/ci.yml": wf}, ".github/workflows/ci.yml") == [
        6
    ]


def test_the_refusal_fix_never_asks_for_a_secret(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"run.sh": '#!/bin/sh\necho "hmac mismatch" >&2\n'})
    (finding,) = json.loads(run(root, "--format", "json").stdout)
    assert finding["rule"] == BARE
    assert (
        "secret, or a digest or signature made from one, is named, never shown"
        in finding["message"]
    )


# --- logger-copy-drift: a copy of the shared logger is techne's file, byte for byte -------------

SHARED = LOGCHECK_SCRIPT.parents[1] / "templates" / "shared"
LOGGER = (SHARED / "applog.py").read_text(encoding="utf-8")
SCHEMA = (SHARED / "log_schema.json").read_text(encoding="utf-8")
SAMPLES = (SHARED / "log_samples.jsonl").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("path", "text", "hit"),
    [
        ("src/app/applog.py", LOGGER, False),
        ("src/app/applog.py", LOGGER + "\n", True),
        ("tests/fixtures/log_schema.json", SCHEMA, False),
        ("tests/fixtures/log_schema.json", SCHEMA.replace("4096", "4097", 1), True),
        ("tests/fixtures/log_samples.jsonl", SAMPLES, False),
        ("tests/fixtures/log_samples.jsonl", SAMPLES + "{}\n", True),
        ("src/app/applog.py", "LIMIT = 1\n", False),  # the repo's own file
        ("src/app/logger.py", LOGGER, True),  # another name, which no sync finds
        ("vendor/applog.py", LOGGER + "\n", False),
        ("vendor/logger.py", LOGGER, False),
        ("tests/fixtures/log_lines.jsonl", SAMPLES, True),
        ("src/app/applog.py", LOGGER + "# " + "x" * 1_000_000 + "\n", True),  # any size
        (
            "tests/test_shape.py",
            '"""See techne (plugins/techne/skills/logging/templates/shared/)."""\n',
            False,
        ),
        ("sources.json", '["techne (plugins/techne/skills/logging/templates/shared/)"]\n', False),
    ],
)
def test_logger_copy_drift(tmp_path: Path, path: str, text: str, hit: bool) -> None:
    got = [f for f in findings(tmp_path, {path: text}) if f[2] == "logger-copy-drift"]
    assert got == ([(path, 1, "logger-copy-drift")] if hit else [])


def test_logger_copy_drift_names_the_way_out_and_can_be_ignored(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"ruff.toml": 'lint.select = ["G", "LOG"]\n'})
    (root / "log_schema.json").write_text(SCHEMA + "\n", encoding="utf-8")
    assert run(root).returncode == 0  # not tracked yet
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    out = run(root)
    assert out.returncode == 1 and "sync_logger.py" in out.stdout
    assert "logger-copy-drift 1" in run(root, "--summary", ".").stdout
    (root / ".claude").mkdir()
    (root / ".claude/skill-context.md").write_text("## logging\n\n- ignore: logger-copy-drift\n")
    assert run(root).returncode == 0


@pytest.mark.parametrize(
    ("path", "name"),
    [
        ("a/logger.py", "applog.py"),
        ("a/lines.jsonl", "log_samples.jsonl"),
        ("a/line.json", "log_schema.json"),
    ],
)
def test_a_renamed_copy_is_told_its_name(tmp_path: Path, path: str, name: str) -> None:
    text = (SHARED / name).read_text(encoding="utf-8")
    assert run(make_repo(tmp_path, {path: text})).stdout.count(f"name it {name}\n") == 1


def test_a_copy_in_another_encoding_or_with_other_line_ends(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"ruff.toml": 'lint.select = ["G", "LOG"]\n', "applog.py": LOGGER})
    (root / "applog.py").write_bytes(LOGGER.replace("\n", "\r\n").encode())
    assert run(root).returncode == 0
    (root / "applog.py").write_bytes(LOGGER.encode() + b"# caf\xe9\n")
    assert "logger-copy-drift" in run(root).stdout


def test_the_users_git_settings_change_nothing(tmp_path: Path) -> None:
    files = {
        "ruff.toml": 'lint.select = ["G", "LOG"]\n',
        "a/applog.py": LOGGER + "\n",
        "b/logger.py": LOGGER,
    }
    root = make_repo(tmp_path, files)
    before = run(root).stdout
    assert before.count("logger-copy-drift") == 2
    for key, value in (("submodule.recurse", "true"), ("color.ui", "always")):
        subprocess.run(["git", "-C", str(root), "config", key, value], check=True)
    assert run(root).stdout == before


def test_a_git_error_costs_only_the_copy_rule(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"app.log": "x\n"})
    subprocess.run(["git", "-C", str(root), "config", "grep.threads", "many"], check=True)
    out = run(root)
    assert "log-file-tracked" in out.stdout and "logger-copy-drift not checked" in out.stderr


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs a file it cannot read")
def test_a_copy_that_cannot_be_read_costs_only_itself(tmp_path: Path) -> None:
    root = make_repo(
        tmp_path, {"a/applog.py": LOGGER, "b/applog.py": LOGGER + "\n", "app.log": "x\n"}
    )
    (root / "a/applog.py").chmod(0)
    out = run(root)
    (root / "a/applog.py").chmod(0o600)
    assert "log-file-tracked" in out.stdout and "b/applog.py:1: logger-copy-drift" in out.stdout
    assert "a/applog.py: not checked" in out.stderr


def test_a_copy_that_is_a_link_or_deleted_is_not_read(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"ruff.toml": 'lint.select = ["G", "LOG"]\n', "a/applog.py": LOGGER})
    (root / "a/applog.py").unlink()
    (root / "log_schema.json").symlink_to("/dev/zero")
    (tmp_path / "outside.jsonl").write_text(SAMPLES + "{}\n", encoding="utf-8")
    (root / "log_samples.jsonl").symlink_to(tmp_path / "outside.jsonl")
    subprocess.run(
        ["git", "-C", str(root), "add", "log_schema.json", "log_samples.jsonl"], check=True
    )
    assert run(root).returncode == 0
