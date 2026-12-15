"""Vector paths: paths, transforms, strokes and an anti-aliased filler (step 6d, ADR 0022).

Public names: :class:`Path` and :class:`PathBuilder`, :class:`Transform`,
:class:`Stroke`, :class:`Mask`, and the replaceable part,
:class:`PathRasterizer` with the built-in :class:`BuiltinPathRasterizer`.
"""

from .mask import Mask
from .path import Path, PathBuilder
from .rasterizer import (
    BuiltinPathRasterizer,
    PathRasterizer,
    PathRasterizerError,
    check_mask,
)
from .stroke import Stroke
from .transform import Transform

__all__ = [
    "BuiltinPathRasterizer",
    "Mask",
    "Path",
    "PathBuilder",
    "PathRasterizer",
    "PathRasterizerError",
    "Stroke",
    "Transform",
    "check_mask",
]
