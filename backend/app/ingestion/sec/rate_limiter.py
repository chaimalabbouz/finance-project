import time
from collections.abc import Callable
from threading import Lock


class RateLimiter:
    def __init__(
        self,
        requests_per_second: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not 0 < requests_per_second <= 10:
            raise ValueError(
                "SEC request rate must be between 0 and 10."
            )

        self._interval = 1.0 / requests_per_second
        self._next_request = 0.0
        self._clock = clock
        self._sleep = sleep
        self._lock = Lock()

    def acquire(self) -> None:
        with self._lock:
            delay = self._next_request - self._clock()

            if delay > 0:
                self._sleep(delay)

            self._next_request = (
                self._clock() + self._interval
            )