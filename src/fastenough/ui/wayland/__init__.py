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
from ._display import REQUIRED_GLOBALS, Display, MissingGlobalError, OutputInfo
from ._protocol import INTERFACES, Arg, Enum, EnumEntry, Interface, Message
from ._shm import (
    FORMAT_ABGR8888,
    FORMAT_ARGB8888,
    FORMAT_XRGB8888,
    BufferChain,
    ShmBuffer,
    rgba_to_argb8888,
)
from ._window import ResizeEdge, ToplevelState, Window, WindowConfigure
from ._wire import ProtocolError, ReceivedFd, WaylandError

__all__ = [
    "CLIENT_ID_MAX",
    "CLIENT_ID_MIN",
    "DISPLAY_ID",
    "FORMAT_ABGR8888",
    "FORMAT_ARGB8888",
    "FORMAT_XRGB8888",
    "INTERFACES",
    "REQUIRED_GLOBALS",
    "SERVER_ID_MAX",
    "SERVER_ID_MIN",
    "Arg",
    "BufferChain",
    "Connection",
    "ConnectionClosedError",
    "Display",
    "DisplayError",
    "Enum",
    "EnumEntry",
    "EventHandler",
    "Interface",
    "Message",
    "MissingGlobalError",
    "OutputInfo",
    "ProtocolError",
    "ReceivedFd",
    "ResizeEdge",
    "ShmBuffer",
    "ToplevelState",
    "WaylandError",
    "Window",
    "WindowConfigure",
    "rgba_to_argb8888",
]
