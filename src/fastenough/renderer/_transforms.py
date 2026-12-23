"""The transform of a box (CSS Transforms 1 and 2, step 6d-2c-2).

:func:`box_matrix` follows ``ctm`` of CSS Transforms 2: move by
``transform-origin``, then ``translate``, ``rotate``, ``scale``, the functions
of ``transform`` from left to right, and move back. The ``offset`` properties
are not supported. A flat element shows the two dimensional part of the four
by four matrix, so a 3D function or axis is computed in 3D and then
flattened. There is no perspective: ``perspective()`` does nothing (as it
does alone in Chrome), and ``perspective``, ``transform-style: preserve-3d``
and 3D sorting are not implemented.

Measured on Google Chrome 158.0.8127.107:

- The reference box is the border box; ``content-box`` and ``fill-box`` take
  the content box, ``border-box``, ``stroke-box`` and ``view-box`` the border
  box. A table's is its wrapper box, captions included, a row's or cell's its
  own border box, and an image's or inline-block's its border box.
- Non-replaced inline boxes, columns and column groups are not transformed,
  and ``transform`` on them makes neither a stacking context nor a containing
  block. Any value but ``none`` of ``translate``, ``rotate`` or ``scale`` on
  other boxes makes both, as ``transform`` does.
- A matrix that cannot be inverted paints nothing of the element.
- ``backface-visibility: hidden`` hides a box that a 3D rotation turns away
  (``rotateY(180deg)``), not one that ``scaleX(-1)`` mirrors.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from fastenough.css import values

from .geometry import Rect
from .vector.transform import Transform

__all__ = ["HIDDEN", "box_matrix", "has_transform", "style_matrix"]

#: What :func:`box_matrix` gives for a box that must not be painted.
HIDDEN = Transform(0.0, 0.0, 0.0, 0.0, 0.0, 0.0)

#: Numbers past this cannot place a pixel; a matrix with one paints nothing.
_HUGE = 1e15

_CONTENT_BOXES = frozenset({"content-box", "fill-box"})


def has_transform(style: Mapping[str, Any]) -> bool:
    """Whether ``style`` has a transform: ``transform``, ``translate``,
    ``rotate`` or ``scale`` other than ``none``."""
    return not (
        style["transform"]
        == style["translate"]
        == style["rotate"]
        == style["scale"]
        == "none"
    )


def _length(value: Any, basis: float) -> float:
    if isinstance(value, values.Percentage):
        return value.value * basis / 100.0
    if isinstance(value, values.Calc):
        return float(value.resolve(basis))
    if isinstance(value, values.Length):
        return float(value.value)
    return float(value)


def _number(value: Any) -> float:
    if isinstance(value, values.Percentage):
        return value.value / 100.0
    if isinstance(value, values.Angle):
        return values.angle_to_degrees(value)
    return float(value)


# -- 4 x 4 matrices, as tuples of rows -----------------------------------------

_Matrix = tuple


def _identity() -> list[list[float]]:
    return [[1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]


def _multiply(a: list, b: list) -> list:
    return [
        [sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)
    ]


def _translation(x: float, y: float, z: float = 0.0) -> list:
    m = _identity()
    m[0][3], m[1][3], m[2][3] = x, y, z
    return m


def _scaling(x: float, y: float, z: float = 1.0) -> list:
    m = _identity()
    m[0][0], m[1][1], m[2][2] = x, y, z
    return m


def _rotation(x: float, y: float, z: float, degrees: float) -> list:
    """``rotate3d()``; turns about one axis by quarter turns are exact."""
    norm = math.hypot(x, y, z)
    if not norm or not math.isfinite(norm):
        return _identity()
    x, y, z = x / norm, y / norm, z / norm
    turn = Transform.rotate(degrees)
    c, s = turn.a, turn.b
    t = 1.0 - c
    m = _identity()
    m[0][:3] = [t * x * x + c, t * x * y - s * z, t * x * z + s * y]
    m[1][:3] = [t * x * y + s * z, t * y * y + c, t * y * z - s * x]
    m[2][:3] = [t * x * z - s * y, t * y * z + s * x, t * z * z + c]
    return m


def _affine(t: Transform) -> list:
    m = _identity()
    m[0][0], m[0][1], m[0][3] = t.a, t.c, t.e
    m[1][0], m[1][1], m[1][3] = t.b, t.d, t.f
    return m


def _function(name: str, args: tuple, width: float, height: float) -> list | Transform:
    """One ``<transform-function>``: a :class:`Transform` when it stays in the
    plane, else a 4 x 4 matrix."""
    if name == "translate":
        y = _length(args[1], height) if len(args) > 1 else 0.0
        return Transform.translate(_length(args[0], width), y)
    if name == "translatex":
        return Transform.translate(_length(args[0], width))
    if name == "translatey":
        return Transform.translate(0.0, _length(args[0], height))
    if name == "scale":
        x = _number(args[0])
        return Transform.scale(x, _number(args[1]) if len(args) > 1 else x)
    if name == "scalex":
        return Transform.scale(_number(args[0]), 1.0)
    if name == "scaley":
        return Transform.scale(1.0, _number(args[0]))
    if name in ("rotate", "rotatez"):
        return Transform.rotate(_number(args[0]))
    if name == "skew":
        y = _number(args[1]) if len(args) > 1 else 0.0
        return Transform.skew(_number(args[0]), y)
    if name == "skewx":
        return Transform.skew(_number(args[0]))
    if name == "skewy":
        return Transform.skew(0.0, _number(args[0]))
    if name == "matrix":
        return Transform(*(_number(a) for a in args))
    if name == "matrix3d":
        n = [_number(a) for a in args]  # column by column
        return [[n[j * 4 + i] for j in range(4)] for i in range(4)]
    if name == "translatez":
        return _translation(0.0, 0.0, _length(args[0], 0.0))
    if name == "translate3d":
        return _translation(
            _length(args[0], width), _length(args[1], height), _length(args[2], 0.0)
        )
    if name == "scalez":
        return _scaling(1.0, 1.0, _number(args[0]))
    if name == "scale3d":
        return _scaling(*(_number(a) for a in args))
    if name == "rotatex":
        return _rotation(1.0, 0.0, 0.0, _number(args[0]))
    if name == "rotatey":
        return _rotation(0.0, 1.0, 0.0, _number(args[0]))
    if name == "rotate3d":
        return _rotation(*(_number(a) for a in args))
    return Transform()  # perspective()


def box_matrix(box: Any) -> Transform | None:
    """The transform of a laid out box in page coordinates.

    ``None`` when it moves nothing, :data:`HIDDEN` when nothing of the box is
    to be painted (no inverse, numbers beyond any page, or a back face that
    is hidden). Layout is not changed by it.
    """
    style = box.style
    ref = (
        box.content_box if style["transform-box"] in _CONTENT_BOXES else box.border_box
    )
    return style_matrix(style, ref)


def style_matrix(
    style: Mapping[str, Any],
    ref: Rect,
    *,
    origin_zero: bool = False,
) -> Transform | None:
    """Resolve ``style``'s transform properties against reference box ``ref``."""
    steps = _steps(style, ref)
    if not steps:
        return None
    if origin_zero:
        ox = oy = z = 0.0
    else:
        position, z_val = style["transform-origin"]
        ox = ref.x + _length(position.x, ref.width)
        oy = ref.y + _length(position.y, ref.height)
        z = _length(z_val, 0.0)
    if all(type(step) is Transform for step in steps):
        total = Transform.translate(ox, oy) if (ox or oy) else Transform()
        for step in steps:
            total = total @ step
        if ox or oy:
            total = total @ Transform.translate(-ox, -oy)
    else:
        m = _translation(ox, oy, z) if (ox or oy or z) else _identity()
        for step in steps:
            m = _multiply(m, _affine(step) if type(step) is Transform else step)
        if ox or oy or z:
            m = _multiply(m, _translation(-ox, -oy, -z))
        if style["backface-visibility"] == "hidden" and _turned_away(m):
            return HIDDEN
        total = Transform(m[0][0], m[1][0], m[0][1], m[1][1], m[0][3], m[1][3])
    numbers = (total.a, total.b, total.c, total.d, total.e, total.f)
    if not all(-_HUGE < n < _HUGE for n in numbers) or total.inverse() is None:
        return HIDDEN  # "not n < huge" is also true of nan
    if total == Transform():
        return None
    return total


