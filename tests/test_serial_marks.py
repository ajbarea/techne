"""Enforce `@pytest.mark.serial` on tight wall-clock bounds and fixed-sleep readiness races.

`make test-unit` runs the suite across pytest-xdist workers first (`-m "not serial"`), then runs
cases marked `serial` alone. A tight wall-clock limit or a fixed `time.sleep` before a signal,
kill, or deadline assertion flakes under worker contention unless marked `serial` (#542).
"""

from __future__ import annotations

import ast
import pathlib
import textwrap
from collections.abc import Sequence
from dataclasses import dataclass

import pytest

TESTS_DIR = pathlib.Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent

# #540 marked every sub-second <= 2 s bound serial (0.5, 1, 2); unmarked bounds start at 5 s.
TIGHT_BOUND_SECONDS = 2.0

CLOCK_ATTRS = frozenset({"time", "monotonic", "perf_counter"})
PROCESS_KILL_CMDS = frozenset({"kill", "kill-server", "pkill", "killall"})
DEADLINE_CALL_ATTRS = frozenset(
    {"wait", "communicate", "run", "Popen", "call", "check_call", "check_output"}
)
SLEEP_ALLOWLIST: dict[tuple[str, str], str] = {
    (
        "tests/test_stale_restart.py",
        "test_handoff_cancel_is_remembered",
    ): "readiness wait owed, #542",
    (
        "tests/test_stale_restart.py",
        "test_handoff_keeps_waiting_for_a_late_exit_and_resumes",
    ): "readiness wait owed, #542",
    (
        "tests/test_stale_restart.py",
        "test_handoff_closing_or_interrupting_the_countdown_cancels",
    ): "readiness wait owed, #542",
    (
        "tests/test_stale_restart.py",
        "test_handoff_ctrl_c_while_waiting_stops_the_wait_without_a_traceback",
    ): "readiness wait owed, #542",
}


@dataclass(frozen=True)
class _Imports:
    time_modules: frozenset[str]
    clock_names: frozenset[str]
    sleep_names: frozenset[str]
    os_modules: frozenset[str]
    kill_names: frozenset[str]


def _is_serial_expr(expr: ast.expr) -> bool:
    if isinstance(expr, ast.Call):
        expr = expr.func
    if not (isinstance(expr, ast.Attribute) and expr.attr == "serial"):
        return False
    return (isinstance(expr.value, ast.Name) and expr.value.id == "mark") or (
        isinstance(expr.value, ast.Attribute) and expr.value.attr == "mark"
    )


def _pytestmark_has_serial(stmts: list[ast.stmt]) -> bool:
    for stmt in stmts:
        value: ast.expr | None = None
        if isinstance(stmt, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "pytestmark" for t in stmt.targets
        ):
            value = stmt.value
        elif (
            isinstance(stmt, ast.AnnAssign)
            and isinstance(stmt.target, ast.Name)
            and stmt.target.id == "pytestmark"
        ):
            value = stmt.value
        if value is None:
            continue
        items = value.elts if isinstance(value, (ast.List, ast.Tuple)) else [value]
        if any(_is_serial_expr(item) for item in items):
            return True
    return False


def _numeric_value(expr: ast.expr, constants: dict[str, float]) -> float | None:
    if (
        isinstance(expr, ast.Constant)
        and isinstance(expr.value, (int, float))
        and not isinstance(expr.value, bool)
    ):
        return float(expr.value)
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.USub):
        inner = _numeric_value(expr.operand, constants)
        return -inner if inner is not None else None
    if isinstance(expr, ast.Name):
        return constants.get(expr.id)
    return None


