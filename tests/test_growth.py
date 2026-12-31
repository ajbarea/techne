"""The timing helper of the linear-time tests: a slow moment passes, slow code does not."""

import re
import time

import growth
import pytest


class Clock:
    """A process clock that ticks every 4 ms, like a runner's (techne#432). Each call of a fake
    workload advances the true CPU time by its cost, times FACTOR while the clock reads between
    FROM and UNTIL: a slow moment of the runner, which reaches whatever runs in it."""

    def __init__(self, start: float = 0.0, until: float = 0.0, factor: float = 1.0):
        self.true = 0.0
        self.start, self.until, self.factor = start, until, factor

    def __call__(self) -> float:
        return self.true // 0.004 * 0.004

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
def test_linearity_reads_a_coarse_clock_right(monkeypatch, small, large, linear):
    clock = Clock()
    monkeypatch.setattr(time, "process_time", clock)
    assert growth.grows_linearly(clock.work(large), clock.work(small)) is linear


@pytest.mark.parametrize(("small", "large", "linear"), COSTS)
@pytest.mark.parametrize("lasts", [0.01, 0.05, 0.15])
def test_one_slow_moment_changes_no_verdict(monkeypatch, small, large, linear, lasts):
    # The runner is five times slower for a while, at every moment the measurement can meet.
    for ms in range(0, 400, 5):
        clock = Clock(ms / 1000, ms / 1000 + lasts, 5)
        monkeypatch.setattr(time, "process_time", clock)
        assert growth.grows_linearly(clock.work(large), clock.work(small)) is linear, ms


@pytest.mark.parametrize("disturbed", range(growth.ROUNDS))
def test_one_disturbed_measurement_changes_no_verdict(disturbed):
    def measured(cost: float, spoilt: bool):
        turns = iter(range(growth.MORE_ROUNDS))
        return lambda: cost * (10 if next(turns) == disturbed and spoilt else 1)

    assert growth.stays_under(9, measured(4, True), measured(1, False))
    assert not growth.stays_under(9, measured(16, False), measured(1, True))


def test_a_ratio_too_high_at_first_is_measured_again():
    # Every one of the first turns is slow for the large input alone.
    turns = iter([12] * growth.ROUNDS + [4])
    assert growth.stays_under(9, lambda: next(turns), lambda: 1)


def test_the_real_clock_tells_a_quadratic_pattern_from_linear_work():
    # `a*b` with no b in the text is tried from every position, to the end each time.
    def at(n: int):
        return lambda: re.sub("a*b", "", "a" * n)

    assert not growth.grows_linearly(at(8000), at(2000))
    assert growth.grows_linearly(lambda: sum(range(2_000_000)), lambda: sum(range(500_000)))
