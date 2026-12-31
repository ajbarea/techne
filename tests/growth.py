"""Whether a call's cost grows linearly with its input, judged by timing it at two sizes.

research(2026-12): other programs only ever add time, so the least of several samples is the
one to compare (https://docs.python.org/3/library/timeit.html, the note at Timer.repeat).
"""

import time
from collections.abc import Callable

ROUNDS = 3
MORE_ROUNDS = 9


def cpu_per_call(run: Callable[[], object], span: float = 0.02) -> float:
    """The CPU seconds one call of RUN takes. CPU time, unlike wall time, does not count the
    moments another process holds the core. RUN is repeated until the process clock has moved
    SPAN seconds, as timeit's autorange does, because a runner's process clock can tick in
    milliseconds and read a fast call as 0.0 (techne#432)."""
    calls, start = 0, time.process_time()
    while True:
        run()
        calls += 1
        spent = time.process_time() - start
        if spent >= span or calls >= 1_000_000:
            return spent / calls


def stays_under(
    limit: float, large: Callable[[], float], small: Callable[[], float], trivial: float = 0.0
) -> bool:
    """Whether the seconds LARGE measures are under LIMIT times those SMALL measures, or under
    TRIVIAL seconds.

    The two take turns, so a slow moment reaches both, and the least of each counts. A ratio
    that is too high after ROUNDS turns gets up to MORE_ROUNDS in all (techne#749): a slow
    moment passes, while code that is slow stays over the limit however often it is timed. A
    pass needs all ROUNDS too, or one slow moment of SMALL would hide a slow LARGE."""
    least_large = least_small = float("inf")
    for turn in range(1, MORE_ROUNDS + 1):
        least_small = min(least_small, small())
        least_large = min(least_large, large())
        if turn >= ROUNDS and least_large < max(limit * least_small, trivial):
            return True
    return False


def grows_linearly(
    large: Callable[[], object], small: Callable[[], object], fast: float = 0.005
) -> bool:
    """Whether a call on four times the input (LARGE) costs under nine times one on the
    base input (SMALL): about four when linear, sixteen when quadratic, whatever the
    machine's speed. One call of LARGE under FAST seconds has no growth worth measuring;
    a single call cannot read faster than the work it did, so that skip never hides a
    slow pattern, and a noisy one only sends it to the measured comparison."""
    start = time.process_time()
    large()
    if time.process_time() - start < fast:
        return True
    return stays_under(9, lambda: cpu_per_call(large), lambda: cpu_per_call(small), fast)