def _collect_imports(nodes: Sequence[ast.AST] | ast.AST) -> _Imports:
    seq = nodes if isinstance(nodes, Sequence) else list(ast.walk(nodes))
    time_mods, clock_names, sleep_names = set(), set(), set()
    os_mods, kill_names = set(), set()
    for node in seq:
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name
                if alias.name == "time":
                    time_mods.add(bound)
                elif alias.name == "os":
                    os_mods.add(bound)
        elif isinstance(node, ast.ImportFrom):
            if node.module == "time":
                for alias in node.names:
                    bound = alias.asname or alias.name
                    if alias.name in CLOCK_ATTRS:
                        clock_names.add(bound)
                    elif alias.name == "sleep":
                        sleep_names.add(bound)
            elif node.module == "os":
                for alias in node.names:
                    if alias.name in ("kill", "killpg"):
                        kill_names.add(alias.asname or alias.name)
    return _Imports(
        time_modules=frozenset(time_mods),
        clock_names=frozenset(clock_names),
        sleep_names=frozenset(sleep_names),
        os_modules=frozenset(os_mods),
        kill_names=frozenset(kill_names),
    )


def _merge_imports(a: _Imports, b: _Imports) -> _Imports:
    return _Imports(
        time_modules=a.time_modules | b.time_modules,
        clock_names=a.clock_names | b.clock_names,
        sleep_names=a.sleep_names | b.sleep_names,
        os_modules=a.os_modules | b.os_modules,
        kill_names=a.kill_names | b.kill_names,
    )


def _is_clock_call(node: ast.expr, imports: _Imports) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        return func.value.id in imports.time_modules and func.attr in CLOCK_ATTRS
    return isinstance(func, ast.Name) and func.id in imports.clock_names


def _is_clock_diff(node: ast.expr, imports: _Imports) -> bool:
    return (
        isinstance(node, ast.BinOp)
        and isinstance(node.op, ast.Sub)
        and _is_clock_call(node.left, imports)
    )


def _is_diff_expr(node: ast.expr, imports: _Imports, diff_vars: set[str]) -> bool:
    return _is_clock_diff(node, imports) or (isinstance(node, ast.Name) and node.id in diff_vars)


def _tight_bound_hit(
    assert_node: ast.Assert,
    imports: _Imports,
    diff_vars: set[str],
    constants: dict[str, float],
) -> float | None:
    for node in ast.walk(assert_node.test):
        if not isinstance(node, ast.Compare):
            continue
        for left, op, right in zip(
            [node.left, *node.comparators[:-1]], node.ops, node.comparators, strict=True
        ):
            if isinstance(op, (ast.Lt, ast.LtE)) and _is_diff_expr(left, imports, diff_vars):
                bound = _numeric_value(right, constants)
                if bound is not None and bound <= TIGHT_BOUND_SECONDS:
                    return bound
            if isinstance(op, (ast.Gt, ast.GtE)) and _is_diff_expr(right, imports, diff_vars):
                bound = _numeric_value(left, constants)
                if bound is not None and bound <= TIGHT_BOUND_SECONDS:
                    return bound
    return None


def _fixed_sleep_seconds(
    node: ast.AST, imports: _Imports, constants: dict[str, float]
) -> float | None:
    if not isinstance(node, ast.Call):
        return None
    func = node.func
    is_sleep = (
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and func.value.id in imports.time_modules
        and func.attr == "sleep"
    ) or (isinstance(func, ast.Name) and func.id in imports.sleep_names)
    if not is_sleep or not node.args:
        return None
    seconds = _numeric_value(node.args[0], constants)
    return seconds if seconds is not None and seconds > 0 else None


