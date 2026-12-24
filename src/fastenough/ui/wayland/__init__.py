"""Pure Python Wayland client protocol layer (ADR 0043)."""

from __future__ import annotations

from ._connection import (
    CLIENT_ID_MAX,
    CLIENT_ID_MIN,
    DISPLAY_ID,
    SERVER_ID_MAX,
    SERVER_ID_MIN,
    Connection,
    ConnectionClosedError,
    DisplayError,
    EventHandler,
)
from ._protocol import INTERFACES, Arg, Enum, EnumEntry, Interface, Message
from ._wire import ProtocolError, ReceivedFd, WaylandError

__all__ = [
    "CLIENT_ID_MAX",
    "CLIENT_ID_MIN",
    "DISPLAY_ID",
    "INTERFACES",
    "SERVER_ID_MAX",
    "SERVER_ID_MIN",
    "Arg",
    "Connection",
    "ConnectionClosedError",
    "DisplayError",
    "Enum",
    "EnumEntry",
    "EventHandler",
    "Interface",
    "Message",
    "ProtocolError",
    "ReceivedFd",
    "WaylandError",
]
