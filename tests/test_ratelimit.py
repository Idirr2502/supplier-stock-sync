"""Sliding-window limiter, driven by a fake clock."""

from __future__ import annotations

import pytest

from stocksync.ratelimit import SlidingWindowLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def test_rejects_over_the_limit_and_recovers_after_the_window() -> None:
    clock = FakeClock()
    limiter = SlidingWindowLimiter(3, 60, clock=clock, sleep=clock.sleep)
    assert [limiter.try_acquire() for _ in range(4)] == [True, True, True, False]
    clock.now = 59.9
    assert not limiter.try_acquire()
    clock.now = 60.0
    assert limiter.try_acquire()


def test_window_slides_call_by_call() -> None:
    clock = FakeClock()
    limiter = SlidingWindowLimiter(2, 10, clock=clock, sleep=clock.sleep)
    limiter.try_acquire()
    clock.now = 5
    limiter.try_acquire()
    clock.now = 10
    assert limiter.try_acquire()
    assert not limiter.try_acquire()
    assert limiter.wait_time() == pytest.approx(5)


def test_acquire_waits_exactly_until_a_slot_frees() -> None:
    clock = FakeClock()
    limiter = SlidingWindowLimiter(100, 60, clock=clock, sleep=clock.sleep)
    for _ in range(100):
        assert limiter.acquire() == 0
    assert limiter.acquire() == pytest.approx(60)
    assert clock.slept == [pytest.approx(60)]


def test_invalid_configuration() -> None:
    with pytest.raises(ValueError):
        SlidingWindowLimiter(0)
