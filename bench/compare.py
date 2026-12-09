"""Compare a bench/run.py summary with a baseline and fail when a hook got slower.

Usage: uv run python bench/compare.py BASELINE NEW [--threshold X] [--wall-threshold X]

Each case is judged by its ratio to the python3 floor, so a slower or faster machine moves both
sides alike. When both summaries carry retired-instruction counts (two runs on one machine that
counts them), a case fails when its instruction ratio grew past THRESHOLD; wall time is shown but
does not fail, since it jitters more between interleaved local runs than the gate's limit. A hook
that now waits (a sleep, a lock, the network) retires no more instructions; the per-PR latency
budgets and the weekly CI run, which counts no instructions and so gates on wall time, catch it.
When either summary lacks the counts, a case fails when its wall-clock ratio grew past
WALL_THRESHOLD. Both summaries must come from the same python3 minor version: a faster-starting
python3 has a lower floor, so its ratios run higher. Exit 0 when no case regressed, 1 when one did
or the new summary lacks a baseline case, 2 when the two cannot be compared.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys

# Measured spreads behind both thresholds are in bench/README.md.
THRESHOLD = 1.05
WALL_THRESHOLD = 1.15


def minor(version: str) -> str:
    return ".".join(version.split(".")[:2])


def counted(summary_case: dict) -> bool:
    """Whether a case carries a usable retired-instruction ratio (a null or 0 is none)."""
    value = summary_case.get("instructions_ratio")
    return isinstance(value, int | float) and not isinstance(value, bool) and value > 0


def judge(
    base: dict,
    row: dict,
    threshold: float,
    wall_threshold: float,
) -> list[tuple[str, float, bool]]:
    """Per metric checked: its name, the growth of its ratio, and whether that is past its limit.
    Instructions decide when both sides counted them, with wall time shown beside them;
    otherwise wall time decides."""
    wall_growth = row["ratio"] / base["ratio"]
    if counted(base) and counted(row):
        instr_growth = row["instructions_ratio"] / base["instructions_ratio"]
        return [
            ("wall", wall_growth, False),
            ("instructions", instr_growth, instr_growth > threshold),
        ]
    return [("wall", wall_growth, wall_growth > wall_threshold)]


def annotation(message: str) -> str:
    """A GitHub Actions `::error` line for MESSAGE, escaped as workflow commands require."""
    data = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return f"::error title=Bench regression::{data}"


def compare(
    baseline: dict,
    new: dict,
    threshold: float = THRESHOLD,
    wall_threshold: float = WALL_THRESHOLD,
    annotate: bool = False,
) -> tuple[int, list[str]]:
    """The exit code and the report lines for NEW against BASELINE; with ANNOTATE, also a
    GitHub Actions `::error` line naming each case that failed, so the run's summary says it."""
    if minor(baseline["python"]) != minor(new["python"]):
        why = (
            f"cannot compare: the baseline ran on python3 {baseline['python']} and this run on "
            f"{new['python']}; record a baseline on {minor(new['python'])}"
        )
        return 2, [why, *([annotation(why)] if annotate else [])]
    lines = []
    if baseline.get("label") != new.get("label"):
        lines.append(
            f"note: baseline from {baseline.get('label')}, this run from {new.get('label')}"
        )
    if new.get("cpu") not in str(baseline.get("cpu")).split("; "):
        lines.append(
            f"note: baseline on {baseline.get('cpu')}, this run on {new.get('cpu')}; ratios to "
            "the floor move less than times, but not by nothing"
        )
    lines.append(f"{'case':30} {'baseline':>9} {'now':>7}  change")
    code = 0
    errors = []
    for case_id, base in baseline["cases"].items():
        row = new["cases"].get(case_id)
        if row is None:
            lines.append(f"{case_id:30} {base['ratio']:8.2f}x {'-':>7} not measured")
            errors.append(f"{case_id} was not measured")
            code = 1
            continue
        checked = judge(base, row, threshold, wall_threshold)
        change = ", ".join(
            f"{growth - 1:+.1%} {metric}{' SLOWER' if past else ''}"
            for metric, growth, past in checked
        )
        lines.append(f"{case_id:30} {base['ratio']:8.2f}x {row['ratio']:6.2f}x  {change}")
        code = code or int(any(past for _, _, past in checked))
        errors += [
            f"{case_id} grew {growth - 1:+.1%} {metric}, past the "
            f"{threshold if metric == 'instructions' else wall_threshold:g}x limit"
            for metric, growth, past in checked
            if past
        ]
    for case_id in sorted(new["cases"].keys() - baseline["cases"].keys()):
        lines.append(f"{case_id:30} {'-':>9} {new['cases'][case_id]['ratio']:6.2f}x no baseline")
    if annotate:
        lines += [annotation(e) for e in errors]
    if code:
        lines.append(
            "FAIL: a case was not measured, or grew past its limit (instructions "
            f"{threshold:g}x when both summaries count them, else wall {wall_threshold:g}x)"
        )
    return code, lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("baseline", type=pathlib.Path)
    ap.add_argument("new", type=pathlib.Path)
    ap.add_argument("--threshold", type=float, default=THRESHOLD)
    ap.add_argument("--wall-threshold", type=float, default=WALL_THRESHOLD)
    args = ap.parse_args(argv)
    if not all(x >= 1 for x in (args.threshold, args.wall_threshold)):  # NaN too
        ap.error("a threshold is a growth factor, 1 or more")
    code, lines = compare(
        json.loads(args.baseline.read_text()),
        json.loads(args.new.read_text()),
        args.threshold,
        args.wall_threshold,
        annotate=os.environ.get("GITHUB_ACTIONS") == "true",
    )
    # The runner reads workflow commands from stdout; a failure to compare goes to stderr.
    notes = [line for line in lines if line.startswith("::")]
    rest = [line for line in lines if not line.startswith("::")]
    print("\n".join(rest), file=sys.stderr if code == 2 else sys.stdout)
    if notes:
        print("\n".join(notes))
    return code


if __name__ == "__main__":
    sys.exit(main())
