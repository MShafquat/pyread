"""A cancellable reading timer that can be used by terminal or other clients."""

from collections.abc import Callable
from threading import Event, Timer


class ReadingTimer:
    """Signal once after a duration in seconds; cancel when reading ends."""

    def __init__(self, seconds: float, on_expire: Callable[[], None] | None = None):
        if seconds <= 0:
            raise ValueError("Timer duration must be positive")
        self.expired = Event()
        self._on_expire = on_expire
        self._timer = Timer(seconds, self._expire)
        self._timer.daemon = True

    def _expire(self) -> None:
        self.expired.set()
        if self._on_expire:
            self._on_expire()

    def start(self) -> None:
        self._timer.start()

    def cancel(self) -> None:
        self._timer.cancel()
