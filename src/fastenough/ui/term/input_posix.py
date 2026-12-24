"""Terminal input on POSIX: reads on the event loop, decoded into events.

The terminal must be in raw mode (``output.PosixMode``). The descriptor is
read once each time it is readable, which never blocks there, so its file
status flags, which a shell shares, are left alone. Resizes arrive as
``SIGWINCH``; see ``output.Screen.attach``.
"""

from __future__ import annotations

import os
import select
import time
from collections.abc import Callable

from ..loop import EventLoop, Timer
from .input import Decoder, Event

__all__ = ["PosixInput"]


class PosixInput:
    """Call ``on_event`` for each event read from ``fd``.

    ``on_eof`` is called once if the terminal goes away. ``decoder`` may be
    one that already holds part of a sequence, from capability detection.
    """

    def __init__(
        self,
        fd: int,
        loop: EventLoop,
        on_event: Callable[[Event], object],
        *,
        decoder: Decoder | None = None,
        on_eof: Callable[[], object] | None = None,
    ) -> None:
        self.fd = fd
        self.loop = loop
        self.on_event = on_event
        self.on_eof = on_eof
        self.decoder = Decoder() if decoder is None else decoder
        self._timer: Timer | None = None
        self._active = False
        self._polled_data = 0.0

    def poll(self) -> list[Event]:
        """What has been typed, for code that runs long without the loop.

        The events are returned, not delivered to ``on_event``.
        """
        if not self._active:
            return []
        if not select.select([self.fd], [], [], 0)[0]:
            # A lone Escape: nothing came after it for long enough.
            timeout = self.decoder.timeout
            if timeout is None or time.monotonic() - self._polled_data < timeout:
                return []
            self._disarm()
            return self.decoder.flush()
        try:
            data = os.read(self.fd, 4096)
        except OSError:
            return []
        self._polled_data = time.monotonic()
        self._disarm()
        events = self.decoder.feed(data)
        self._arm()
        return events

    def start(self) -> None:
        self._active = True
        self.loop.add_reader(self.fd, self._read)
        self._arm()

    def stop(self) -> None:
        if not self._active:
            return
        self._active = False
        self.loop.remove_reader(self.fd)
        self._disarm()

    def _read(self) -> None:
        try:
            data = os.read(self.fd, 4096)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            data = b""
        if not data:
            self.stop()
            if self.on_eof is not None:
                self.on_eof()
            return
        self._disarm()
        events = self.decoder.feed(data)
        # Armed first, so that a handler that raises does not lose the timeout.
        self._arm()
        self._deliver(events)

    def _flush(self) -> None:
        self._timer = None
        self._deliver(self.decoder.flush())

    def _deliver(self, events: list[Event]) -> None:
        for i, event in enumerate(events):
            if not self._active:
                return
            try:
                self.on_event(event)
            except Exception:
                # The loop logs it; the events behind it still arrive.
                rest = events[i + 1 :]
                if rest:
                    self.loop.call_soon(self._deliver, rest)
                raise

    def _arm(self) -> None:
        timeout = self.decoder.timeout
        if timeout is not None:
            self._timer = self.loop.call_later(timeout, self._flush)

    def _disarm(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
