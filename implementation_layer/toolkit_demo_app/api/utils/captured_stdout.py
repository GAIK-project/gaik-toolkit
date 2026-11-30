"""What this thread prints, as text.

``redirect_stdout`` on its own replaces ``sys.stdout`` for the whole process: while one
request captures a printed schema, what other requests' threads print lands in the same
buffer.
"""

from __future__ import annotations

import io
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stdout

# One capture at a time: overlapping redirects would restore each other's stream.
_lock = threading.Lock()


class _ThreadBuffer(io.StringIO):
    """Keeps what its own thread writes; the rest goes to the stream it stands in for."""

    def __init__(self, other) -> None:
        super().__init__()
        self._owner = threading.get_ident()
        self._other = other

    def write(self, text: str) -> int:
        if threading.get_ident() != self._owner:
            return self._other.write(text)
        return super().write(text)


@contextmanager
def captured_stdout() -> Iterator[io.StringIO]:
    """Capture this thread's prints. The block must not await or wait for another capture."""
    with _lock:
        buffer = _ThreadBuffer(sys.stdout)
        with redirect_stdout(buffer):
            yield buffer
