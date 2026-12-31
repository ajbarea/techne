"""The timing helper of the linear-time tests: a slow moment passes, slow code does not."""

import itertools
import re
import time

import growth
import pytest


class Clock:
    """A process clock that ticks every TICK seconds, like a runner's (techne#432). Each call of
    a fake workload advances the true CPU time by its cost, times FACTOR while that is between
    START and UNTIL: a slow moment of the runner, which reaches whatever runs in it."""

    def __init__(
        self, start: float = 0.0, until: float = 0.0, factor: float = 1.0, tick: float = 0.004
    ):
        self.true, self.tick = 0.0, tick
        self.start, self.until, self.factor = start, until, factor

    def __call__(self) -> float:
        return self.true // self.tick * self.tick

    def work(self, cost: float):
        def run():
            slow = self.start <= self.true < self.until
            self.true += cost * (self.factor if slow else 1)

        return run


COSTS = [
    (0.002, 0.008, True),  # under one tick at the base size: must not read as 0.0
    (0.0015, 0.024, False),  # quadratic
    (0.0005, 0.002, True),  # fast at the large size
    (0.002, 0.012, True),  # six times: linear with noise
    (0.002, 0.026, False),  # thirteen times
    (0.0001, 0.0016, True),  # quadratic, and too cheap to matter
]


@pytest.mark.parametrize(("small", "large", "linear"), COSTS)
@pytest.mark.parametrize("tick", [0.004, 0.015625])
def test_linearity_reads_a_coarse_clock_right(monkeypatch, small, large, linear, tick):
    clock = Clock(tick=tick)
    monkeypatch.setattr(time, "process_time", clock)
    assert growth.grows_linearly(clock.work(large), clock.work(small)) is linear


def test_a_clock_as_coarse_as_windows_hides_no_quadratic_cost(monkeypatch):
    # From one millisecond on the base input, so that a large call lasts longer than a tick.
    for tenths in range(10, 100):
        clock = Clock(tick=0.015625)
        monkeypatch.setattr(time, "process_time", clock)
        cost = tenths / 10_000
        assert not growth.grows_linearly(clock.work(16 * cost), clock.work(cost)), cost
        assert growth.grows_linearly(clock.work(4 * cost), clock.work(cost)), cost


@pytest.mark.parametrize(
    ("lasts", "small", "large", "linear"),
    [
        (lasts, *cost)
        for lasts in [0.01, 0.05, 0.15, 0.3, 1.0, 3.0]
        for cost in COSTS
        # Slower throughout, so cheap a call is not too cheap to matter any more.
        if not (cost[1] < 0.002 and lasts > 0.15)
    ],
)
def test_one_slow_moment_changes_no_verdict(monkeypatch, small, large, linear, lasts):
    # The runner is five times slower for a while, from each moment of the first turns on.
    for ms in range(0, 400, 5):
        clock = Clock(ms / 1000, ms / 1000 + lasts, 5)
        monkeypatch.setattr(time, "process_time", clock)
        assert growth.grows_linearly(clock.work(large), clock.work(small)) is linear, ms


def samples(cost: float, slow: set[int]):
    """A measurement that always costs COST, ten times as much on the turns in SLOW."""
    turns = itertools.count()
    return lambda: cost * (10 if next(turns) in slow else 1)


@pytest.mark.parametrize("disturbed", range(growth.ROUNDS + 1))
def test_one_disturbed_measurement_changes_no_verdict(disturbed):
    slow = {disturbed}
    assert growth.stays_under(9, samples(4, slow), samples(1, set()))
    assert growth.stays_under(9, samples(4, set()), samples(1, slow))
    assert not growth.stays_under(9, samples(16, slow), samples(1, set()))
    assert not growth.stays_under(9, samples(16, set()), samples(1, slow))


def test_slow_first_turns_are_outvoted_and_most_turns_are_not():
    assert growth.stays_under(9, samples(4, {0, 1, 2, 3}), samples(1, set()))
    assert not growth.stays_under(9, samples(4, {0, 1, 2, 3, 4}), samples(1, set()))


@pytest.mark.parametrize("slow", [{0, 1}, {0, 1, 3, 4}, {0, 2, 4, 6, 8}, {1, 3, 5, 7, 9}])
def test_slow_small_samples_do_not_hide_quadratic_work(slow):
    # Both around one large sample or two of the first four, then one beside each.
    assert not growth.stays_under(9, samples(16, set()), samples(1, slow))


def test_the_real_clock_tells_a_quadratic_pattern_from_linear_work():
    # `a*b` with no b in the text is tried from every position, to the end each time.
    def at(n: int):
        return lambda: re.sub("a*b", "", "a" * n)

    assert not growth.grows_linearly(at(8000), at(2000))
    assert growth.grows_linearly(lambda: sum(range(2_000_000)), lambda: sum(range(500_000)))
