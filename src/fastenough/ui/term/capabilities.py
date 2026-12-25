"""What the terminal can do (ADR 0012, point 3).

The environment gives the colour depth; queries to the terminal give the
graphics protocol, the cell size in pixels, synchronized output, the kitty
keyboard protocol and the background colour (``COLORFGBG`` when the terminal
does not say). Detection can be wrong, so ``color``, ``images`` and
``render`` override it.

The queries end with a request for the primary device attributes, which every
terminal answers: its reply means that no other one is coming. A terminal
that answers nothing costs :data:`QUERY_TIMEOUT` seconds and gets safe
defaults. No queries are sent unless both descriptors are terminals, nor when
``TERM`` is ``dumb``, nor on Windows, whose console input does not carry
replies.
"""

from __future__ import annotations

import contextlib
import os
import re
import select
import signal
import struct
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

from .input import Decoder, Event, KeyEvent, Modifiers, Reply
from .output import DEPTHS, Mode, PosixMode, write_all

__all__ = [
    "COLOR_CHOICES",
    "IMAGE_CHOICES",
    "PROTOCOLS",
    "QUERY_TIMEOUT",
    "RENDER_CHOICES",
    "Capabilities",
    "Detection",
    "color_depth",
    "detect",
    "luminance",
    "utf8_locale",
]

QUERY_TIMEOUT = 0.5
PROTOCOLS = ("kitty", "iterm2", "sixel")
COLOR_CHOICES = ("auto", *DEPTHS)
IMAGE_CHOICES = (
    "auto",
    *PROTOCOLS,
    "halfblocks",
    "quadrants",
    "sextants",
    "braille",
    "ascii",
    "alt",
    "none",
)
RENDER_CHOICES = ("auto", "text", "pixels")
DEFAULT_CELL_SIZE = (8, 16)
_MAX_CELL = 200

_XTVERSION = "\x1b[>0q"
_KITTY_GRAPHICS = "\x1b_Gi=31,s=1,v=1,a=q,t=d,f=24;AAAA\x1b\\"
_KITTY_KEYBOARD = "\x1b[?u"
_SYNCHRONIZED = "\x1b[?2026$p"
_CELL_SIZE = "\x1b[16t"
_DEVICE_ATTRIBUTES = "\x1b[c"
_BACKGROUND = "\x1b]11;?\x1b\\"
_RGB_REPLY = re.compile(
    r"rgb:([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})\Z"
)
# The colours of the 16 ANSI indexes ``COLORFGBG`` names, as xterm has them.
_ANSI_COLORS = (
    (0, 0, 0),
    (205, 0, 0),
    (0, 205, 0),
    (205, 205, 0),
    (0, 0, 238),
    (205, 0, 205),
    (0, 205, 205),
    (229, 229, 229),
    (127, 127, 127),
    (255, 0, 0),
    (0, 255, 0),
    (255, 255, 0),
    (92, 92, 255),
    (255, 0, 255),
    (0, 255, 255),
    (255, 255, 255),
)


@dataclass(frozen=True, slots=True)
class Capabilities:
    """``images`` is a protocol, a character-cell method, ``"alt"`` or
    ``"none"``; ``protocol`` the graphics protocol found (or forced by
    ``images``), also when ``images`` asks for cells, else ``None``;
    ``render`` is ``"text"`` or ``"pixels"``; ``cell_size`` is
    ``(width, height)`` in pixels; ``name`` is what ``XTVERSION`` answered.

    ``background`` is the terminal's background colour as ``(r, g, b)`` and
    ``dark`` whether it is dark, both ``None`` when unknown."""

    depth: str = "none"
    images: str = "ascii"
    render: str = "text"
    cell_size: tuple[int, int] = DEFAULT_CELL_SIZE
    synchronized: bool = False
    kitty_keyboard: bool = False
    name: str = ""
    background: tuple[int, int, int] | None = None
    dark: bool | None = None
    unicode: bool = True
    protocol: str | None = None


@dataclass(frozen=True, slots=True)
class Detection:
    """The capabilities, and what reading them left over.

    Give ``decoder`` to the input source, and handle ``events``, which were
    typed while the terminal was being asked.
    """

    capabilities: Capabilities
    decoder: Decoder = field(default_factory=Decoder)
    events: tuple[Event, ...] = ()


def color_depth(env: Mapping[str, str], tty: bool, platform: str = sys.platform) -> str:
    """The colour depth from ``NO_COLOR``, ``COLORTERM`` and ``TERM``."""
    term = env.get("TERM", "")
    if not tty or env.get("NO_COLOR") or term == "dumb":
        return "none"
    if env.get("COLORTERM", "").lower() in ("truecolor", "24bit"):
        return "truecolor"
    if env.get("WT_SESSION") or term.endswith(("-direct", "-truecolor")):
        return "truecolor"
    if "256color" in term:
        return "256"
    if not term:
        # A Windows console sets no TERM; with VT processing it has 24 bits.
        return "truecolor" if platform == "win32" else "none"
    return "16"


