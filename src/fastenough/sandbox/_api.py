"""The methods of :class:`~fastenough.driver.page.PageSession` as messages.

One table for the engine host and for the client: each method's arguments and
the shape of its result. A public method of ``PageSession`` that is missing here
fails ``tests/driver/test_page.py``.

The browser process treats the results as hostile, so every string, list and
number is bounded.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ._schema import (
    Bool,
    Bytes,
    Check,
    Choice,
    Float,
    Int,
    List,
    MessageError,
    Null,
    Obj,
    Opt,
    Str,
    Tup,
)

__all__ = [
    "MAX_PIXELS",
    "MAX_TEXT",
    "MAX_URL",
    "METHODS",
    "Method",
    "Param",
]

# A URL can be a whole page read from standard input, as a ``data:`` URL.
MAX_URL = 32 * 1024 * 1024
# A field's value, a title or a message.
MAX_TEXT = 4 * 1024 * 1024
# The page session's own limit on the size of a frame.
MAX_PIXELS = 100_000_000
_MAX_CELLS = 16_000_000
_MAX_CELL_TEXT = 100_000
_MAX_LINKS = 1_000_000
_MAX_ITEMS = 100_000
_NOTHING = object()


@dataclass(frozen=True, slots=True)
class Param:
    name: str
    check: Check
    default: Any = _NOTHING
    keyword: bool = False

    @property
    def required(self) -> bool:
        return self.default is _NOTHING


@dataclass(frozen=True, slots=True)
class Method:
    params: tuple[Param, ...]
    result: Check

    def arguments(self) -> Obj:
        return Obj(
            {p.name: p.check for p in self.params},
            optional=frozenset(p.name for p in self.params if not p.required),
        )

    def bind(self, args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any]:
        """The arguments by name, as a call of the method would take them."""
        positional = [p for p in self.params if not p.keyword]
        if len(args) > len(positional):
            raise TypeError("too many positional arguments")
        bound = {p.name: value for p, value in zip(positional, args, strict=False)}
        for name, value in kwargs.items():
            if name in bound:
                raise TypeError(f"got multiple values for argument {name!r}")
            if not any(p.name == name for p in self.params):
                raise TypeError(f"unexpected argument {name!r}")
            bound[name] = value
        for p in self.params:
            if p.required and p.name not in bound:
                raise TypeError(f"missing argument {p.name!r}")
        return bound


_NUMBER = Float()
_COORDINATE = Float(-1e12, 1e12)
_URL = Str(MAX_URL)
_TEXT = Str(MAX_TEXT)
_SCROLL = Obj({"scroll_x": _NUMBER, "scroll_y": _NUMBER})

REQUEST = Obj(
    {
        "method": Choice("GET", "POST"),
        "url": _URL,
        "body": Opt(Bytes(64 * 1024 * 1024)),
        "content_type": Opt(Str(1000, forbidden="\r\n\0")),
        "referrer": Opt(_URL),
    }
)

_OPTION = Obj(
    {
        "label": _TEXT,
        "group": Opt(_TEXT),
        "disabled": Bool(),
        "selected": Bool(),
    }
)

_FOCUS = Obj(
    {
        "tag": Str(1000),
        "type": Opt(Str(1000)),
        "link": Opt(_URL),
        "value": Opt(_TEXT),
        "caret": Opt(Int(0, MAX_TEXT)),
    }
)

REACTION = Obj(
    {
        "changed": Bool(),
        "navigate": Opt(REQUEST),
        "handled": Bool(),
        "hover_link": Opt(_URL),
        "cursor": Choice("default", "pointer", "text"),
        "options": Opt(List(_OPTION, _MAX_ITEMS)),
        "message": Opt(_TEXT),
        "scroll_x": _NUMBER,
        "scroll_y": _NUMBER,
        "scroll_row": Int(-(2**53), 2**53),
        "focus": Opt(_FOCUS),
        "matches": Int(0, 2**40),
        "match": Int(-1, 2**40),
    }
)


def _check_pixels(frame: dict[str, Any]) -> None:
    if frame["width"] * frame["height"] > MAX_PIXELS:
        raise MessageError("a frame that is too large")
    if len(frame["rgba"]) != frame["width"] * frame["height"] * 4:
        raise MessageError("pixels that do not match the size")


_SIZE = Int(1, 1_000_000)
_PIXEL_BYTES = Bytes(MAX_PIXELS * 4)

# A caret or a damaged rectangle in a frame, in pixels or cells.
_CARET_INT = Int(-(2**40), 2**40)

FRAME_PIXELS = Obj(
    {
        "width": _SIZE,
        "height": _SIZE,
        "scale": Float(0.0, 1000.0),
        "rgba": _PIXEL_BYTES,
        "scroll_x": _NUMBER,
        "scroll_y": _NUMBER,
        "content_width": _NUMBER,
        "content_height": _NUMBER,
        "caret": Opt(Tup(_CARET_INT, _CARET_INT, _CARET_INT, _CARET_INT)),
        "damage": Opt(
            List(Tup(_CARET_INT, _CARET_INT, _CARET_INT, _CARET_INT), _MAX_ITEMS)
        ),
    },
    optional=frozenset({"caret", "damage"}),
    also=_check_pixels,
)


class Rows(Check):
    """The rows of a cell frame, checked in one tight loop (there are many)."""

    def dec_plain(self, value: Any) -> Any:
        if not isinstance(value, list):
            raise MessageError("expected rows")
        total = 0
        for row in value:
            if not isinstance(row, list):
                raise MessageError("expected a row")
            total += len(row)
            if total > _MAX_CELLS:
                raise MessageError("too many cells")
            for cell in row:
                if not isinstance(cell, list) or len(cell) != 5:
                    raise MessageError("expected a cell")
                char, fg, bg, flags, link = cell
                if type(char) is not str or len(char) > _MAX_CELL_TEXT:
                    raise MessageError("bad cell text")
                for color in (fg, bg):
                    if color is None:
                        continue
                    if not isinstance(color, list) or len(color) != 3:
                        raise MessageError("bad colour")
                    for channel in color:
                        if type(channel) is not int or not 0 <= channel <= 255:
                            raise MessageError("bad colour")
                if type(flags) is not int or not 0 <= flags <= 31:
                    raise MessageError("bad cell flags")
                if type(link) is not int or not 0 <= link <= 2**53:
                    raise MessageError("bad cell link")
        return value


def _check_cells(frame: dict[str, Any]) -> None:
    if ("images" in frame) != ("placements" in frame):
        raise MessageError("images without placements")
    images = frame.get("images", ())
    for placement in frame.get("placements", ()):
        if placement["image"] >= len(images):
            raise MessageError("a placement of no image")


_CELL_COUNT = Int(0, 2**40)

FRAME_CELLS = Obj(
    {
        "columns": _CELL_COUNT,
        "width": _CELL_COUNT,
        "truncated": Bool(),
        "rows": Rows(),
        "links": List(Tup(Int(0, 2**53), _URL), _MAX_LINKS),
        "scroll_row": _CELL_COUNT,
        "total_rows": _CELL_COUNT,
        "caret": Opt(Tup(_CARET_INT, _CARET_INT)),
        "images": List(
            Obj(
                {"width": _SIZE, "height": _SIZE, "rgba": _PIXEL_BYTES},
                also=_check_pixels,
            ),
            _MAX_ITEMS,
        ),
        "placements": List(
            Obj(
                {
                    "row": Int(-(2**40), 2**40),
                    "column": Int(-(2**40), 2**40),
                    "rows": _CELL_COUNT,
                    "columns": _CELL_COUNT,
                    "source": Tup(_NUMBER, _NUMBER, _NUMBER, _NUMBER),
                    "image": Int(0, _MAX_ITEMS),
                }
            ),
            _MAX_ITEMS,
        ),
    },
    optional=frozenset({"images", "placements", "caret"}),
    also=_check_cells,
)

INFO = Obj(
    {
        "url": _URL,
        "title": _TEXT,
        "status": Int(0, 999),
        "content_type": Opt(Str(1000)),
        "left": Opt(_SCROLL),
    }
)


def _p(name: str, check: Check, default: Any = _NOTHING, *, kw: bool = False) -> Param:
    return Param(name, check, default, kw)


_CELLS = _p("cells", Bool(), False, kw=True)
_POINT = (_p("x", _COORDINATE), _p("y", _COORDINATE))
_BACKWARDS = _p("backwards", Bool(), False, kw=True)

METHODS: dict[str, Method] = {
    "info": Method((), INFO),
    "subresources": Method(
        (),
        List(Obj({"url": _URL, "kind": Choice("style", "image", "icon")}), _MAX_ITEMS),
    ),
    "refresh": Method(
        (),
        Opt(Obj({"delay": Float(0.0, 1e12), "request": REQUEST})),
    ),
    "frame_pixels": Method(
        (
            _p("width", Int(1, 100_000)),
            _p("height", Int(1, 100_000)),
            _p("scroll_x", Opt(_COORDINATE), None),
            _p("scroll_y", Opt(_COORDINATE), None),
            _p("scale", Float(0.0, 100.0), 1.0),
            _p("full_page", Bool(), False, kw=True),
            _p("max_height", Opt(_COORDINATE), None, kw=True),
        ),
        FRAME_PIXELS,
    ),
    "frame_cells": Method(
        (
            _p("columns", Int(1, 100_000)),
            _p("rows", Opt(Int(0, 10_000_000)), None),
            _p("scroll_row", Opt(Int(-(2**40), 2**40)), None),
            _p("ascii", Bool(), False, kw=True),
            _p("images", Str(100), "halfblocks", kw=True),
            _p("overflow", Str(100), "grow", kw=True),
            _p("graphics", Bool(), False, kw=True),
        ),
        FRAME_CELLS,
    ),
    "scroll_position": Method((), _SCROLL),
    "restore_scroll": Method(_POINT, Null()),
    "go_to": Method((_p("url", _URL),), Null()),
    "scroll_to": Method(_POINT, REACTION),
    "scroll_by": Method((_p("dx", _COORDINATE), _p("dy", _COORDINATE)), REACTION),
    "pointer_down": Method((*_POINT, _CELLS), REACTION),
    "pointer_up": Method((*_POINT, _CELLS), REACTION),
    "pointer_move": Method((*_POINT, _CELLS), REACTION),
    "key": Method(
        (_p("name", Str(100)), _p("shift", Bool(), False, kw=True)), REACTION
    ),
    "text": Method((_p("string", _TEXT),), REACTION),
    "focus_next": Method((), REACTION),
    "focus_previous": Method((), REACTION),
    "activate": Method((), REACTION),
    "choose": Method((_p("index", Int(-(2**40), 2**40)),), REACTION),
    "find": Method((_p("query", _TEXT), _BACKWARDS), REACTION),
    "find_next": Method((_BACKWARDS,), REACTION),
}
