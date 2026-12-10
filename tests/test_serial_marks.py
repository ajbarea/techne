"""Enforce `@pytest.mark.serial` on tight wall-clock bounds and fixed-sleep readiness races.

`make test-unit` runs the suite across pytest-xdist workers first (`-m "not serial"`), then runs
cases marked `serial` alone. A tight wall-clock limit, or a fixed sleep that waits for a process to
get ready before a signal, kill, keystroke or deadline, flakes under worker contention unless the
test is marked `serial` or waits for readiness instead (#542).
"""

from __future__ import annotations

import ast
import functools
import pathlib
import textwrap
from collections.abc import Sequence
from dataclasses import dataclass, field

import pytest

TESTS_DIR = pathlib.Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent

# #540 marked every bound of 2 s or less serial (0.5, 1, 2); unmarked bounds start at 5 s.
TIGHT_BOUND_SECONDS = 2.0

# Clock name -> seconds per unit.
CLOCKS = {
    "time": 1.0,
    "monotonic": 1.0,
    "perf_counter": 1.0,
    "time_ns": 1e-9,
    "monotonic_ns": 1e-9,
    "perf_counter_ns": 1e-9,
}
# Wrappers that keep an elapsed time an elapsed time.
ELAPSED_WRAPPERS = frozenset({"round", "abs", "float", "int"})
# Commands that kill a process or type into it.
RACE_CMDS = frozenset({"kill", "kill-server", "kill-session", "pkill", "killall", "send-keys"})
DEADLINE_CALL_ATTRS = frozenset(
    {"wait", "communicate", "run", "Popen", "call", "check_call", "check_output"}
)
# Methods whose timeout may come positionally: wait(timeout), communicate(input, timeout).
POSITIONAL_TIMEOUT_INDEX = {"wait": 0, "communicate": 1}


@dataclass(frozen=True)
class _Imports:
    time_modules: frozenset[str]
    clock_names: dict[str, float]
    sleep_names: frozenset[str]
    async_modules: frozenset[str]
    os_modules: frozenset[str]
    kill_names: frozenset[str]


@dataclass
class _Scope:
    """What a test body has bound so far: clock reads, elapsed times, deadlines, numbers."""

    constants: dict[str, float]
    clock_vars: dict[str, float] = field(default_factory=dict)
    diff_vars: dict[str, float] = field(default_factory=dict)
    deadline_vars: dict[str, float] = field(default_factory=dict)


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


def _numeric_value(expr: ast.expr | None, constants: dict[str, float]) -> float | None:
    if expr is None:
        return None
    if (
        isinstance(expr, ast.Constant)
        and isinstance(expr.value, (int, float))
        and not isinstance(expr.value, bool)
    ):
        return float(expr.value)
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, (ast.USub, ast.UAdd)):
        inner = _numeric_value(expr.operand, constants)
        if inner is None:
            return None
        return -inner if isinstance(expr.op, ast.USub) else inner
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
        left = _numeric_value(expr.left, constants)
        right = _numeric_value(expr.right, constants)
        if left is None or right is None:
            return None
        if isinstance(expr.op, ast.Add):
            return left + right
        if isinstance(expr.op, ast.Sub):
            return left - right
        if isinstance(expr.op, ast.Mult):
            return left * right
        return left / right if right else None
    if isinstance(expr, ast.Name):
        return constants.get(expr.id)
    return None


def _assigned_name(stmt: ast.stmt) -> tuple[list[str], ast.expr | None]:
    """Plain names an assignment binds, and the value it binds them to."""
    if isinstance(stmt, ast.Assign):
        return [t.id for t in stmt.targets if isinstance(t, ast.Name)], stmt.value
    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
        return [stmt.target.id], stmt.value
    return [], None