def _multiplexed(env: Mapping[str, str]) -> bool:
    return bool(env.get("TMUX")) or env.get("TERM", "").startswith(("screen", "tmux"))


def luminance(color: tuple[int, int, int]) -> float:
    """The relative luminance of an sRGB colour (WCAG)."""
    r, g, b = (
        c / 12.92 if (c := channel / 255.0) <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        for channel in color
    )
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _background(
    replies: dict[str, Reply], env: Mapping[str, str]
) -> tuple[tuple[int, int, int] | None, bool | None]:
    """The background colour and whether it is dark."""
    reply = replies.get("background")
    match = None if reply is None else _RGB_REPLY.match(reply.data)
    if match is not None:
        r, g, b = (
            (int(part, 16) * 255 * 2 + (limit := 16 ** len(part) - 1)) // (2 * limit)
            for part in match.groups()
        )
        return (r, g, b), luminance((r, g, b)) < 0.5
    last = env.get("COLORFGBG", "").split(";")
    index = last[-1]
    if len(last) < 2 or not (index.isascii() and index.isdigit() and len(index) <= 2):
        return None, None
    index = int(index)
    if index >= len(_ANSI_COLORS):
        return None, None
    return _ANSI_COLORS[index], index <= 6 or index == 8


def _protocol(
    env: Mapping[str, str], replies: dict[str, Reply], name: str
) -> str | None:
    graphics = replies.get("kitty-graphics")
    if graphics is not None and graphics.data.partition(";")[2] == "OK":
        return "kitty"
    program = env.get("TERM_PROGRAM", "")
    if program in ("iTerm.app", "WezTerm", "mintty") or name.startswith(
        ("iTerm2", "WezTerm", "mintty")
    ):
        return "iterm2"
    attributes = replies.get("da1")
    # The first number is the device class, not an attribute.
    if attributes is not None and 4 in attributes.params[1:]:
        return "sixel"
    return None


