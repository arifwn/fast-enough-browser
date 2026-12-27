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

from ._cells import Rows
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
        "target": Opt(Str(1000)),
        "download": Str(1000),
    },
    optional=frozenset({"download"}),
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
        "download": Str(1000),
    },
    optional=frozenset({"download"}),
)

REACTION = Obj(
    {
        "changed": Bool(),
        "navigate": Opt(REQUEST),
        "handled": Bool(),
        "hover_link": Opt(_URL),
        "hover_download": Str(1000),
        "cursor": Choice("default", "pointer", "text"),
        "options": Opt(List(_OPTION, _MAX_ITEMS)),
        "message": Opt(_TEXT),
        "scroll_x": _NUMBER,
        "scroll_y": _NUMBER,
        "scroll_row": Int(-(2**53), 2**53),
        "focus": Opt(_FOCUS),
        "matches": Int(0, 2**40),
        "match": Int(-1, 2**40),
        "selection": Bool(),
    },
    optional=frozenset({"hover_download"}),
)


# As the page session cuts them (ADR 0048).
_CONTEXT_URL = Opt(Str(64 * 1024))
_CONTEXT_TEXT = Str(4096)

CONTEXT = Obj(
    {
        "x": _NUMBER,
        "y": _NUMBER,
        "url": _CONTEXT_URL,
        "frame_url": _CONTEXT_URL,
        "link": Opt(
            Obj(
                {
                    "url": _CONTEXT_URL,
                    "scheme": Str(64),
                    "text": _CONTEXT_TEXT,
                    "download": Opt(Str(255)),
                }
            )
        ),
        "image": Opt(
            Obj({"url": _CONTEXT_URL, "scheme": Str(64), "alt": _CONTEXT_TEXT})
        ),
        "on_selection": Bool(),
        "selected": Int(0, MAX_TEXT),
        "field": Opt(
            Obj(
                {
                    "cut": Bool(),
                    "copy": Bool(),
                    "paste": Bool(),
                    "select_all": Bool(),
                }
            )
        ),
        "reaction": REACTION,
    }
)


def _check_pixels(frame: dict[str, Any]) -> None:
    if frame["width"] * frame["height"] > MAX_PIXELS:
        raise MessageError("a frame that is too large")
    if len(frame["rgba"]) != frame["width"] * frame["height"] * 4:
        raise MessageError("pixels that do not match the size")


def _check_fixed(frame: dict[str, Any]) -> None:
    width, height = frame["width"], frame["height"]
    for x, y, w, h, _axes in frame.get("fixed", ()):
        if not (0 <= x < x + w <= width and 0 <= y < y + h <= height):
            raise MessageError("a fixed rectangle out of the frame")


def _check_frame(frame: dict[str, Any]) -> None:
    _check_fixed(frame)
    if "view" in frame:
        x, y, w, h = frame["view"]
        if not (
            0 <= x <= x + w <= frame["width"] and 0 <= y <= y + h <= frame["height"]
        ):
            raise MessageError("a view out of the frame")
    if "from" in frame and "moved" not in frame:
        raise MessageError("part of a moved frame")
    if "moved" not in frame and "rects" not in frame:
        _check_pixels(frame)
        return
    if "moved" not in frame or "rects" not in frame or "id" not in frame:
        raise MessageError("part of a moved frame")
    width, height = frame["width"], frame["height"]
    if width * height > MAX_PIXELS:
        raise MessageError("a frame that is too large")
    dx, dy = frame["moved"]
    old_width, old_height = frame.get("from", (width, height))
    if old_width * old_height > MAX_PIXELS:
        raise MessageError("a frame that is too large")
    if not (-width < dx < old_width and -height < dy < old_height):
        raise MessageError("a move out of the frame")
    area = 0
    for x, y, w, h in frame["rects"]:
        if not (0 <= x < x + w <= width and 0 <= y < y + h <= height):
            raise MessageError("a rectangle out of the frame")
        area += w * h
    if area > width * height or len(frame["rgba"]) != area * 4:
        raise MessageError("pixels that do not match the rectangles")


# The number of a frame.
_FRAME_ID = Int(0, 2**53)
_SIZE = Int(1, 1_000_000)
_PIXEL_BYTES = Bytes(MAX_PIXELS * 4)

# A caret or a damaged rectangle in a frame, in pixels or cells.
_CARET_INT = Int(-(2**40), 2**40)

FRAME_PIXELS = Obj(
    {
        "id": _FRAME_ID,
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
        "bars": Tup(_NUMBER, _NUMBER),
        "canvas": Tup(Int(0, 255), Int(0, 255), Int(0, 255)),
        "fixed": List(
            Tup(_CARET_INT, _CARET_INT, _CARET_INT, _CARET_INT, Int(1, 3)), _MAX_ITEMS
        ),
        "view": Tup(_CARET_INT, _CARET_INT, _SIZE, _SIZE),
        "from": Tup(_SIZE, _SIZE),
        "moved": Tup(_CARET_INT, _CARET_INT),
        "rects": List(Tup(_CARET_INT, _CARET_INT, _CARET_INT, _CARET_INT), _MAX_ITEMS),
    },
    optional=frozenset(
        {
            "id",
            "caret",
            "damage",
            "bars",
            "canvas",
            "fixed",
            "view",
            "from",
            "moved",
            "rects",
        }
    ),
    also=_check_frame,
)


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
        "canvas": Opt(Tup(Int(0, 255), Int(0, 255), Int(0, 255))),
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
        # Last, so that the rest of the frame is checked before the cells are
        # built.
        "rows": Rows(),
    },
    optional=frozenset({"images", "placements", "caret"}),
    also=_check_cells,
)


