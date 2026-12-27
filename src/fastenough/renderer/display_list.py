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
- :class:`DrawGradient`: a gradient used as a background image, with the same
  tiling fields as :class:`DrawTiledImage`; the :class:`Gradient` keeps its
  kind, geometry and resolved stops, so a PDF writer can write a shading.
- :class:`DrawShadow`: one ``box-shadow`` of one box (the backend blurs it).
- :class:`DrawTextClip`: commands painted only inside glyphs
  (``background-clip: text``).
- :class:`DrawText` and :class:`DrawLine` carry their ``text-shadow``s.
- :class:`DrawPath`: a path filled, or stroked when it carries a
  :class:`~fastenough.renderer.vector.Stroke` (step 6d); an SVG shape with both
  is two commands.
- :class:`PushClip` / :class:`PopClip`: clip rectangle stack, with optional
  corner ``radii``.
- :class:`PushMask` / :class:`PopMask`: a group whose alpha is multiplied by
  CSS mask layers (:class:`MaskLayer`).
- :class:`PushGroup` / :class:`PopGroup`: a transparency group with an opacity
  (step 6d-2c, ADR 0025).

Colors are ``(r, g, b, a)`` integer tuples in ``0..255`` with straight
(non-premultiplied) alpha. :meth:`DisplayList.dump` produces a deterministic
line-oriented text representation for golden tests.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypeAlias

from fastenough.css import values

from ._scrolling import Anchor
from .geometry import Edges, Point, Radii, Rect, Size
from .images import Image
from .vector import Path, Stroke, Transform

if TYPE_CHECKING:
    from .svg._document import SvgImage

RGBA: TypeAlias = tuple[int, int, int, int]