def _turned_away(m: list) -> bool:
    """Whether the back of the plane faces the viewer."""
    det = sum(
        m[0][i]
        * (
            m[1][(i + 1) % 3] * m[2][(i + 2) % 3]
            - m[1][(i + 2) % 3] * m[2][(i + 1) % 3]
        )
        for i in range(3)
    )
    front = m[0][0] * m[1][1] - m[0][1] * m[1][0]
    return front * det < 0.0


def _steps(style: Mapping[str, Any], ref: Rect) -> list:
    width, height = ref.width, ref.height
    steps: list = []
    translate = style["translate"]
    if translate != "none":
        x, y, z = translate
        x, y, z = _length(x, width), _length(y, height), _length(z, 0.0)
        steps.append(_translation(x, y, z) if z else Transform.translate(x, y))
    rotate = style["rotate"]
    if rotate != "none":
        (ax, ay, az), angle = rotate
        if ax == 0.0 and ay == 0.0 and az:
            steps.append(Transform.rotate(angle if az > 0 else -angle))
        else:
            steps.append(_rotation(ax, ay, az, angle))
    scale = style["scale"]
    if scale != "none":
        steps.append(Transform.scale(scale[0], scale[1]))
    functions = style["transform"]
    if functions != "none":
        steps.extend(_function(f.name, f.arguments, width, height) for f in functions)
    return steps
