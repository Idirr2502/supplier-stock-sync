"""Sliding-window rate limiter shared by the BaseLinker client and the mock API."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable

BASELINKER_REQUESTS_PER_MINUTE = 100


class SlidingWindowLimiter:
    """At most `max_calls` in any window of `period` seconds."""

    def __init__(
        self,
        max_calls: int,
        period: float = 60.0,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if max_calls < 1 or period <= 0:
            raise ValueError("max_calls must be >= 1 and period > 0")
        self.max_calls = max_calls
        self.period = period
        self._clock = clock
        self._sleep = sleep
        self._calls: deque[float] = deque()
        self._lock = threading.Lock()

    def _forget_old(self, now: float) -> None:
        while self._calls and now - self._calls[0] >= self.period:
            self._calls.popleft()

    def wait_time(self) -> float:
        """Seconds until a call would be allowed (0 when one is allowed now)."""
        with self._lock:
            now = self._clock()
            self._forget_old(now)
            if len(self._calls) < self.max_calls:
                return 0.0
            return self.period - (now - self._calls[0])

    def try_acquire(self) -> bool:
        """Record a call if the window has room; never waits."""
        with self._lock:
            now = self._clock()
            self._forget_old(now)
            if len(self._calls) >= self.max_calls:
                return False
            self._calls.append(now)
            return True

    def acquire(self) -> float:
        """Wait until a call is allowed, record it, and return the seconds waited."""
        waited = 0.0
        while not self.try_acquire():
            delay = self.wait_time()
            self._sleep(delay)
            waited += delay
        return waited