def _kill_signal_deadline_reason(
    node: ast.AST, imports: _Imports, diff_vars: set[str]
) -> str | None:
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Attribute):
            if func.attr in ("kill", "send_signal", "terminate"):
                return func.attr
            if (
                isinstance(func.value, ast.Name)
                and func.value.id in imports.os_modules
                and func.attr in ("kill", "killpg")
            ):
                return f"os.{func.attr}"
            if func.attr in DEADLINE_CALL_ATTRS:
                if any(kw.arg == "timeout" for kw in node.keywords):
                    return f"{func.attr}(timeout=...)"
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                        if sub.value in PROCESS_KILL_CMDS:
                            return f"cmd:{sub.value}"
        elif isinstance(func, ast.Name) and func.id in imports.kill_names:
            return func.id
    elif isinstance(node, ast.Assert):
        for cmp in ast.walk(node.test):
            if not isinstance(cmp, ast.Compare):
                continue
            for left, op, right in zip(
                [cmp.left, *cmp.comparators[:-1]], cmp.ops, cmp.comparators, strict=True
            ):
                if isinstance(op, (ast.Lt, ast.LtE)) and (
                    _is_diff_expr(left, imports, diff_vars) or _is_clock_call(left, imports)
                ):
                    return "deadline-assert"
                if isinstance(op, (ast.Gt, ast.GtE)) and (
                    _is_diff_expr(right, imports, diff_vars) or _is_clock_call(right, imports)
                ):
                    return "deadline-assert"
    return None


def _stmt_header_exprs(stmt: ast.stmt) -> list[ast.AST]:
    """Direct expressions on a statement, without descending into compound child bodies."""
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return []
    if isinstance(stmt, (ast.For, ast.AsyncFor)):
        return [stmt.iter]
    if isinstance(stmt, (ast.While, ast.If)):
        return [stmt.test]
    if isinstance(stmt, (ast.With, ast.AsyncWith)):
        return [item.context_expr for item in stmt.items]
    if isinstance(stmt, ast.Match):
        return [stmt.subject]
    if isinstance(stmt, (ast.Try, ast.TryStar)):
        return []
    return [stmt]


def _update_diff_vars(stmt: ast.stmt, imports: _Imports, diff_vars: set[str]) -> None:
    targets: Sequence[ast.expr] = ()
    value: ast.expr | None = None
    if isinstance(stmt, ast.Assign):
        targets, value = stmt.targets, stmt.value
    elif isinstance(stmt, ast.AnnAssign):
        targets, value = [stmt.target], stmt.value
    if value is None:
        return
    is_diff = _is_clock_diff(value, imports)
    for target in targets:
        if isinstance(target, ast.Name):
            if is_diff:
                diff_vars.add(target.id)
            else:
                diff_vars.discard(target.id)


def _iter_unmarked_tests(
    body: list[ast.stmt], inherited_serial: bool = False
) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    found: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    for stmt in body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and stmt.name.startswith(
            "test_"
        ):
            is_serial = inherited_serial or any(_is_serial_expr(d) for d in stmt.decorator_list)
            if not is_serial:
                found.append(stmt)
        elif isinstance(stmt, ast.ClassDef) and stmt.name.startswith("Test"):
            class_serial = inherited_serial or any(_is_serial_expr(d) for d in stmt.decorator_list)
            found.extend(_iter_unmarked_tests(stmt.body, class_serial))
    return found


