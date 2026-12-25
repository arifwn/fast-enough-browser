"""The clipboard: the selection of ``wl_data_device``, as text.

Copying offers a ``wl_data_source`` and writes the text to each reader's pipe.
Pasting asks the current ``wl_data_offer`` to write into a pipe and reads it.
Every transfer is non-blocking on the :class:`~fastenough.ui.loop.EventLoop`,
so this window may read its own selection, and each has a size cap, a timeout
and closes its descriptor on every path.

Drag and drop offers are only destroyed. The primary selection (middle click)
is another protocol and is not here.
"""

from __future__ import annotations

import codecs
import contextlib
import os
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..loop import EventLoop, Timer
    from ._display import Display

__all__ = ["MAX_CLIPBOARD", "Clipboard"]

# Bytes of UTF-8 given or taken; more is cut.
MAX_CLIPBOARD = 1024 * 1024
_SEND_TIMEOUT = 5.0
_RECEIVE_TIMEOUT = 2.0
# Transfers under way at once, each way: more are refused.
_MAX_TRANSFERS = 16
# Sources kept while the compositor has not cancelled them.
_MAX_SOURCES = 4
_CHUNK = 65536

# Offered when copying, and looked for in this order when pasting.
_TEXT_TYPES = (
    "text/plain;charset=utf-8",
    "UTF8_STRING",
    "text/plain",
    "TEXT",
    "STRING",
)

# What the loop, a closed loop or a descriptor can raise while cleaning up.
_GONE = (OSError, ValueError, KeyError, RuntimeError)


class _Transfer:
    """One pipe being written or read, closed exactly once."""

    def __init__(self, owner: Clipboard, fd: int, *, writing: bool) -> None:
        self.owner = owner
        self.fd = fd
        self.writing = writing
        self.watched = False
        self.timer: Timer | None = None
        self.data = bytearray()
        self.sent = 0
        self.callback: Callable[[str | None, bool], object] | None = None

    def start(self, timeout: float, step: Callable[[_Transfer], None]) -> None:
        """Run ``step`` when the pipe is ready, until :meth:`end`."""
        loop = self.owner._loop
        assert loop is not None
        add = loop.add_writer if self.writing else loop.add_reader
        add(self.fd, step, self)
        self.watched = True
        self.timer = loop.call_later(timeout, self.expire)

    def expire(self) -> None:
        self.end()
        if self.callback is not None:
            self.callback(None, False)

    def end(self) -> None:
        if self.fd < 0:
            return
        loop = self.owner._loop
        if self.watched and loop is not None:
            # Before the descriptor number can be used again.
            with contextlib.suppress(*_GONE):
                if self.writing:
                    loop.remove_writer(self.fd)
                else:
                    loop.remove_reader(self.fd)
        if self.timer is not None:
            self.timer.cancel()
        with contextlib.suppress(OSError):
            os.close(self.fd)
        self.fd = -1
        self.owner._transfers.discard(self)


