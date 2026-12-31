"""Whether a call's cost grows linearly with its input, judged by timing it at two sizes.

research(2026-12): other programs only ever add time, so the lesser of two samples is the truer
one (https://docs.python.org/3/library/timeit.html, the note at Timer.repeat).
"""

import time
from collections.abc import Callable

ROUNDS = 3
MORE_ROUNDS = 9


def cpu_per_call(run: Callable[[], object], span: float = 0.05) -> float:
    """The CPU seconds one call of RUN takes. CPU time, unlike wall time, does not count the
    moments another process holds the core. RUN is repeated until the process clock has moved
    SPAN seconds, as timeit's autorange does, because a runner's process clock can tick in
    milliseconds (about 16 on Windows) and read a fast call as 0.0 (techne#432)."""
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

    The two take turns, and each large sample is compared with the lesser of the small ones just
    before and after it. A slow moment that covers a whole turn slows both sides, so it can spoil
    only the turns it begins or ends in (techne#749). Most turns decide: ROUNDS of them, and up
    to MORE_ROUNDS while most are over the limit. Noise in half the turns still misleads it."""
    under, before = 0, small()
    for turn in range(1, MORE_ROUNDS + 1):
        big, after = large(), small()
        under += big < max(limit * min(before, after), trivial)
        before = after
        if turn >= ROUNDS and under > turn / 2:
            return True
    return False


def grows_linearly(
    large: Callable[[], object], small: Callable[[], object], fast: float = 0.005
) -> bool:
    """Whether a call on four times the input (LARGE) costs under nine times one on the
    base input (SMALL): about four when linear, sixteen when quadratic, whatever the
    machine's speed. One call of LARGE under FAST seconds has no growth worth measuring;
    a single call reads at most one clock tick less than the work it did, so that skip
    hides nothing slower than FAST and a tick (about 16 ms on Windows), and a noisy one only sends
    it to the measured comparison."""
    start = time.process_time()
    large()
    if time.process_time() - start < fast:
        return True
    return stays_under(9, lambda: cpu_per_call(large), lambda: cpu_per_call(small), fast)