def _scan_function(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    mod_imports: _Imports,
    constants: dict[str, float],
) -> tuple[list[tuple[int, float]], list[tuple[int, str]]]:
    imports = _merge_imports(mod_imports, _collect_imports(fn))
    diff_vars: set[str] = set()
    tight_hits: list[tuple[int, float]] = []
    sleep_hits: list[tuple[int, str]] = []
    first_sleep_pos: tuple[int, int] | None = None

    def walk(stmts: list[ast.stmt], *, in_loop: bool, in_finally: bool) -> None:
        nonlocal first_sleep_pos
        for stmt in stmts:
            _update_diff_vars(stmt, imports, diff_vars)
            if isinstance(stmt, ast.Assert):
                bound = _tight_bound_hit(stmt, imports, diff_vars, constants)
                if bound is not None:
                    tight_hits.append((stmt.lineno, bound))
            for root in _stmt_header_exprs(stmt):
                for node in ast.walk(root):
                    pos = (getattr(node, "lineno", 0), getattr(node, "col_offset", 0))
                    if not in_loop and not in_finally and first_sleep_pos is None:
                        if _fixed_sleep_seconds(node, imports, constants) is not None:
                            first_sleep_pos = pos
                    elif not in_finally and first_sleep_pos is not None and pos > first_sleep_pos:
                        reason = _kill_signal_deadline_reason(node, imports, diff_vars)
                        if reason is not None:
                            sleep_hits.append((getattr(node, "lineno", stmt.lineno), reason))
            if isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
                walk(stmt.body, in_loop=True, in_finally=in_finally)
                walk(stmt.orelse, in_loop=in_loop, in_finally=in_finally)
            elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                walk(stmt.body, in_loop=in_loop, in_finally=in_finally)
            elif isinstance(stmt, ast.If):
                walk(stmt.body, in_loop=in_loop, in_finally=in_finally)
                walk(stmt.orelse, in_loop=in_loop, in_finally=in_finally)
            elif isinstance(stmt, (ast.Try, ast.TryStar)):
                walk(stmt.body, in_loop=in_loop, in_finally=in_finally)
                for handler in stmt.handlers:
                    walk(handler.body, in_loop=in_loop, in_finally=in_finally)
                walk(stmt.orelse, in_loop=in_loop, in_finally=in_finally)
                # Exclude `finally:` teardown cleanup (e.g. `proc.kill()`) from sleep follow-ups.
                walk(stmt.finalbody, in_loop=in_loop, in_finally=True)
            elif isinstance(stmt, ast.Match):
                for case in stmt.cases:
                    walk(case.body, in_loop=in_loop, in_finally=in_finally)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                walk(stmt.body, in_loop=False, in_finally=in_finally)

    walk(fn.body, in_loop=False, in_finally=False)
    return tight_hits, sleep_hits


def scan_module_source(
    source: str, filename: str = "<test>"
) -> tuple[list[tuple[str, int, float]], list[tuple[str, int, str]]]:
    """Return (tight_bound_hits, sleep_followup_hits) for unmarked tests in `source`."""
    tree = ast.parse(source, filename=filename)
    if _pytestmark_has_serial(tree.body):
        return [], []
    constants: dict[str, float] = {}
    for stmt in tree.body:
        if (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
        ):
            val = _numeric_value(stmt.value, constants)
            if val is not None:
                constants[stmt.targets[0].id] = val
    mod_imports = _collect_imports(tree.body)
    tight: list[tuple[str, int, float]] = []
    sleeps: list[tuple[str, int, str]] = []
    for fn in _iter_unmarked_tests(tree.body):
        fn_tight, fn_sleeps = _scan_function(fn, mod_imports, constants)
        tight.extend((fn.name, line, bound) for line, bound in fn_tight)
        sleeps.extend((fn.name, line, reason) for line, reason in fn_sleeps)
    return tight, sleeps


def _test_files() -> list[pathlib.Path]:
    return sorted(
        path
        for path in TESTS_DIR.rglob("*.py")
        if path.name.startswith("test_") or path.name.endswith("_test.py")
    )


def test_tight_wall_clock_bounds_carry_serial_mark() -> None:
    violations: list[str] = []
    for path in _test_files():
        rel = path.relative_to(ROOT).as_posix()
        tight, _ = scan_module_source(path.read_text(encoding="utf-8"), filename=rel)
        for name, line, bound in tight:
            violations.append(
                f"{rel}:{line} {name}: bound <= {TIGHT_BOUND_SECONDS}s ({bound:g}s)"
                " lacks @pytest.mark.serial"
            )
    assert not violations, "\n".join(violations)


def test_fixed_sleep_before_signal_kill_or_deadline_carries_serial_mark() -> None:
    violations: list[str] = []
    for path in _test_files():
        rel = path.relative_to(ROOT).as_posix()
        _, sleeps = scan_module_source(path.read_text(encoding="utf-8"), filename=rel)
        for name, line, reason in sleeps:
            if (rel, name) in SLEEP_ALLOWLIST:
                continue
            violations.append(
                f"{rel}:{line} {name}: fixed time.sleep before {reason} lacks @pytest.mark.serial"
            )
    assert not violations, "\n".join(violations)


