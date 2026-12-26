"""A display list drawn at a page scale: device pixels per CSS pixel.

:func:`scale_commands` maps every command by one uniform scale, so that the
backend draws it at its final size: boxes, images and gradients are computed
there, and text is rasterized there. Nothing is resampled (scroll 1, ADR 0045).
This is not a CSS transform: those keep the rules of
:mod:`~fastenough.renderer.backends._transform`, and are conjugated here, so
their contents are drawn at the device size too.

The scroll position is not part of it: it is the integer offset the result is
drawn with, so one scaled list serves every position.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace

from ..display_list import (
    DrawLine,
    DrawText,
    DrawTextClip,
    FillCanvas,
    FontSpec,
    PushTransform,
    TextShadow,
)
from ..fonts.bitmap import font_key, parse_font_key
from ..geometry import Point
from ..vector.transform import Transform
from ._transform import _Map, _near

__all__ = ["scale_commands"]

#: The bundled Spleen sizes that all have the same glyphs, largest first.
_BITMAP_SIZES = (64, 32, 24, 16)


def _font(font: FontSpec, scale: float) -> FontSpec:
    size = _near(font.size * scale)
    if not font.key.startswith("spleen-"):
        return replace(font, size=size)
    bundled, times = parse_font_key(font.key)
    # A bundled size that is the device size is drawn as it was designed.
    # Spleen's cells are all 1:2, so its advances are the layout's, scaled.
    device = bundled * times * scale
    for height in _BITMAP_SIZES:
        count = device / height
        if count >= 1.0 and count == int(count):
            return replace(font, size=size, key=font_key(height, int(count)))
    # Otherwise each pixel of the glyph covers ``scale`` device pixels.
    return replace(font, size=size, zoom=scale)


class _Scale(_Map):
    __slots__ = ()

    def shadows(self, shadows: tuple[TextShadow, ...]) -> tuple[TextShadow, ...]:
        return tuple(
            replace(
                s,
                offset=Point(_near(s.offset.x * self.sx), _near(s.offset.y * self.sx)),
                blur=_near(s.blur * self.sx),
            )
            for s in shadows
        )

    def command(self, cmd):
        kind = type(cmd)
        if kind is DrawText:
            return replace(
                cmd,
                origin=self.point(cmd.origin),
                font=_font(cmd.font, self.sx),
                letter_spacing=_near(cmd.letter_spacing * self.sx),
                shadows=self.shadows(cmd.shadows),
            )
        if kind is DrawLine:
            return replace(
                cmd,
                start=self.point(cmd.start),
                end=self.point(cmd.end),
                thickness=_near(cmd.thickness * self.sx),
                shadows=self.shadows(cmd.shadows),
            )
        if kind is DrawTextClip:
            return DrawTextClip(
                tuple(map(self.command, cmd.content)),
                tuple(map(self.command, cmd.mask)),
            )
        if kind is FillCanvas:
            return cmd
        if kind is PushTransform:
            m = cmd.matrix
            e, f = m.e * self.sx, m.f * self.sx
            if m.a == 1.0 and m.d == 1.0 and m.b == 0.0 and m.c == 0.0:
                # A move stays one of whole device pixels, or all inside it
                # would be resampled.
                e, f = float(round(_near(e))), float(round(_near(f)))
            return PushTransform(Transform(m.a, m.b, m.c, m.d, _near(e), _near(f)))
        return self.apply(cmd)


def scale_commands(
    commands: Iterable, scale: float, tick: Callable[[], object] | None = None
) -> list:
    """``commands``, in page CSS pixels, in device pixels."""
    mapping = _Scale(Transform.scale(scale))
    if tick is None:
        return [mapping.command(cmd) for cmd in commands]
    scaled = []
    for cmd in commands:
        tick()
        scaled.append(mapping.command(cmd))
    return scaled