class Clipboard:
    """The selection as text, for ``display``'s seat.

    ``manager`` is the bound ``wl_data_device_manager``, or ``None``, which
    leaves the clipboard :attr:`available` false and every call harmless.
    Transfers that cannot finish at once need :meth:`set_loop`.
    """

    def __init__(self, display: Display, manager: int | None) -> None:
        self._conn = display.connection
        self._loop: EventLoop | None = None
        self._manager = manager
        self._device: int | None = None
        # Each offer's MIME types, and which is the selection or a drag.
        self._offers: dict[int, list[str]] = {}
        self._selection: int | None = None
        self._drag: int | None = None
        self._sources: dict[int, bytes] = {}
        self._transfers: set[_Transfer] = set()
        if manager is not None:
            self._device = self._conn.allocate_id(
                "wl_data_device",
                version=self._conn.version_of(manager) or 1,
                handler=self._on_device,
            )
            self._conn.send(manager, "get_data_device", self._device, display.seat_oid)

    @property
    def available(self) -> bool:
        return self._device is not None and not self._conn.closed

    def set_loop(self, loop: EventLoop | None) -> None:
        self._loop = loop

    # Copying

    def set_text(self, text: str, serial: int) -> bool:
        """Make ``text`` the selection, for the input event ``serial``.

        The compositor ignores a serial that is not of a recent input event.
        Text over :data:`MAX_CLIPBOARD` bytes is cut. ``False`` when there is
        no clipboard to set.
        """
        if not self.available:
            return False
        assert self._manager is not None
        assert self._device is not None
        data = text.encode("utf-8", "replace")
        if len(data) > MAX_CLIPBOARD:
            # Not in the middle of a character.
            cut = data[:MAX_CLIPBOARD].decode("utf-8", "ignore")
            data = cut.encode("utf-8")
        source = self._conn.allocate_id(
            "wl_data_source", version=self._conn.version_of(self._manager) or 1
        )
        self._conn.set_handler(
            source, lambda event, args: self._on_source(source, event, args)
        )
        self._conn.send(self._manager, "create_data_source", source)
        for mime_type in _TEXT_TYPES:
            self._conn.send(source, "offer", mime_type)
        self._conn.send(self._device, "set_selection", source, serial)
        self._sources[source] = data
        # A refused selection may never be cancelled.
        while len(self._sources) > _MAX_SOURCES:
            self._drop_source(next(iter(self._sources)))
        self._conn.flush()
        return True

    def _on_source(self, source: int, event: str, args: tuple[Any, ...]) -> None:
        if event == "send":
            mime_type, box = args
            fd = box.take()
            data = self._sources.get(source)
            if data is None or mime_type not in _TEXT_TYPES:
                os.close(fd)
            else:
                self._send(fd, data)
        elif event == "cancelled":
            self._drop_source(source)

    def _drop_source(self, source: int) -> None:
        if self._sources.pop(source, None) is not None and not self._conn.closed:
            self._conn.send(source, "destroy")

    def _send(self, fd: int, data: bytes) -> None:
        transfer = _Transfer(self, fd, writing=True)
        transfer.data = bytearray(data)
        if len(self._transfers) >= _MAX_TRANSFERS:
            transfer.end()
            return
        self._transfers.add(transfer)
        try:
            os.set_blocking(fd, False)
        except OSError:
            transfer.end()
            return
        # Written at once when it fits. A file is never watched: it never
        # blocks, and the selector refuses it.
        self._write(transfer)
        if transfer.fd >= 0:
            if self._loop is None:
                transfer.end()
                return
            try:
                transfer.start(_SEND_TIMEOUT, self._write)
            except _GONE:
                transfer.end()

    def _write(self, transfer: _Transfer) -> None:
        with memoryview(transfer.data) as view:
            try:
                while transfer.sent < len(view):
                    transfer.sent += os.write(
                        transfer.fd, view[transfer.sent : transfer.sent + _CHUNK]
                    )
            except BlockingIOError:
                return
            except OSError:  # the reader went away
                pass
        transfer.end()

    # Pasting

    def request_text(self, callback: Callable[[str | None, bool], object]) -> None:
        """Call ``callback(text, cut)`` with the selection's text.

        ``text`` is ``None`` when there is no text, or it did not come in time;
        ``cut`` says that it was longer than :data:`MAX_CLIPBOARD` bytes. The
        callback runs later on the loop, or at once when there is nothing to
        ask for. It does not run after :meth:`close`.
        """
        offer = self._selection
        mime_type = None
        if offer is not None and self.available and self._loop is not None:
            offered = {kind.lower(): kind for kind in self._offers.get(offer, ())}
            mime_type = next(
                (offered[k.lower()] for k in _TEXT_TYPES if k.lower() in offered), None
            )
        if mime_type is None or len(self._transfers) >= _MAX_TRANSFERS:
            callback(None, False)
            return
        try:
            read, write = os.pipe()
        except OSError:
            callback(None, False)
            return
        transfer = _Transfer(self, read, writing=False)
        transfer.callback = callback
        self._transfers.add(transfer)
        try:
            os.set_blocking(read, False)
            self._conn.send(offer, "receive", mime_type, write)
            self._conn.flush()
            transfer.start(_RECEIVE_TIMEOUT, self._read)
        except BaseException:
            transfer.end()
            raise
        finally:
            # The end of the file comes only when no writer is left; the
            # connection keeps a duplicate if it could not send yet.
            os.close(write)

    def _read(self, transfer: _Transfer) -> None:
        cut = False
        try:
            while not cut:
                data = os.read(transfer.fd, _CHUNK)
                if not data:
                    break
                transfer.data += data
                cut = len(transfer.data) > MAX_CLIPBOARD
        except BlockingIOError:
            return
        except OSError:
            transfer.expire()
            return
        transfer.end()
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        # A cut leaves off the character it went through.
        text = decoder.decode(bytes(transfer.data[:MAX_CLIPBOARD]), final=not cut)
        assert transfer.callback is not None
        transfer.callback(text, cut)

    # The data device

    def _on_device(self, event: str, args: tuple[Any, ...]) -> None:
        if event == "data_offer":
            (offer,) = args
            types = self._offers[offer] = []
            self._conn.set_handler(
                offer,
                lambda name, values: (
                    types.append(values[0]) if name == "offer" else None
                ),
            )
        elif event == "selection":
            (offer,) = args
            old, self._selection = self._selection, offer or None
            if old != self._selection:
                self._drop_offer(old)
        elif event == "enter":
            offer = args[-1]
            self._drop_offer(self._drag)
            self._drag = offer or None
        elif event in ("leave", "drop"):
            self._drop_offer(self._drag)
            self._drag = None

    def _drop_offer(self, offer: int | None) -> None:
        if offer is None or self._offers.pop(offer, None) is None:
            return
        if not self._conn.closed:
            self._conn.send(offer, "destroy")

    def close(self) -> None:
        """Give up every transfer and destroy what is bound."""
        for transfer in list(self._transfers):
            transfer.end()
        for source in list(self._sources):
            self._drop_source(source)
        for offer in list(self._offers):
            self._drop_offer(offer)
        self._selection = self._drag = None
        device = self._device
        if (
            device is not None
            and not self._conn.closed
            and (self._conn.version_of(device) or 1) >= 2
        ):
            self._conn.send(device, "release")
        self._device = None