def test_sleep_allowlist_entries_still_apply() -> None:
    by_rel: dict[str, set[str]] = {}
    for rel, name in SLEEP_ALLOWLIST:
        by_rel.setdefault(rel, set()).add(name)
    stale: list[str] = []
    for rel, expected in sorted(by_rel.items()):
        _, sleeps = scan_module_source((ROOT / rel).read_text(encoding="utf-8"), filename=rel)
        seen = {name for name, _, _ in sleeps}
        for name in sorted(expected - seen):
            stale.append(f"{rel}::{name} no longer trips the sleep check; drop it from allowlist")
    assert not stale, "\n".join(stale)


@pytest.mark.parametrize(
    "snippet",
    [
        "import time\ndef test_x():\n    s = time.monotonic()\n"
        "    assert time.monotonic() - s < 1.5\n",
        "import time\ndef test_x():\n    s = time.time()\n    assert time.time() - s <= 2.0\n",
        "from time import perf_counter\ndef test_x():\n    s = perf_counter()\n"
        "    assert perf_counter() - s < 0.5\n",
        "import time\ndef test_x():\n    s = time.monotonic()\n"
        "    elapsed = time.monotonic() - s\n    assert elapsed < 1\n",
        "import time\ndef test_x():\n    s = time.monotonic()\n"
        "    assert True and 2.0 > time.monotonic() - s\n",
        "import time\nBUDGET = 1.0\ndef test_x():\n    s = time.monotonic()\n"
        "    assert time.monotonic() - s < BUDGET\n",
    ],
)
def test_scanner_flags_unmarked_tight_wall_clock_bounds(snippet: str) -> None:
    tight, _ = scan_module_source(snippet)
    assert len(tight) == 1


@pytest.mark.parametrize(
    "snippet",
    [
        "import pytest, time\n@pytest.mark.serial\ndef test_x():\n"
        "    s = time.monotonic()\n    assert time.monotonic() - s < 0.5\n",
        "import pytest, time\npytestmark = pytest.mark.serial\ndef test_x():\n"
        "    s = time.monotonic()\n    assert time.monotonic() - s < 0.5\n",
        "import time\ndef test_x():\n    s = time.monotonic()\n"
        "    assert time.monotonic() - s < 5\n",
        "import time\ndef test_x():\n    s = time.monotonic()\n"
        "    elapsed = time.monotonic() - s\n    elapsed = 99\n    assert elapsed < 1\n",
    ],
)
def test_scanner_accepts_marked_or_generous_bounds(snippet: str) -> None:
    tight, _ = scan_module_source(snippet)
    assert tight == []


@pytest.mark.parametrize(
    "snippet",
    [
        "import signal, time\ndef test_x(p):\n    time.sleep(0.5)\n"
        "    p.send_signal(signal.SIGINT)\n",
        "import time\ndef test_x(p):\n    time.sleep(1)\n    assert p.wait(timeout=10) == 1\n",
        "import subprocess, time\ndef test_x():\n    time.sleep(1.5)\n"
        "    subprocess.run(['tmux', 'kill-server'])\n",
        "import time\ndef test_x(p):\n    time.sleep(0.5)\n    p.kill()\n",
    ],
)
def test_scanner_flags_unmarked_fixed_sleep_races(snippet: str) -> None:
    _, sleeps = scan_module_source(snippet)
    assert len(sleeps) == 1


def test_scanner_ignores_polling_loops_finally_cleanup_and_serial_sleeps() -> None:
    source = textwrap.dedent("""
        import pytest, time

        @pytest.mark.serial
        def test_marked(p):
            time.sleep(1.5)
            p.kill()

        def test_polling(p):
            for _ in range(10):
                time.sleep(0.1)
            p.kill()

        def test_finally_cleanup(p):
            try:
                time.sleep(0.5)
                assert p.returncode == 0
            finally:
                p.kill()
    """)
    _, sleeps = scan_module_source(source)
    assert sleeps == []