def _collect_imports(nodes: Sequence[ast.AST] | ast.AST) -> _Imports:
    seq = nodes if isinstance(nodes, Sequence) else list(ast.walk(nodes))
    time_mods, sleep_names, async_mods = set(), set(), set()
    os_mods, kill_names = set(), set()
    clock_names: dict[str, float] = {}
    for node in seq:
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name
                if alias.name == "time":
                    time_mods.add(bound)
                elif alias.name == "os":
                    os_mods.add(bound)
                elif alias.name in ("asyncio", "trio", "anyio"):
                    async_mods.add(bound)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                bound = alias.asname or alias.name
                if node.module == "time":
                    if alias.name in CLOCKS:
                        clock_names[bound] = CLOCKS[alias.name]
                    elif alias.name == "sleep":
                        sleep_names.add(bound)
                elif node.module in ("asyncio", "trio", "anyio") and alias.name == "sleep":
                    sleep_names.add(bound)
                elif node.module == "os" and alias.name in ("kill", "killpg"):
                    kill_names.add(bound)
    return _Imports(
        time_modules=frozenset(time_mods),
        clock_names=clock_names,
        sleep_names=frozenset(sleep_names),
        async_modules=frozenset(async_mods),
        os_modules=frozenset(os_mods),
        kill_names=frozenset(kill_names),
    )


def _merge_imports(a: _Imports, b: _Imports) -> _Imports:
    return _Imports(
        time_modules=a.time_modules | b.time_modules,
        clock_names={**a.clock_names, **b.clock_names},
        sleep_names=a.sleep_names | b.sleep_names,
        async_modules=a.async_modules | b.async_modules,
        os_modules=a.os_modules | b.os_modules,
        kill_names=a.kill_names | b.kill_names,
    )


def _clock_call_scale(node: ast.expr, imports: _Imports) -> float | None:
    """Seconds per unit when `node` calls a clock (`time.monotonic()`, `perf_counter_ns()`)."""
    if not isinstance(node, ast.Call):
        return None
    func = node.func
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        if func.value.id in imports.time_modules:
            return CLOCKS.get(func.attr)
        return None
    if isinstance(func, ast.Name):
        return imports.clock_names.get(func.id)
    return None


def _clock_scale(node: ast.expr, imports: _Imports, scope: _Scope) -> float | None:
    """A clock read: a clock call, or a name bound to one."""
    scale = _clock_call_scale(node, imports)
    if scale is None and isinstance(node, ast.Name):
        scale = scope.clock_vars.get(node.id)
    return scale


