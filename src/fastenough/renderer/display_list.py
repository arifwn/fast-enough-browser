"""Backend-independent display list commands (step 1b, ADR 0006).

A :class:`DisplayList` is an immutable, flat sequence of drawing commands in
CSS pixel page coordinates:

- :class:`FillCanvas`: the canvas background (CSS Backgrounds 3 §2.11.2),
  which covers the whole canvas however large the output surface is.
- :class:`FillRect`: solid or translucent rectangle fill.
- :class:`DrawBorder`: four-sided box border (border box, widths, colors, styles).
- :class:`DrawText`: text run positioned at its baseline start, carrying a
  :class:`FontSpec` with enough metadata for raster and PDF backends.
- :class:`DrawLine`: line segment (used for text decorations).
- :class:`DrawImage`: single image rectangle (with optional source crop).
- :class:`DrawTiledImage`: tiled background image layer (clip rect, tile origin,
  tile size, spacing, and repeat flags).
- :class:`DrawPath`: a path filled, or stroked when it carries a
  :class:`~fastenough.renderer.vector.Stroke` (step 6d); an SVG shape with both
  is two commands.
- :class:`PushClip` / :class:`PopClip`: axis-aligned clip rectangle stack.

Colors are ``(r, g, b, a)`` integer tuples in ``0..255`` with straight
(non-premultiplied) alpha. :meth:`DisplayList.dump` produces a deterministic
line-oriented text representation for golden tests.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any, TypeAlias

from fastenough.css import values

from .geometry import Edges, Point, Radii, Rect, Size
from .images import Image
from .vector import Path, Stroke, Transform

RGBA: TypeAlias = tuple[int, int, int, int]

__all__ = [
    "RGBA",
    "DisplayCommand",
    "DisplayList",
    "DrawBorder",
    "DrawImage",
    "DrawLine",
    "DrawPath",
    "DrawText",
    "DrawTiledImage",
    "FillCanvas",
    "FillRect",
    "FontSpec",
    "PopClip",
    "PushClip",
    "channel_byte",
    "color_to_rgba",
]


def channel_byte(value: float) -> int:
    """A colour channel (0 to 255) as a byte, halves rounded up as in browsers.

    The tolerance keeps conversion noise from deciding: ``hwb(20 10% 10%)`` has
    a green of 93.49999999999996, which is 93.5.
    """
    return math.floor(max(0.0, min(255.0, value)) + 0.5 + 1e-9)


def color_to_rgba(color_val: Any) -> RGBA | None:
    """Convert a computed CSS color to clamped ``(r, g, b, a)`` ints or ``None``.

    A missing component (``none``) is drawn as zero, the alpha included.
    """
    if isinstance(color_val, values.ColorFunction):
        if color_val.alpha is None:
            return None
        c = values.convert_color(color_val, "srgb")
        if isinstance(c, values.ColorFunction):
            r, g, b = (255.0 * (channel or 0.0) for channel in c.channels)
            c = values.Color(r, g, b, c.alpha)
    elif isinstance(color_val, values.Color):
        c = color_val
    else:
        return None
    if c.alpha <= 0.0:
        return None
    a = channel_byte(c.alpha * 255.0)
    if a == 0:
        return None
    return (channel_byte(c.r), channel_byte(c.g), channel_byte(c.b), a)


def _fmt_num(v: float) -> str:
    if v == 0.0:
        return "0"
    if v.is_integer():
        return str(int(v))
    return f"{v:.4f}".rstrip("0").rstrip(".")


def _fmt_rect(r: Rect) -> str:
    return (
        f"({_fmt_num(r.x)}, {_fmt_num(r.y)}, {_fmt_num(r.width)}, {_fmt_num(r.height)})"
    )


def _fmt_color(c: RGBA | None) -> str:
    if c is None:
        return "none"
    return f"rgba({c[0]}, {c[1]}, {c[2]}, {c[3]})"


_ZERO_SIZE = Size(0.0, 0.0)


def _fmt_radii(radii: Radii | None) -> str:
    """`` radii=(...)`` in ``top-left ... bottom-left`` order, or nothing."""
    if radii is None:
        return ""
    corners = ", ".join(f"{_fmt_num(h)} {_fmt_num(v)}" for h, v in radii)
    return f" radii=({corners})"


@dataclass(frozen=True, slots=True)
class FontSpec:
    """Font metadata attached to a :class:`DrawText` command."""

    size: float
    weight: int
    style: str
    key: str


@dataclass(frozen=True, slots=True)
class FillCanvas:
    """Fill the whole canvas with the canvas background color.

    The canvas is infinite, so a backend fills its entire output surface (a
    raster buffer, a PDF page), not a rectangle the size of the content.
    """

    color: RGBA


@dataclass(frozen=True, slots=True)
class FillRect:
    """Fill an axis-aligned rectangle with a solid or translucent color.

    ``radii`` rounds its corners (``None`` for square ones).
    """

    rect: Rect
    color: RGBA
    radii: Radii | None = None


@dataclass(frozen=True, slots=True)
class DrawBorder:
    """Draw a four-sided box border inside ``rect`` (the border box).

    ``styles`` are CSS border styles and ``radii`` the used radii of the outer
    edge (``None`` for square corners). An outline is a ``DrawBorder`` too,
    whose ``rect`` is its outer edge.
    """

    rect: Rect
    widths: Edges
    colors: tuple[RGBA | None, RGBA | None, RGBA | None, RGBA | None]
    styles: tuple[str, str, str, str]
    radii: Radii | None = None


@dataclass(frozen=True, slots=True)
class DrawText:
    """Draw ``text`` with baseline start at ``origin``.

    ``letter_spacing`` is added to the advance after each cluster (a base
    character with its combining marks), as PDF's ``Tc`` operator does.
    """

    origin: Point
    text: str
    font: FontSpec
    color: RGBA
    letter_spacing: float = 0.0


@dataclass(frozen=True, slots=True)
class DrawLine:
    """Draw a line segment from ``start`` to ``end``."""

    start: Point
    end: Point
    thickness: float
    color: RGBA
    style: str = "solid"


@dataclass(frozen=True, slots=True)
class DrawImage:
    """Draw ``image`` into ``rect`` (optionally cropping ``source_rect``).

    With ``radii`` the image is also clipped to the rounded rectangle
    ``clip_rect`` (``rect`` itself when ``clip_rect`` is ``None``).
    """

    rect: Rect
    image: Image
    source_rect: Rect | None = None
    clip_rect: Rect | None = None
    radii: Radii | None = None


@dataclass(frozen=True, slots=True)
class DrawTiledImage:
    """Draw ``image`` as a tiled background layer inside ``clip_rect`` (or canvas).

    ``radii`` rounds the corners of ``clip_rect``.
    """

    image: Image
    clip_rect: Rect | None
    origin: Point
    tile_size: Size
    spacing: Size = _ZERO_SIZE
    repeat_x: bool = True
    repeat_y: bool = True
    radii: Radii | None = None


@dataclass(frozen=True, slots=True)
class DrawPath:
    """Fill ``path`` (or stroke it, if ``stroke`` is given) with ``color``.

    ``transform`` maps the path's coordinates to page coordinates. ``fill_rule``
    is ``"nonzero"`` or ``"evenodd"`` and is ignored for a stroke. A stroke
    is computed in the path's own space, so a non-uniform ``transform``
    stretches it, and it stays a stroke here so that a PDF writer can write it
    as one.
    """

    path: Path
    transform: Transform
    color: RGBA
    fill_rule: str = "nonzero"
    stroke: Stroke | None = None

    def __post_init__(self) -> None:
        if self.fill_rule not in ("nonzero", "evenodd"):
            raise ValueError(
                f"fill_rule must be 'nonzero' or 'evenodd', got {self.fill_rule!r}"
            )


@dataclass(frozen=True, slots=True)
class PushClip:
    """Push an axis-aligned clip rectangle onto the clip stack."""

    rect: Rect


@dataclass(frozen=True, slots=True)
class PopClip:
    """Pop the top clip rectangle from the clip stack."""


DisplayCommand: TypeAlias = (
    FillCanvas
    | FillRect
    | DrawBorder
    | DrawText
    | DrawLine
    | DrawImage
    | DrawTiledImage
    | DrawPath
    | PushClip
    | PopClip
)


def _dump_command(cmd: DisplayCommand) -> str:
    if isinstance(cmd, FillCanvas):
        return f"FillCanvas {_fmt_color(cmd.color)}"
    if isinstance(cmd, FillRect):
        return (
            f"FillRect {_fmt_rect(cmd.rect)} {_fmt_color(cmd.color)}"
            f"{_fmt_radii(cmd.radii)}"
        )
    if isinstance(cmd, DrawBorder):
        w = cmd.widths
        widths_s = (
            f"({_fmt_num(w.top)}, {_fmt_num(w.right)}, "
            f"{_fmt_num(w.bottom)}, {_fmt_num(w.left)})"
        )
        colors_s = "(" + ", ".join(_fmt_color(c) for c in cmd.colors) + ")"
        styles_s = "(" + ", ".join(cmd.styles) + ")"
        return (
            f"DrawBorder {_fmt_rect(cmd.rect)} widths={widths_s} colors={colors_s} "
            f"styles={styles_s}{_fmt_radii(cmd.radii)}"
        )
    if isinstance(cmd, DrawText):
        return (
            f"DrawText ({_fmt_num(cmd.origin.x)}, {_fmt_num(cmd.origin.y)}) "
            f"{cmd.text!r} font=({cmd.font.key}, {_fmt_num(cmd.font.size)}, "
            f"w={cmd.font.weight}, {cmd.font.style}) {_fmt_color(cmd.color)}"
        )
    if isinstance(cmd, DrawLine):
        return (
            f"DrawLine ({_fmt_num(cmd.start.x)}, {_fmt_num(cmd.start.y)})->"
            f"({_fmt_num(cmd.end.x)}, {_fmt_num(cmd.end.y)}) "
            f"thickness={_fmt_num(cmd.thickness)} {cmd.style} {_fmt_color(cmd.color)}"
        )
    if isinstance(cmd, DrawImage):
        base = f"DrawImage {_fmt_rect(cmd.rect)} {cmd.image.width}x{cmd.image.height}"
        if cmd.source_rect is not None:
            base = f"{base} src={_fmt_rect(cmd.source_rect)}"
        if cmd.clip_rect is not None:
            base = f"{base} clip={_fmt_rect(cmd.clip_rect)}"
        return base + _fmt_radii(cmd.radii)
    if isinstance(cmd, DrawTiledImage):
        clip_s = "canvas" if cmd.clip_rect is None else _fmt_rect(cmd.clip_rect)
        return (
            f"DrawTiledImage {cmd.image.width}x{cmd.image.height} clip={clip_s} "
            f"origin=({_fmt_num(cmd.origin.x)}, {_fmt_num(cmd.origin.y)}) "
            f"tile=({_fmt_num(cmd.tile_size.width)}, {_fmt_num(cmd.tile_size.height)}) "
            f"spacing=({_fmt_num(cmd.spacing.width)}, {_fmt_num(cmd.spacing.height)}) "
            f"repeat=({cmd.repeat_x}, {cmd.repeat_y}){_fmt_radii(cmd.radii)}"
        )
    if isinstance(cmd, DrawPath):
        return _dump_path(cmd)
    if isinstance(cmd, PushClip):
        return f"PushClip {_fmt_rect(cmd.rect)}"
    if isinstance(cmd, PopClip):
        return "PopClip"
    raise TypeError(f"unknown display list command {type(cmd).__name__}")


_DUMP_SEGMENTS = 8


def _dump_path(cmd: DrawPath) -> str:
    segments = []
    for i, (letter, nums) in enumerate(cmd.path.segments()):
        if i == _DUMP_SEGMENTS:
            break
        segments.append(" ".join([letter, *(_fmt_num(v) for v in nums)]))
    total = len(cmd.path)
    more = f" ...+{total - _DUMP_SEGMENTS}" if total > _DUMP_SEGMENTS else ""
    t = cmd.transform
    matrix = ", ".join(_fmt_num(v) for v in (t.a, t.b, t.c, t.d, t.e, t.f))
    s = cmd.stroke
    if s is None:
        how = f"fill={cmd.fill_rule}"
    else:
        dash = ""
        if s.dashes:
            dash = f" dash=[{', '.join(_fmt_num(v) for v in s.dashes[:8])}{', ...' if len(s.dashes) > 8 else ''}]"
            dash += f" offset={_fmt_num(s.dash_offset)}"
        how = (
            f"stroke(width={_fmt_num(s.width)} join={s.join} cap={s.cap} "
            f"miter={_fmt_num(s.miter_limit)}{dash})"
        )
    return (
        f"DrawPath [{'; '.join(segments)}{more}] ({total} segments) "
        f"matrix=({matrix}) {how} {_fmt_color(cmd.color)}"
    )


class DisplayList(Sequence[DisplayCommand]):
    """Immutable, flat sequence of :data:`DisplayCommand`s in paint order."""

    __slots__ = ("_commands",)

    def __init__(self, commands: Sequence[DisplayCommand] = ()) -> None:
        self._commands: tuple[DisplayCommand, ...] = tuple(commands)

    def __iter__(self) -> Iterator[DisplayCommand]:
        return iter(self._commands)

    def __len__(self) -> int:
        return len(self._commands)

    def __getitem__(self, index: int | slice) -> Any:  # type: ignore[override]
        return self._commands[index]

    def __eq__(self, other: object) -> bool:
        if isinstance(other, DisplayList):
            return self._commands == other._commands
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self._commands)

    def __repr__(self) -> str:
        return f"DisplayList({len(self._commands)} commands)"

    def dump(self) -> str:
        """Return a deterministic, one-command-per-line text dump."""
        return "\n".join(_dump_command(cmd) for cmd in self._commands)