def _window_pixels(fd: int) -> tuple[int, int] | None:
    """A cell's size from the pixel fields of ``TIOCGWINSZ``."""
    try:
        import fcntl
        import termios

        data = fcntl.ioctl(fd, termios.TIOCGWINSZ, bytes(8))
    except (ImportError, OSError):
        return None
    rows, columns, width, height = struct.unpack("HHHH", data)
    if rows and columns and width >= columns and height >= rows:
        return (width // columns, height // rows)
    return None


def _cell_size(replies: dict[str, Reply], fd: int) -> tuple[int, int]:
    reply = replies.get("window")
    size = None
    if reply is not None and len(reply.params) == 3 and reply.params[0] == 6:
        size = (reply.params[2], reply.params[1])
    for candidate in (size, _window_pixels(fd)):
        if candidate and all(0 < side <= _MAX_CELL for side in candidate):
            return candidate
    return DEFAULT_CELL_SIZE


@contextlib.contextmanager
def _restored_on_signal(mode: Mode) -> Iterator[None]:
    """Leave raw mode before a signal that ends the process is acted on."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    previous: dict[int, object] = {}

    def handle(signum: int, frame: object) -> None:
        mode.leave()
        before = previous[signum]
        if callable(before):
            before(signum, frame)
        else:
            signal.signal(signum, signal.SIG_DFL)
            os.kill(os.getpid(), signum)

    for name in ("SIGTERM", "SIGHUP", "SIGINT"):
        signum = getattr(signal, name, None)
        if signum is None:
            continue
        before = signal.getsignal(signum)
        if before is not signal.SIG_IGN and before is not None:
            previous[signum] = before
            signal.signal(signum, handle)
    try:
        yield
    finally:
        for signum, before in previous.items():
            signal.signal(signum, before)  # type: ignore[arg-type]


def _typed(event: Event) -> Event:
    """Enter typed before raw mode was on arrives as a line feed, which raw
    mode would read as Ctrl+J."""
    if (
        isinstance(event, KeyEvent)
        and event.modifiers == Modifiers.CTRL
        and event.name.lower() == "j"
    ):
        return KeyEvent("enter")
    return event


def _ask(
    in_fd: int,
    out_fd: int,
    queries: str,
    decoder: Decoder,
    timeout: float,
    mode: Mode,
) -> tuple[dict[str, Reply], list[Event]]:
    replies: dict[str, Reply] = {}
    typed: list[Event] = []
    with _restored_on_signal(mode):
        _query(in_fd, out_fd, queries, decoder, timeout, mode, replies, typed)
    return replies, typed


def _query(
    in_fd: int,
    out_fd: int,
    queries: str,
    decoder: Decoder,
    timeout: float,
    mode: Mode,
    replies: dict[str, Reply],
    typed: list[Event],
) -> None:
    mode.enter()
    try:
        write_all(out_fd, queries.encode("ascii"))
        deadline = time.monotonic() + timeout
        while "da1" not in replies:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([in_fd], [], [], left)[0]:
                break
            try:
                data = os.read(in_fd, 4096)
            except BlockingIOError:
                continue
            if not data:
                break
            for event in decoder.feed(data):
                if isinstance(event, Reply):
                    # Only the mode that was asked about.
                    if event.kind != "mode" or event.params[:1] == (2026,):
                        replies[event.kind] = event
                else:
                    typed.append(_typed(event))
        # A terminal that does not know a query may have printed some of it.
        write_all(out_fd, b"\r\x1b[2K")
    finally:
        mode.leave()


def utf8_locale(env: Mapping[str, str], platform: str = sys.platform) -> bool:
    """Whether the locale says the terminal reads UTF-8.

    ``LC_ALL``, else ``LC_CTYPE``, else ``LANG``. CPython sets ``LC_CTYPE``
    itself when it starts in the C locale (PEP 538), which says nothing of
    the terminal, so ``LANG=C`` counts over such a value. Windows consoles
    are taken as able.
    """
    if platform == "win32":
        return True
    value = env.get("LC_ALL") or ""
    if not value:
        value = env.get("LC_CTYPE") or ""
        lang = env.get("LANG") or ""
        if not value or (lang in ("C", "POSIX") and value.startswith(("C.", "UTF"))):
            value = lang
    codeset = value.partition("@")[0]  # as in sr_RS.UTF-8@latin
    return codeset.lower().replace("-", "").endswith("utf8")


def detect(
    in_fd: int = 0,
    out_fd: int = 1,
    *,
    env: Mapping[str, str] | None = None,
    color: str = "auto",
    images: str = "auto",
    render: str = "auto",
    timeout: float = QUERY_TIMEOUT,
) -> Detection:
    """Find what the terminal on ``in_fd`` and ``out_fd`` can do.

    ``color``, ``images`` and ``render`` take the values of
    :data:`COLOR_CHOICES`, :data:`IMAGE_CHOICES` and :data:`RENDER_CHOICES`.
    ``color`` overrides ``NO_COLOR``. ``render="pixels"`` needs a graphics
    protocol and is ``"text"`` without one. A cell method in ``images`` leaves
    the protocol found in ``protocol``, for pixels and for switching later.
    """
    for label, value, choices in (
        ("color", color, COLOR_CHOICES),
        ("images", images, IMAGE_CHOICES),
        ("render", render, RENDER_CHOICES),
    ):
        if value not in choices:
            raise ValueError(f"unknown {label}: {value!r}")
    if env is None:
        env = os.environ
    tty = os.isatty(out_fd)
    multiplexed = _multiplexed(env)
    term = env.get("TERM", "")

    decoder = Decoder()
    replies: dict[str, Reply] = {}
    typed: list[Event] = []
    if tty and os.isatty(in_fd) and os.name == "posix" and term != "dumb":
        queries = [_XTVERSION]
        # Behind a multiplexer graphics are off unless asked for, and GNU
        # screen and the Linux console may print what they do not know.
        if not multiplexed and term != "linux":
            queries += [_KITTY_GRAPHICS, _BACKGROUND]
        queries += [_KITTY_KEYBOARD, _SYNCHRONIZED, _CELL_SIZE, _DEVICE_ATTRIBUTES]
        replies, typed = _ask(
            in_fd, out_fd, "".join(queries), decoder, timeout, PosixMode(in_fd)
        )

    version = replies.get("xtversion")
    name = version.data[:100] if version is not None else ""
    depth = color_depth(env, tty) if color == "auto" else color
    if images in PROTOCOLS:
        protocol = images
    else:
        protocol = None
        if tty and not multiplexed and term != "dumb":
            protocol = _protocol(env, replies, name)
        if images == "auto":
            images = protocol or ("ascii" if depth == "none" else "halfblocks")
    render = "pixels" if render == "pixels" and protocol is not None else "text"
    mode = replies.get("mode")
    background, dark = _background(replies, env) if tty else (None, None)
    capabilities = Capabilities(
        depth=depth,
        images=images,
        render=render,
        cell_size=_cell_size(replies, out_fd),
        synchronized=mode is not None and mode.params[1:2] in ((1,), (2,), (3,)),
        kitty_keyboard="kitty-keyboard" in replies,
        name=name,
        background=background,
        dark=dark,
        unicode=utf8_locale(env),
        protocol=protocol,
    )
    return Detection(capabilities, decoder, tuple(typed))