def _elapsed_scale(node: ast.expr, imports: _Imports, scope: _Scope) -> float | None:
    """Seconds per unit when `node` is an elapsed time: `<clock> - start`, a name bound to one,
    one wrapped in round/abs/float/int, or one scaled by a number (`* 1000`, `/ 1e9`)."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Sub):
        return _clock_scale(node.left, imports, scope)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mult, ast.Div)):
        pairs = [(node.left, node.right)]
        if isinstance(node.op, ast.Mult):
            pairs.append((node.right, node.left))
        for inner, factor_expr in pairs:
            scale = _elapsed_scale(inner, imports, scope)
            factor = _numeric_value(factor_expr, scope.constants)
            if scale is not None and factor:
                return scale / factor if isinstance(node.op, ast.Mult) else scale * factor
        return None
    if isinstance(node, ast.Name):
        return scope.diff_vars.get(node.id)
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in ELAPSED_WRAPPERS
        and node.args
    ):
        return _elapsed_scale(node.args[0], imports, scope)
    return None


def _deadline_seconds(node: ast.expr, imports: _Imports, scope: _Scope) -> float | None:
    """Seconds of headroom when `node` is `<clock> + N`, `N + <clock>`, or a name bound to one."""
    if isinstance(node, ast.Name):
        return scope.deadline_vars.get(node.id)
    if not (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add)):
        return None
    for clock, span in ((node.left, node.right), (node.right, node.left)):
        scale = _clock_scale(clock, imports, scope)
        if scale is not None:
            value = _numeric_value(span, scope.constants)
            return value * scale if value is not None else None
    return None


def _comparisons(test: ast.expr) -> list[tuple[ast.expr, ast.cmpop, ast.expr]]:
    """Every (left, op, right) pair, with `>`/`>=` flipped to `<`/`<=`."""
    pairs: list[tuple[ast.expr, ast.cmpop, ast.expr]] = []
    for node in ast.walk(test):
        if not isinstance(node, ast.Compare):
            continue
        for left, op, right in zip(
            [node.left, *node.comparators[:-1]], node.ops, node.comparators, strict=True
        ):
            if isinstance(op, (ast.Lt, ast.LtE)):
                pairs.append((left, op, right))
            elif isinstance(op, (ast.Gt, ast.GtE)):
                pairs.append((right, ast.Lt() if isinstance(op, ast.Gt) else ast.LtE(), left))
    return pairs


def _tight_bound_hit(assert_node: ast.Assert, imports: _Imports, scope: _Scope) -> float | None:
    for small, _, big in _comparisons(assert_node.test):
        scale = _elapsed_scale(small, imports, scope)
        if scale is not None:
            bound = _numeric_value(big, scope.constants)
            if bound is not None and bound * scale <= TIGHT_BOUND_SECONDS:
                return bound * scale
        if _clock_scale(small, imports, scope) is not None:
            bound = _deadline_seconds(big, imports, scope)
            if bound is not None and bound <= TIGHT_BOUND_SECONDS:
                return bound
    return None


def _fixed_sleep_seconds(node: ast.AST, imports: _Imports, scope: _Scope) -> float | None:
    if not isinstance(node, ast.Call):
        return None
    func = node.func
    is_sleep = (
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and func.value.id in (imports.time_modules | imports.async_modules)
        and func.attr == "sleep"
    ) or (isinstance(func, ast.Name) and func.id in imports.sleep_names)
    if not is_sleep or not node.args:
        return None
    seconds = _numeric_value(node.args[0], scope.constants)
    return seconds if seconds is not None and seconds > 0 else None


def _is_popen(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    return name in ("Popen", "create_subprocess_exec", "create_subprocess_shell")


def _race_followup_reason(node: ast.AST, imports: _Imports, scope: _Scope) -> str | None:
    """Why `node`, run after a fixed sleep, assumes the sleep was long enough."""
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Attribute):
            if isinstance(func.value, ast.Name) and func.value.id in imports.os_modules:
                return f"os.{func.attr}" if func.attr in ("kill", "killpg") else None
            if func.attr in ("kill", "send_signal", "terminate"):
                return func.attr
            if func.attr in DEADLINE_CALL_ATTRS:
                if any(kw.arg == "timeout" for kw in node.keywords):
                    return f"{func.attr}(timeout=...)"
                index = POSITIONAL_TIMEOUT_INDEX.get(func.attr)
                if index is not None and len(node.args) > index:
                    return f"{func.attr}(<timeout>)"
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Constant) and sub.value in RACE_CMDS:
                        return f"cmd:{sub.value}"
        elif isinstance(func, ast.Name) and func.id in imports.kill_names:
            return func.id
    elif isinstance(node, ast.Assert):
        for small, _, _big in _comparisons(node.test):
            # An upper bound on elapsed time, or a clock read checked against a deadline.
            if (
                _elapsed_scale(small, imports, scope) is not None
                or _clock_scale(small, imports, scope) is not None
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


def _update_scope(stmt: ast.stmt, imports: _Imports, scope: _Scope) -> None:
    names, value = _assigned_name(stmt)
    if value is None:
        return
    number = _numeric_value(value, scope.constants)
    clock = _clock_call_scale(value, imports)
    elapsed = _elapsed_scale(value, imports, scope)
    deadline = _deadline_seconds(value, imports, scope)
    for name in names:
        for table, entry in (
            (scope.constants, number),
            (scope.clock_vars, clock),
            (scope.diff_vars, elapsed),
            (scope.deadline_vars, deadline),
        ):
            if entry is None:
                table.pop(name, None)
            else:
                table[name] = entry


def _class_is_serial(cls: ast.ClassDef) -> bool:
    return any(_is_serial_expr(d) for d in cls.decorator_list) or _pytestmark_has_serial(cls.body)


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
            found.extend(
                _iter_unmarked_tests(stmt.body, inherited_serial or _class_is_serial(stmt))
            )
    return found


def _scan_function(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    mod_imports: _Imports,
    constants: dict[str, float],
) -> tuple[list[tuple[int, float]], list[tuple[int, str]]]:
    imports = _merge_imports(mod_imports, _collect_imports(fn))
    scope = _Scope(constants=dict(constants))
    tight_hits: list[tuple[int, float]] = []
    sleep_hits: list[tuple[int, str]] = []
    first_sleep_pos: tuple[int, int] | None = None
    popen_pending = False  # a process started since the last fixed sleep or polling loop

    def walk(stmts: list[ast.stmt], *, in_loop: bool, in_finally: bool) -> None:
        nonlocal first_sleep_pos, popen_pending
        for stmt in stmts:
            if isinstance(stmt, ast.Assert):
                bound = _tight_bound_hit(stmt, imports, scope)
                if bound is not None:
                    tight_hits.append((stmt.lineno, bound))
            for root in _stmt_header_exprs(stmt):
                for node in ast.walk(root):
                    if in_finally:
                        continue
                    pos = (getattr(node, "lineno", 0), getattr(node, "col_offset", 0))
                    popen_pending = popen_pending or _is_popen(node)
                    if _fixed_sleep_seconds(node, imports, scope) is not None:
                        if in_loop:
                            popen_pending = False  # a polling loop is a readiness wait
                            continue
                        if popen_pending:
                            # A fixed sleep after starting a process waits for it to be ready.
                            sleep_hits.append((pos[0], "after Popen (a startup wait)"))
                            popen_pending = False
                        if first_sleep_pos is None:
                            first_sleep_pos = pos
                            continue
                    if first_sleep_pos is not None and pos > first_sleep_pos:
                        reason = _race_followup_reason(node, imports, scope)
                        if reason is not None:
                            sleep_hits.append(
                                (getattr(node, "lineno", stmt.lineno), f"before {reason}")
                            )
            _update_scope(stmt, imports, scope)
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
                # Teardown in `finally:` (e.g. `proc.kill()`) is not a follow-up to a sleep.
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
    """Return (tight_bound_hits, sleep_race_hits) for unmarked tests in `source`."""
    tree = ast.parse(source, filename=filename)
    if _pytestmark_has_serial(tree.body):
        return [], []
    constants: dict[str, float] = {}
    for stmt in tree.body:
        names, value = _assigned_name(stmt)
        number = _numeric_value(value, constants)
        for name in names:
            if number is not None:
                constants[name] = number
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


@functools.cache
def _scan_suite() -> tuple[list[str], list[str]]:
    tight_violations: list[str] = []
    sleep_violations: list[str] = []
    for path in _test_files():
        rel = path.relative_to(ROOT).as_posix()
        tight, sleeps = scan_module_source(path.read_text(encoding="utf-8"), filename=rel)
        tight_violations += [
            f"{rel}:{line} {name}: bound of {bound:g}s (<= {TIGHT_BOUND_SECONDS:g}s)"
            " lacks @pytest.mark.serial"
            for name, line, bound in tight
        ]
        sleep_violations += [
            f"{rel}:{line} {name}: fixed sleep {reason}; wait for readiness instead,"
            " or mark @pytest.mark.serial"
            for name, line, reason in sleeps
        ]
    return tight_violations, sleep_violations


def test_tight_wall_clock_bounds_carry_serial_mark() -> None:
    violations, _ = _scan_suite()
    assert not violations, "\n".join(violations)


def test_fixed_sleep_before_signal_kill_or_deadline_carries_serial_mark() -> None:
    _, violations = _scan_suite()
    assert not violations, "\n".join(violations)


def _test_body(body: str) -> str:
    return "import time\ndef test_x():\n" + textwrap.indent(textwrap.dedent(body), "    ")


@pytest.mark.parametrize(
    "snippet",
    [
        _test_body("s = time.monotonic()\nassert time.monotonic() - s < 1.5\n"),
        _test_body("s = time.time()\nassert time.time() - s <= 2.0\n"),
        "from time import perf_counter\ndef test_x():\n    s = perf_counter()\n"
        "    assert perf_counter() - s < 0.5\n",
        _test_body("s = time.monotonic()\nelapsed = time.monotonic() - s\nassert elapsed < 1\n"),
        _test_body("s = time.monotonic()\nassert True and 2.0 > time.monotonic() - s\n"),
        "import time\nBUDGET = 1.0\ndef test_x():\n    s = time.monotonic()\n"
        "    assert time.monotonic() - s < BUDGET\n",
        # Review of #565: forms the first scanner missed.
        _test_body("a = time.monotonic()\nb = time.monotonic()\nassert b - a < 1\n"),
        _test_body("a = time.monotonic()\ne = round(time.monotonic() - a, 2)\nassert e < 1\n"),
        _test_body("a = time.monotonic_ns()\nassert time.monotonic_ns() - a < 2_000_000_000\n"),
        _test_body("a = time.monotonic()\nassert time.monotonic() - a < 2 * 0.5\n"),
        _test_body("budget = 1.0\na = time.monotonic()\nassert time.monotonic() - a < budget\n"),
        "import time\nB: float = 1.0\ndef test_x():\n    a = time.monotonic()\n"
        "    assert time.monotonic() - a < B\n",
        _test_body("deadline = time.monotonic() + 1\nassert time.monotonic() < deadline\n"),
        _test_body("deadline = 2 + time.monotonic()\nassert deadline >= time.monotonic()\n"),
        _test_body("a = time.monotonic()\nms = (time.monotonic() - a) * 1000\nassert ms < 500\n"),
        _test_body("a = time.monotonic_ns()\nassert (time.monotonic_ns() - a) / 1e9 < 1\n"),
        _test_body(
            "for _ in range(2):\n    a = time.monotonic()\n    assert time.monotonic() - a < 1\n"
        ),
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
        "import pytest, time\npytestmark = [pytest.mark.slow, pytest.mark.serial]\ndef test_x():\n"
        "    s = time.monotonic()\n    assert time.monotonic() - s < 0.5\n",
        "import pytest, time\nclass TestA:\n    pytestmark = pytest.mark.serial\n"
        "    def test_x(self):\n        s = time.monotonic()\n"
        "        assert time.monotonic() - s < 0.5\n",
        _test_body("s = time.monotonic()\nassert time.monotonic() - s < 5\n"),
        _test_body(
            "s = time.monotonic()\nelapsed = time.monotonic() - s\nelapsed = 99\n"
            "assert elapsed < 1\n"
        ),
        _test_body("deadline = time.monotonic() + 30\nassert time.monotonic() < deadline\n"),
        _test_body("a = time.monotonic()\nb = 7\nassert b - a < 1\n"),
        _test_body("a = time.monotonic()\nassert (time.monotonic() - a) * 1000 < 5000\n"),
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
        "import os, time\ndef test_x(pid):\n    time.sleep(0.5)\n    os.kill(pid, 15)\n",
        # Review of #565: forms the first scanner missed.
        "import time\ndef test_x(p):\n    time.sleep(0.5)\n    p.wait(5)\n",
        "import time\ndef test_x(p):\n    time.sleep(0.5)\n    p.communicate(None, 5)\n",
        "import subprocess, time\ndef test_x():\n    time.sleep(0.5)\n"
        "    subprocess.run(['tmux', 'send-keys', '-t', 'x', 'C-c'])\n",
        "import asyncio\nasync def test_x(p):\n    await asyncio.sleep(0.5)\n    p.kill()\n",
        # test_stale_restart's never_escalates race: the follow-up hides in a helper.
        "import subprocess, time\ndef test_x(env):\n"
        "    child = subprocess.Popen(['bash', '-c', 'trap \"\" TERM; sleep 60'])\n"
        "    try:\n        time.sleep(0.3)\n        run_handoff(env)\n"
        "    finally:\n        child.kill()\n",
        # Verify pass of #565: a Popen after an earlier, unrelated sleep.
        "import subprocess, time\ndef test_x(env):\n    time.sleep(0.01)\n"
        "    p = subprocess.Popen(['bash'])\n    time.sleep(0.3)\n    run_handoff(env)\n",
    ],
)
def test_scanner_flags_unmarked_fixed_sleep_races(snippet: str) -> None:
    _, sleeps = scan_module_source(snippet)
    assert len(sleeps) == 1, sleeps


def test_scanner_ignores_polling_loops_finally_cleanup_and_serial_sleeps() -> None:
    source = textwrap.dedent("""
        import pytest, subprocess, time

        @pytest.mark.serial
        def test_marked(p):
            time.sleep(1.5)
            p.kill()

        def test_polling(p):
            for _ in range(10):
                time.sleep(0.1)
            p.kill()

        def test_polling_after_popen():
            p = subprocess.Popen(["sleep", "9"])
            while p.poll() is None:
                time.sleep(0.1)

        def test_finally_cleanup(p):
            try:
                time.sleep(0.5)
                assert p.returncode == 0
            finally:
                p.kill()
    """)
    _, sleeps = scan_module_source(source)
    assert sleeps == []