__all__ = [
    "RGBA",
    "DisplayCommand",
    "DisplayList",
    "DrawBorder",
    "DrawGradient",
    "DrawImage",
    "DrawLine",
    "DrawPath",
    "DrawShadow",
    "DrawText",
    "DrawTextClip",
    "DrawTiledImage",
    "FillCanvas",
    "FillRect",
    "FontSpec",
    "Gradient",
    "GradientStop",
    "MaskLayer",
    "PathGradient",
    "PopClip",
    "PopGroup",
    "PopMask",
    "PopPathClip",
    "PopScrolling",
    "PopTransform",
    "PushClip",
    "PushGroup",
    "PushMask",
    "PushPathClip",
    "PushScrolling",
    "PushTransform",
    "TextShadow",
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
    if float(v).is_integer():  # int.is_integer needs Python 3.12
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
    synthetic_oblique: float = 0.0
    synthetic_bold: bool = False
    #: Device pixels per pixel of the bitmap font named by ``key``, for a page
    #: scale that no bundled size matches. Outline fonts ignore it: they are
    #: drawn at ``size``.
    zoom: float = 1.0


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
class TextShadow:
    """One ``text-shadow``: offset, blur radius (the Gaussian's standard
    deviation is half of it) and colour."""

    offset: Point
    blur: float
    color: RGBA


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
    shadows: tuple[TextShadow, ...] = ()


@dataclass(frozen=True, slots=True)
class DrawLine:
    """Draw a line segment from ``start`` to ``end``."""

    start: Point
    end: Point
    thickness: float
    color: RGBA
    style: str = "solid"
    shadows: tuple[TextShadow, ...] = ()


@dataclass(frozen=True, slots=True)
class DrawImage:
    """Draw ``image`` into ``rect`` (optionally cropping ``source_rect``).

    With ``radii`` the image is also clipped to the rounded rectangle
    ``clip_rect`` (``rect`` itself when ``clip_rect`` is ``None``).
    """

    rect: Rect
    image: Image | SvgImage
    source_rect: Rect | None = None
    clip_rect: Rect | None = None
    radii: Radii | None = None


@dataclass(frozen=True, slots=True)
class DrawTiledImage:
    """Draw ``image`` as a tiled background layer inside ``clip_rect`` (or canvas).

    ``radii`` rounds the corners of ``clip_rect``.
    """

    image: Image | SvgImage
    clip_rect: Rect | None
    origin: Point
    tile_size: Size
    spacing: Size = _ZERO_SIZE
    repeat_x: bool = True
    repeat_y: bool = True
    radii: Radii | None = None


@dataclass(frozen=True, slots=True)
class GradientStop:
    """A colour stop of a :class:`Gradient`.

    ``offset`` is a fraction of the gradient line (a fraction of a full turn
    for a conic gradient) and may lie outside 0 to 1. ``channels`` are the
    colour's three channels in the gradient's space, in the units of
    :class:`fastenough.css.values.ColorFunction`, ``None`` for a missing one,
    and are not premultiplied. A transition hint is already cut into the
    stops (``_gradient_geometry._hint_stops``), so a PDF writer needs no
    separate rule for it.
    """

    offset: float
    channels: tuple[float | None, float | None, float | None]
    alpha: float | None


@dataclass(frozen=True, slots=True)
class Gradient:
    """A resolved gradient, in the coordinates of its tile (CSS pixels).

    ``geometry`` is ``(x0, y0, x1, y1)``, the ends of the gradient line, for
    ``kind="linear"``; ``(cx, cy, rx, ry)``, the centre and the radii of the
    ending shape, for ``"radial"`` (offsets measure along the ray, so 1 is on
    the ending shape); and ``(cx, cy, degrees)``, the centre and the start
    angle clockwise from the top, for ``"conic"``. ``stops`` is not empty and
    its offsets do not decrease. Colours are interpolated premultiplied in
    ``space`` (``"srgb"``, ``"oklab"`` ...), hues by ``hue``. A single stop is
    a solid colour, which is also how degenerate gradients are resolved.
    """

    kind: str
    geometry: tuple[float, ...]
    stops: tuple[GradientStop, ...]
    space: str = "srgb"
    hue: str = "shorter"
    repeating: bool = False


@dataclass(frozen=True, slots=True)
class DrawGradient:
    """Draw ``gradient`` as a tiled background layer; see :class:`DrawTiledImage`."""

    gradient: Gradient
    clip_rect: Rect | None
    origin: Point
    tile_size: Size
    spacing: Size = _ZERO_SIZE
    repeat_x: bool = True
    repeat_y: bool = True
    radii: Radii | None = None


@dataclass(frozen=True, slots=True)
class DrawShadow:
    """One box shadow (CSS Backgrounds 3 §6).

    For an outer shadow ``rect`` and ``radii`` are the border box, and nothing
    is drawn inside it. For an ``inset`` one they are the padding box, and
    nothing is drawn outside it. ``spread`` grows the shadow's shape (shrinks
    the hole of an inset one) and ``blur`` is twice the standard deviation of
    the Gaussian.
    """

    rect: Rect
    offset: Point
    blur: float
    spread: float
    color: RGBA
    inset: bool = False
    radii: Radii | None = None


@dataclass(frozen=True, slots=True)
class DrawTextClip:
    """Paint ``content`` only where the glyphs and lines of ``mask`` are.

    ``background-clip: text``. The colours of ``mask`` do not matter; its
    commands cover what they would cover when drawn opaque.
    """

    content: tuple[FillRect | DrawTiledImage | DrawGradient, ...]
    mask: tuple[DrawText | DrawLine, ...]


@dataclass(frozen=True, slots=True)
class PathGradient:
    """A linear or radial gradient painting a :class:`DrawPath`.

    ``kind`` is ``"linear"`` (``geometry = (x1, y1, x2, y2)``) or
    ``"radial"`` (``geometry = (cx, cy, r, fx, fy, fr)``) in the
    gradient's coordinate space. ``transform`` maps gradient coordinates to
    the path's coordinate space (after ``objectBoundingBox`` scaling and
    ``gradientTransform``). ``spread`` is ``"pad"``, ``"reflect"``, or
    ``"repeat"``.
    """

    kind: str
    geometry: tuple[float, ...]
    stops: tuple[GradientStop, ...]
    transform: Transform
    spread: str = "pad"
    space: str = "srgb"
    opacity: float = 1.0


@dataclass(frozen=True, slots=True)
class DrawPath:
    """Fill ``path`` (or stroke it, if ``stroke`` is given) with ``color`` or ``gradient``.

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
    gradient: PathGradient | None = None

    def __post_init__(self) -> None:
        if self.fill_rule not in ("nonzero", "evenodd"):
            raise ValueError(
                f"fill_rule must be 'nonzero' or 'evenodd', got {self.fill_rule!r}"
            )


@dataclass(frozen=True, slots=True)
class PushClip:
    """Push an axis-aligned clip rectangle onto the clip stack.

    ``radii`` rounds its corners, as ``overflow`` does for a box with a
    ``border-radius`` (the padding box with its inner radii, CSS Backgrounds 3
    §5.4); ``None`` is a square clip. A backend clips what is drawn until the
    matching :class:`PopClip` to the rounded shape, so a PDF writer can write
    it as a clipping path.
    """

    rect: Rect
    radii: Radii | None = None


@dataclass(frozen=True, slots=True)
class PopClip:
    """Pop the top clip rectangle from the clip stack."""


@dataclass(frozen=True, slots=True)
class PushPathClip:
    """Push an arbitrary vector clipping path onto the clip stack (step 6i-1).

    ``paths`` is a tuple of ``(path, transform, fill_rule)`` tuples whose union
    forms the clip region. An empty tuple clips everything inside to nothing.
    Everything drawn until the matching :class:`PopPathClip` is masked by the
    anti-aliased coverage of the union.
    """

    paths: tuple[tuple[Path, Transform, str], ...]


@dataclass(frozen=True, slots=True)
class PopPathClip:
    """Pop the innermost :class:`PushPathClip`."""


@dataclass(frozen=True, slots=True)
class PushGroup:
    """Start a transparency group (CSS Color 4 §3.2, ``opacity``).

    Everything drawn until the matching :class:`PopGroup` is drawn as one
    picture and blended with ``opacity`` (0 to 1, exclusive), so that
    overlapping commands inside do not show through each other. Groups nest,
    and a group's alpha multiplies those of the groups around it. A PDF writer
    writes a transparency group with a constant alpha (``ca``) for it.
    """

    opacity: float

    def __post_init__(self) -> None:
        if not 0.0 <= self.opacity <= 1.0:
            raise ValueError(f"opacity must be in 0..1, got {self.opacity!r}")


@dataclass(frozen=True, slots=True)
class PopGroup:
    """End the innermost :class:`PushGroup` and blend it."""


@dataclass(frozen=True, slots=True)
class MaskLayer:
    """One layer of a CSS mask (CSS Masking 1 §5 to §7).

    ``image`` is the layer's tiled image or gradient, placed and clipped as a
    background layer is (its colours only matter for ``luminance``); ``None``
    is transparent black, what a layer with no usable image is. ``mode`` is
    ``"alpha"`` or ``"luminance"`` (luminance times alpha). ``composite``
    combines this layer with the result of the layers below it (``"add"``,
    ``"subtract"``, ``"intersect"`` or ``"exclude"``); the bottom layer's is
    ignored.
    """

    image: DrawTiledImage | DrawGradient | None
    mode: str = "alpha"
    composite: str = "add"


@dataclass(frozen=True, slots=True)
class PushMask:
    """Draw what follows, until the matching :class:`PopMask`, as one group
    whose alpha is multiplied by the mask (ADR 0052). ``layers`` are top
    first, as ``mask-image`` lists them."""

    layers: tuple[MaskLayer, ...]


@dataclass(frozen=True, slots=True)
class PopMask:
    """End the innermost :class:`PushMask`."""


@dataclass(frozen=True, slots=True)
class PushTransform:
    """Draw what follows, until the matching :class:`PopTransform`, through
    ``matrix`` (ADR 0026).

    The commands inside are in the page coordinates the element has without
    its transform; ``matrix`` takes a point of those to where it is drawn, in
    the coordinates of the commands around the pair. Pairs nest, and each
    matrix applies inside the ones around it. The matrix always has an
    inverse.
    """

    matrix: Transform


@dataclass(frozen=True, slots=True)
class PopTransform:
    """End the innermost :class:`PushTransform`."""


@dataclass(frozen=True, slots=True)
class PushScrolling:
    """What follows, until the matching :class:`PopScrolling`, stays in the view
    while the page scrolls, as ``anchor`` says (ADR 0050).

    The commands are where they are at scroll 0. ``Page.paint`` moves them for
    the scroll position and takes the pair out; a backend that is given it
    draws them where they are, as at scroll 0.
    """

    anchor: Anchor


@dataclass(frozen=True, slots=True)
class PopScrolling:
    """End the innermost :class:`PushScrolling`."""


DisplayCommand: TypeAlias = (
    FillCanvas
    | FillRect
    | DrawBorder
    | DrawText
    | DrawLine
    | DrawImage
    | DrawTiledImage
    | DrawGradient
    | DrawShadow
    | DrawTextClip
    | DrawPath
    | PushClip
    | PopClip
    | PushPathClip
    | PopPathClip
    | PushGroup
    | PopGroup
    | PushMask
    | PopMask
    | PushTransform
    | PopTransform
    | PushScrolling
    | PopScrolling
)


def _fmt_image_label(img: Image | SvgImage) -> str:
    if isinstance(img, Image):
        return f"{img.width}x{img.height}"
    n = img.natural
    w = "?" if n.width is None else _fmt_num(n.width)
    h = "?" if n.height is None else _fmt_num(n.height)
    return f"svg({w}x{h})"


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
            f"{' synthetic-oblique=' + _fmt_num(cmd.font.synthetic_oblique) if cmd.font.synthetic_oblique else ''}"
            f"{' synthetic-bold' if cmd.font.synthetic_bold else ''}"
            f"{_fmt_shadows(cmd.shadows)}"
        )
    if isinstance(cmd, DrawLine):
        return (
            f"DrawLine ({_fmt_num(cmd.start.x)}, {_fmt_num(cmd.start.y)})->"
            f"({_fmt_num(cmd.end.x)}, {_fmt_num(cmd.end.y)}) "
            f"thickness={_fmt_num(cmd.thickness)} {cmd.style} {_fmt_color(cmd.color)}"
            f"{_fmt_shadows(cmd.shadows)}"
        )
    if isinstance(cmd, DrawImage):
        base = f"DrawImage {_fmt_rect(cmd.rect)} {_fmt_image_label(cmd.image)}"
        if cmd.source_rect is not None:
            base = f"{base} src={_fmt_rect(cmd.source_rect)}"
        if cmd.clip_rect is not None:
            base = f"{base} clip={_fmt_rect(cmd.clip_rect)}"
        return base + _fmt_radii(cmd.radii)
    if isinstance(cmd, DrawTiledImage):
        clip_s = "canvas" if cmd.clip_rect is None else _fmt_rect(cmd.clip_rect)
        return (
            f"DrawTiledImage {_fmt_image_label(cmd.image)} clip={clip_s} "
            f"origin=({_fmt_num(cmd.origin.x)}, {_fmt_num(cmd.origin.y)}) "
            f"tile=({_fmt_num(cmd.tile_size.width)}, {_fmt_num(cmd.tile_size.height)}) "
            f"spacing=({_fmt_num(cmd.spacing.width)}, {_fmt_num(cmd.spacing.height)}) "
            f"repeat=({cmd.repeat_x}, {cmd.repeat_y}){_fmt_radii(cmd.radii)}"
        )
    if isinstance(cmd, DrawGradient):
        clip_s = "canvas" if cmd.clip_rect is None else _fmt_rect(cmd.clip_rect)
        return (
            f"DrawGradient {_fmt_gradient(cmd.gradient)} clip={clip_s} "
            f"origin=({_fmt_num(cmd.origin.x)}, {_fmt_num(cmd.origin.y)}) "
            f"tile=({_fmt_num(cmd.tile_size.width)}, {_fmt_num(cmd.tile_size.height)}) "
            f"spacing=({_fmt_num(cmd.spacing.width)}, {_fmt_num(cmd.spacing.height)}) "
            f"repeat=({cmd.repeat_x}, {cmd.repeat_y}){_fmt_radii(cmd.radii)}"
        )
    if isinstance(cmd, DrawShadow):
        return (
            f"DrawShadow {_fmt_rect(cmd.rect)} "
            f"offset=({_fmt_num(cmd.offset.x)}, {_fmt_num(cmd.offset.y)}) "
            f"blur={_fmt_num(cmd.blur)} spread={_fmt_num(cmd.spread)} "
            f"{_fmt_color(cmd.color)}{' inset' if cmd.inset else ''}"
            f"{_fmt_radii(cmd.radii)}"
        )
    if isinstance(cmd, DrawTextClip):
        content = "; ".join(_dump_command(c) for c in cmd.content)
        mask = "; ".join(_dump_command(c) for c in cmd.mask)
        return f"DrawTextClip content=[{content}] mask=[{mask}]"
    if isinstance(cmd, DrawPath):
        return _dump_path(cmd)
    if isinstance(cmd, PushClip):
        return f"PushClip {_fmt_rect(cmd.rect)}{_fmt_radii(cmd.radii)}"
    if isinstance(cmd, PopClip):
        return "PopClip"
    if isinstance(cmd, PushPathClip):
        return f"PushPathClip ({len(cmd.paths)} paths)"
    if isinstance(cmd, PopPathClip):
        return "PopPathClip"
    if isinstance(cmd, PushGroup):
        return f"PushGroup opacity={_fmt_num(cmd.opacity)}"
    if isinstance(cmd, PopGroup):
        return "PopGroup"
    if isinstance(cmd, PushMask):
        layers = "; ".join(
            f"{layer.composite} {layer.mode} "
            + ("none" if layer.image is None else _dump_command(layer.image))
            for layer in cmd.layers
        )
        return f"PushMask [{layers}]"
    if isinstance(cmd, PopMask):
        return "PopMask"
    if isinstance(cmd, PushTransform):
        m = cmd.matrix
        numbers = ", ".join(_fmt_num(v) for v in (m.a, m.b, m.c, m.d, m.e, m.f))
        return f"PushTransform matrix({numbers})"
    if isinstance(cmd, PopTransform):
        return "PopTransform"
    if isinstance(cmd, PushScrolling):
        return f"PushScrolling {type(cmd.anchor).__name__}"
    if isinstance(cmd, PopScrolling):
        return "PopScrolling"
    raise TypeError(f"unknown display list command {type(cmd).__name__}")


_DUMP_SEGMENTS = 8
_DUMP_STOPS = 8


def _fmt_shadows(shadows: tuple[TextShadow, ...]) -> str:
    if not shadows:
        return ""
    parts = ", ".join(
        f"({_fmt_num(s.offset.x)}, {_fmt_num(s.offset.y)}) "
        f"{_fmt_num(s.blur)} {_fmt_color(s.color)}"
        for s in shadows
    )
    return f" shadows=[{parts}]"


def _fmt_part(v: float | None) -> str:
    return "none" if v is None else _fmt_num(v)


def _fmt_gradient(g: Gradient) -> str:
    stops = []
    for stop in g.stops[:_DUMP_STOPS]:
        channels = " ".join(_fmt_part(v) for v in stop.channels)
        text = f"{_fmt_num(stop.offset)}: {channels} / {_fmt_part(stop.alpha)}"
        stops.append(text)
    if len(g.stops) > _DUMP_STOPS:
        stops.append(f"...+{len(g.stops) - _DUMP_STOPS}")
    geometry = ", ".join(_fmt_num(v) for v in g.geometry)
    how = f"{g.space} {g.hue}" + (" repeating" if g.repeating else "")
    return f"{g.kind}({geometry}) {how} [{', '.join(stops)}]"


def _fmt_path_gradient(pg: PathGradient) -> str:
    stops = []
    for stop in pg.stops[:_DUMP_STOPS]:
        channels = " ".join(_fmt_part(v) for v in stop.channels)
        text = f"{_fmt_num(stop.offset)}: {channels} / {_fmt_part(stop.alpha)}"
        stops.append(text)
    if len(pg.stops) > _DUMP_STOPS:
        stops.append(f"...+{len(pg.stops) - _DUMP_STOPS}")
    geometry = ", ".join(_fmt_num(v) for v in pg.geometry)
    gt = pg.transform
    gmat = ", ".join(_fmt_num(v) for v in (gt.a, gt.b, gt.c, gt.d, gt.e, gt.f))
    op = "" if pg.opacity >= 1.0 else f" opacity={_fmt_num(pg.opacity)}"
    return (
        f"{pg.kind}({geometry}) {pg.space} {pg.spread} "
        f"gmatrix=({gmat}){op} [{', '.join(stops)}]"
    )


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
    paint = (
        _fmt_color(cmd.color)
        if cmd.gradient is None
        else _fmt_path_gradient(cmd.gradient)
    )
    return (
        f"DrawPath [{'; '.join(segments)}{more}] ({total} segments) "
        f"matrix=({matrix}) {how} {paint}"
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
