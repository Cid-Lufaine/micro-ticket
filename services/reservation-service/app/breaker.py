"""Circuit breaker reservation → payment (SAD 4.4). One per process, no shared state."""
import math
import time
from collections import deque
from collections.abc import Callable

from . import metrics

CLOSED, HALF_OPEN, OPEN = 0, 1, 2


class BreakerOpen(Exception):
    def __init__(self, retry_after: float):
        self.retry_after = max(1, math.ceil(retry_after))


class Permit:
    """An allowed call. It ends exactly once: success, failure or release."""

    def __init__(self, breaker: "Breaker", probe: bool):
        self._breaker, self.probe, self._done = breaker, probe, False

    def success(self) -> None:
        self._end(True)

    def failure(self) -> None:
        self._end(False)

    def release(self) -> None:
        """The call was never made: it says nothing about payment."""
        self._end(None)

    def _end(self, ok: bool | None) -> None:
        if not self._done:
            self._done = True
            self._breaker._record(self.probe, ok)


class Breaker:
    def __init__(self, failures: int = 5, window_sec: float = 10, open_sec: float = 30,
                 clock: Callable[[], float] = time.monotonic):
        self.limit, self.window, self.open_sec, self.clock = failures, window_sec, open_sec, clock
        self._failures: deque[float] = deque()
        self._until = 0.0
        self._probing = False
        self._set(CLOSED)

    def _set(self, state: int) -> None:
        self.state = state
        metrics.BREAKER_STATE.set(state)

    def acquire(self) -> Permit:
        if self.state == OPEN and self.clock() >= self._until:
            self._set(HALF_OPEN)
        if self.state == OPEN:
            raise BreakerOpen(self._until - self.clock())
        if self.state == HALF_OPEN:
            if self._probing:  # a single probe
                raise BreakerOpen(1)
            self._probing = True
            return Permit(self, True)
        return Permit(self, False)

    def _record(self, probe: bool, ok: bool | None) -> None:
        if probe:
            self._probing = False
            if ok is True:
                self._failures.clear()
                self._set(CLOSED)
            elif ok is False:
                self._open()
            return
        # With the breaker open or probing, only the probe decides.
        if ok is False and self.state == CLOSED:
            now = self.clock()
            self._failures.append(now)
            while self._failures[0] <= now - self.window:
                self._failures.popleft()
            if len(self._failures) >= self.limit:
                self._open()

    def _open(self) -> None:
        self._failures.clear()
        self._until = self.clock() + self.open_sec
        self._set(OPEN)