def _check_patches(result: dict[str, Any]) -> None:
    if len(result["segments"]) != len(result["rows"]):
        raise MessageError("runs of cells without a place")


ANIMATION = Obj(
    {
        "changed": Bool(),
        "next_ms": Opt(Int(0, 2**53)),
        "patches": List(
            Obj(
                {
                    "x": Int(0, 2**40),
                    "y": Int(0, 2**40),
                    "width": _SIZE,
                    "height": _SIZE,
                    "rgba": _PIXEL_BYTES,
                },
                also=_check_pixels,
            ),
            _MAX_ITEMS,
        ),
        "segments": List(Tup(_CARET_INT, _CARET_INT), _MAX_ITEMS),
        "images": List(
            Obj(
                {
                    "image": Int(0, _MAX_ITEMS),
                    "width": _SIZE,
                    "height": _SIZE,
                    "rgba": _PIXEL_BYTES,
                },
                also=_check_pixels,
            ),
            _MAX_ITEMS,
        ),
        "rows": Rows(),
        "id": _FRAME_ID,
    },
    optional=frozenset({"id"}),
    also=_check_patches,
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

# A page to save: its text travels as raw bytes, and the engine's own limits
# (driver/_describe.py) keep the numbers below these.
_SAVED_TEXT = Str(64 * 1024 * 1024)


def _check_saved(result: dict[str, Any]) -> None:
    files, resources = result["files"], result["resources"]
    if not files:
        raise MessageError("a page to save without a document")
    for file in files:
        previous = 0
        for offset, resource, _, _ in file["refs"]:
            if not previous <= offset <= len(file["text"]) or resource >= len(
                resources
            ):
                raise MessageError("a reference out of place")
            previous = offset
    for resource in resources:
        if resource["file"] is not None and resource["file"] >= len(files):
            raise MessageError("a sheet without its text")


SAVED_PAGE = Obj(
    {
        "files": List(
            Obj(
                {
                    "text": _SAVED_TEXT,
                    "refs": List(
                        Tup(Int(0, 2**40), Int(0, _MAX_ITEMS), Bool(), _TEXT), 20_000
                    ),
                }
            ),
            300,
        ),
        "resources": List(
            Obj(
                {
                    "url": _URL,
                    "kind": Choice("file", "sheet"),
                    "file": Opt(Int(1, 300)),
                }
            ),
            2000,
        ),
    },
    also=_check_saved,
)

METHODS: dict[str, Method] = {
    "info": Method((), INFO),
    "describe_for_saving": Method((), SAVED_PAGE),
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
            _p("base", Opt(_FRAME_ID), None, kw=True),
            _p("scrollbar", Float(0.0, 1000.0), 0.0, kw=True),
            _p(
                "margins",
                Tup(*(Float(0.0, 100_000.0),) * 3),
                (0.0, 0.0, 0.0),
                kw=True,
            ),
            _p("extend", Bool(), False, kw=True),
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
    "blocking_resources": Method((), List(_URL, _MAX_ITEMS)),
    "resources_arrived": Method(
        (_p("urls", List(_URL, _MAX_ITEMS)),),
        Obj({"changed": Bool()}),
    ),
    "set_color_scheme": Method((_p("scheme", Choice("light", "dark")),), REACTION),
    "advance_animations": Method((_p("elapsed_ms", Int(0, 2**53)),), ANIMATION),
    "scroll_position": Method((), _SCROLL),
    "restore_scroll": Method(_POINT, Null()),
    "go_to": Method((_p("url", _URL),), Null()),
    "update_elements": Method(
        (
            _p(
                "changes",
                List(Tup(Str(100), Str(100), Opt(_TEXT)), 1000),
                (),
            ),
        ),
        REACTION,
    ),
    "scroll_to": Method(_POINT, REACTION),
    "scroll_by": Method((_p("dx", _COORDINATE), _p("dy", _COORDINATE)), REACTION),
    "pointer_down": Method(
        (
            *_POINT,
            _CELLS,
            _p("count", Int(1, 1000), 1, kw=True),
            _p("shift", Bool(), False, kw=True),
        ),
        REACTION,
    ),
    "context_at": Method(
        (
            _p("x", Opt(_COORDINATE), None),
            _p("y", Opt(_COORDINATE), None),
            _CELLS,
        ),
        CONTEXT,
    ),
    "context_url": Method((_p("which", Choice("link", "image")),), Opt(_URL)),
    "select_all": Method((), REACTION),
    "clear_selection": Method((), REACTION),
    "selected_text": Method((), _TEXT),
    "pointer_up": Method((*_POINT, _CELLS), REACTION),
    "pointer_move": Method((*_POINT, _CELLS), REACTION),
    "key": Method(
        (
            _p("name", Str(100)),
            _p("shift", Bool(), False, kw=True),
            _p("word", Bool(), False, kw=True),
        ),
        REACTION,
    ),
    "delete_selection": Method((), REACTION),
    "text": Method((_p("string", _TEXT),), REACTION),
    "clear_field": Method((), REACTION),
    "focus_next": Method((), REACTION),
    "focus_previous": Method((), REACTION),
    "activate": Method((), REACTION),
    "choose": Method((_p("index", Int(-(2**40), 2**40)),), REACTION),
    "find": Method((_p("query", _TEXT), _BACKWARDS), REACTION),
    "find_next": Method((_BACKWARDS,), REACTION),
}
