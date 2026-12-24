"""``TrueTypeFont``, ``VectorFont`` protocol, and font key lookup (step 6g, ADR 0028)."""

from __future__ import annotations

import hashlib
import struct
import threading
from collections import OrderedDict
from collections.abc import Callable
from typing import Protocol, runtime_checkable
from weakref import WeakValueDictionary

from fastenough.renderer.vector.path import Path
from fastenough.utils.progress import ProgressEvent, _reporter

from ._cff import CffOutlines
from ._cmap import CmapSubtable, parse_cmap
from ._glyf import (
    contours_to_path,
    glyph_bounds_from_coords,
    glyph_header_bounds,
    read_glyph_contours,
)
from ._tables import (
    FontError,
    parse_head,
    parse_hhea,
    parse_kern,
    parse_maxp,
    parse_name,
    parse_os2,
    parse_post,
    read_sfnt_tables,
    validate_hmtx,
    validate_loca,
)
from ._woff import decode_woff

_HMTX_METRIC = struct.Struct(">Hh")
_I16 = struct.Struct(">h")
_GLYPH_CACHE_CAP = 4096
# Numbers kept in cached outlines. Subroutines and composites let a small file
# make every glyph huge, so the entry count alone does not bound memory.
_PATH_CACHE_COORDS = 2_000_000
_RECENT_FONT_CAP = 64

_FONT_LOCK = threading.Lock()
_WEAK_FONTS: WeakValueDictionary[str, VectorFont] = WeakValueDictionary()
_RECENT_FONTS: OrderedDict[str, VectorFont] = OrderedDict()


@runtime_checkable
class VectorFont(Protocol):
    """Protocol for glyph outline fonts used by :class:`TrueTypeMeasurer` and
    :class:`RasterBackend` (ADR 0028).

    A user replacing the built-in TrueType parser implements this protocol and
    passes the font to :class:`TrueTypeMeasurer` (and optionally
    ``RasterBackend(..., fonts=...)``).
    """

    @property
    def key(self) -> str: ...

    @property
    def units_per_em(self) -> int: ...

    @property
    def ascender(self) -> int: ...

    @property
    def descender(self) -> int: ...

    @property
    def line_gap(self) -> int: ...

    @property
    def x_height(self) -> int | None: ...

    @property
    def underline_position(self) -> int: ...

    @property
    def underline_thickness(self) -> int: ...

    @property
    def has_kerning(self) -> bool: ...

    def glyph_id(self, codepoint: int) -> int: ...

    def advance_width(self, glyph_id: int) -> int: ...

    def left_side_bearing(self, glyph_id: int) -> int: ...

    def kerning(self, left_glyph: int, right_glyph: int) -> int: ...

    def glyph_path(self, glyph_id: int) -> Path: ...

    def glyph_bounds(
        self, glyph_id: int
    ) -> tuple[float, float, float, float] | None: ...


def register_font(font: VectorFont) -> None:
    """Register ``font`` under ``font.key`` for :class:`DrawText` lookup."""
    key = font.key
    with _FONT_LOCK:
        try:
            _WEAK_FONTS[key] = font
        except TypeError:
            pass
        _RECENT_FONTS.pop(key, None)
        _RECENT_FONTS[key] = font
        while len(_RECENT_FONTS) > _RECENT_FONT_CAP:
            _RECENT_FONTS.popitem(last=False)


def lookup_font(key: str) -> VectorFont | None:
    """Look up a registered :class:`VectorFont` by its ``FontSpec.key``."""
    with _FONT_LOCK:
        font = _RECENT_FONTS.get(key)
        if font is not None:
            _RECENT_FONTS.move_to_end(key)
            return font
        return _WEAK_FONTS.get(key)


class TrueTypeFont:
    """A parsed OpenType font face (step 6g, ADR 0028; CFF since ADR 0037).

    Outlines come from ``glyf`` or, for CFF fonts, from the ``CFF `` table;
    everything else is read the same way for both.


    Glyph outlines and horizontal metrics are decoded lazily on demand and
    cached per glyph ID so opening a font does not parse every glyph.
    """

    def __init__(
        self,
        *,
        key: str,
        units_per_em: int,
        num_glyphs: int,
        num_hmetrics: int,
        hmtx: bytes,
        cmap: CmapSubtable,
        kern_pairs: dict[int, int],
        hhea_ascender: int,
        hhea_descender: int,
        hhea_line_gap: int,
        typo_ascender: int | None,
        typo_descender: int | None,
        typo_line_gap: int | None,
        use_typo_metrics: bool,
        win_ascent: int | None,
        win_descent: int | None,
        x_height: int | None,
        cap_height: int | None,
        weight: int,
        width: int,
        family: str,
        subfamily: str,
        italic_angle: float,
        underline_position: int,
        underline_thickness: int,
        is_fixed_pitch: bool,
        index_to_loc_format: int = 0,
        loca: bytes = b"",
        glyf: bytes = b"",
        cff: CffOutlines | None = None,
    ) -> None:
        self._key = key
        self._units_per_em = units_per_em
        self.num_glyphs = num_glyphs
        self._index_to_loc_format = index_to_loc_format
        self._num_hmetrics = num_hmetrics
        self._hmtx = hmtx
        self._loca = loca
        self._glyf = glyf
        self._cff = cff
        self._cmap = cmap
        self._kern_pairs = kern_pairs

        self.hhea_ascender = hhea_ascender
        self.hhea_descender = hhea_descender
        self.hhea_line_gap = hhea_line_gap
        self.typo_ascender = typo_ascender
        self.typo_descender = typo_descender
        self.typo_line_gap = typo_line_gap
        self.use_typo_metrics = use_typo_metrics
        self.win_ascent = win_ascent
        self.win_descent = win_descent
        self._x_height = x_height
        self.cap_height = cap_height
        self.weight = weight
        self.width = width
        self.family = family
        self.subfamily = subfamily
        self.italic_angle = italic_angle
        self._underline_position = underline_position
        self._underline_thickness = underline_thickness
        self.is_fixed_pitch = is_fixed_pitch

        if (
            use_typo_metrics
            and typo_ascender is not None
            and typo_descender is not None
            and typo_line_gap is not None
        ):
            self._ascender = typo_ascender
            self._descender = typo_descender
            self._line_gap = typo_line_gap
        else:
            self._ascender = hhea_ascender
            self._descender = hhea_descender
            self._line_gap = hhea_line_gap

        self._last_adv = _HMTX_METRIC.unpack_from(hmtx, (num_hmetrics - 1) * 4)[0]
        self._cmap_cache: dict[int, int] = {}
        self._adv_cache: dict[int, int] = {}
        self._path_cache: dict[
            int, tuple[Path, tuple[float, float, float, float] | None]
        ] = {}
        self._cached_coords = 0
        self._ascii_gids: list[int] | None = None
        self._ascii_advs: list[int] | None = None

    @classmethod
    def from_bytes(
        cls,
        data: bytes | bytearray | memoryview,
        index: int = 0,
        *,
        progress: Callable[[ProgressEvent], object] | None = None,
    ) -> TrueTypeFont:
        """Parse an OpenType font (or face ``index`` from a ``ttcf`` collection)."""
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise FontError(f"font data must be bytes-like, got {type(data).__name__}")
        raw = bytes(data)
        reporter = _reporter(progress)
        work = None if reporter is None else reporter.start("parse-font", None)
        try:
            if raw.startswith(b"wOFF"):
                raw = decode_woff(raw, work=work)
            elif raw.startswith(b"wOF2"):
                raise FontError("WOFF2 fonts are not supported")
            tables = read_sfnt_tables(raw, index=index, work=work)
            head = parse_head(tables["head"])
            is_cff = "glyf" not in tables
            num_glyphs = parse_maxp(tables["maxp"], cff=is_cff)
            hhea = parse_hhea(tables["hhea"], num_glyphs)
            validate_hmtx(tables["hmtx"], num_glyphs, hhea.number_of_h_metrics)
            cff = None
            if is_cff:
                cff = CffOutlines(
                    tables["CFF "], num_glyphs, head.units_per_em, work=work
                )
            else:
                validate_loca(tables["loca"], num_glyphs, head.index_to_loc_format)
            cmap = parse_cmap(tables["cmap"], num_glyphs, work=work)

            os2 = parse_os2(tables["OS/2"]) if "OS/2" in tables else None
            post = parse_post(tables["post"]) if "post" in tables else None
            names = parse_name(tables["name"], work=work) if "name" in tables else None
            kern_pairs = (
                parse_kern(tables["kern"], work=work) if "kern" in tables else {}
            )

            x_height = os2.x_height if os2 is not None else None
            if x_height is not None and x_height <= 0:
                x_height = None
            if x_height is None:
                x_gid = cmap.lookup(ord("x"))
                if x_gid != 0 and cff is not None:
                    box = glyph_bounds_from_coords(cff.glyph_path(x_gid).coords)
                    if box is not None and box[3] > 0:
                        x_height = round(box[3])
                elif x_gid != 0:
                    bounds = glyph_header_bounds(
                        tables["glyf"],
                        tables["loca"],
                        head.index_to_loc_format,
                        num_glyphs,
                        x_gid,
                    )
                    if bounds is not None and bounds[3] > 0:
                        x_height = bounds[3]

            digest = hashlib.sha256(raw).hexdigest()[:16]
            key = f"truetype:{digest}@{index}"

            font = cls(
                key=key,
                units_per_em=head.units_per_em,
                num_glyphs=num_glyphs,
                index_to_loc_format=head.index_to_loc_format,
                num_hmetrics=hhea.number_of_h_metrics,
                hmtx=tables["hmtx"],
                loca=tables.get("loca", b""),
                glyf=tables.get("glyf", b""),
                cff=cff,
                cmap=cmap,
                kern_pairs=kern_pairs,
                hhea_ascender=hhea.ascender,
                hhea_descender=hhea.descender,
                hhea_line_gap=hhea.line_gap,
                typo_ascender=os2.typo_ascender if os2 is not None else None,
                typo_descender=os2.typo_descender if os2 is not None else None,
                typo_line_gap=os2.typo_line_gap if os2 is not None else None,
                use_typo_metrics=os2.use_typo_metrics if os2 is not None else False,
                win_ascent=os2.win_ascent if os2 is not None else None,
                win_descent=os2.win_descent if os2 is not None else None,
                x_height=x_height,
                cap_height=os2.cap_height if os2 is not None else None,
                weight=os2.weight_class if os2 is not None else 400,
                width=os2.width_class if os2 is not None else 5,
                family=names.family if names is not None else "",
                subfamily=names.subfamily if names is not None else "",
                italic_angle=post.italic_angle if post is not None else 0.0,
                underline_position=post.underline_position if post is not None else 0,
                underline_thickness=post.underline_thickness if post is not None else 0,
                is_fixed_pitch=post.is_fixed_pitch if post is not None else False,
            )
            register_font(font)
            if work is not None:
                work.end()
            return font
        except Exception as exc:
            if work is not None:
                work.end(exc)
            raise
        except BaseException as exc:
            if reporter is not None:
                reporter._abort(exc)
            raise

    @property
    def key(self) -> str:
        """Unique key used in :class:`FontSpec.key`."""
        return self._key

    @property
    def units_per_em(self) -> int:
        return self._units_per_em

    @property
    def ascender(self) -> int:
        return self._ascender

    @property
    def descender(self) -> int:
        return self._descender

    @property
    def line_gap(self) -> int:
        return self._line_gap

    @property
    def x_height(self) -> int | None:
        return self._x_height

    @property
    def underline_position(self) -> int:
        return self._underline_position

    @property
    def underline_thickness(self) -> int:
        return self._underline_thickness

    @property
    def has_kerning(self) -> bool:
        return bool(self._kern_pairs)

    def _ensure_ascii(self) -> tuple[list[int], list[int]]:
        if self._ascii_gids is None:
            gids = [self._cmap.lookup(cp) for cp in range(128)]
            advs = [self.advance_width(gid) for gid in gids]
            self._ascii_gids = gids
            self._ascii_advs = advs
        assert self._ascii_advs is not None
        return self._ascii_gids, self._ascii_advs

    def glyph_id(self, codepoint: int) -> int:
        """Map a Unicode code point to a glyph ID (0 for missing ``.notdef``)."""
        if 0 <= codepoint < 128 and self._ascii_gids is not None:
            return self._ascii_gids[codepoint]
        cached = self._cmap_cache.get(codepoint)
        if cached is not None:
            return cached
        gid = self._cmap.lookup(codepoint)
        if len(self._cmap_cache) < _GLYPH_CACHE_CAP:
            self._cmap_cache[codepoint] = gid
        return gid

    def advance_width(self, glyph_id: int) -> int:
        """Return the advance width of ``glyph_id`` in font units."""
        if glyph_id < 0 or glyph_id >= self.num_glyphs:
            raise FontError(
                f"glyph id {glyph_id} out of range (numGlyphs={self.num_glyphs})"
            )
        cached = self._adv_cache.get(glyph_id)
        if cached is not None:
            return cached
        if glyph_id < self._num_hmetrics:
            adv = _HMTX_METRIC.unpack_from(self._hmtx, glyph_id * 4)[0]
        else:
            adv = self._last_adv
        if len(self._adv_cache) < _GLYPH_CACHE_CAP:
            self._adv_cache[glyph_id] = adv
        return adv

    def left_side_bearing(self, glyph_id: int) -> int:
        """Return the left side bearing of ``glyph_id`` in font units."""
        if glyph_id < 0 or glyph_id >= self.num_glyphs:
            raise FontError(
                f"glyph id {glyph_id} out of range (numGlyphs={self.num_glyphs})"
            )
        if glyph_id < self._num_hmetrics:
            return _HMTX_METRIC.unpack_from(self._hmtx, glyph_id * 4)[1]
        off = self._num_hmetrics * 4 + (glyph_id - self._num_hmetrics) * 2
        return _I16.unpack_from(self._hmtx, off)[0]

    def kerning(self, left_glyph: int, right_glyph: int) -> int:
        """Return horizontal ``kern`` format 0 adjustment in font units."""
        if not self._kern_pairs:
            return 0
        return self._kern_pairs.get((left_glyph << 16) | right_glyph, 0)

    def _glyph_contours(
        self, glyph_id: int
    ) -> tuple[list[tuple[float, float]], list[int], list[bool]]:
        return read_glyph_contours(
            self._glyf,
            self._loca,
            self._index_to_loc_format,
            self.num_glyphs,
            glyph_id,
        )

    def _glyph_entry(
        self, glyph_id: int
    ) -> tuple[Path, tuple[float, float, float, float] | None]:
        cached = self._path_cache.get(glyph_id)
        if cached is not None:
            return cached
        if self._cff is not None:
            path = self._cff.glyph_path(glyph_id)
        else:
            path = contours_to_path(*self._glyph_contours(glyph_id))
        bounds = glyph_bounds_from_coords(path.coords)
        entry = (path, bounds)
        size = self._cached_coords + len(path.coords)
        if len(self._path_cache) < _GLYPH_CACHE_CAP and size <= _PATH_CACHE_COORDS:
            self._path_cache[glyph_id] = entry
            self._cached_coords = size
        return entry

    def glyph_path(self, glyph_id: int) -> Path:
        """Return the outline of ``glyph_id`` as a :class:`Path` in font units."""
        return self._glyph_entry(glyph_id)[0]

    def glyph_bounds(self, glyph_id: int) -> tuple[float, float, float, float] | None:
        """Return ``(min_x, min_y, max_x, max_y)`` of ``glyph_id`` in font units, or ``None``."""
        return self._glyph_entry(glyph_id)[1]


def parse_truetype(
    data: bytes | bytearray | memoryview,
    index: int = 0,
    *,
    progress: Callable[[ProgressEvent], object] | None = None,
) -> TrueTypeFont:
    """Parse OpenType font bytes into a :class:`TrueTypeFont`."""
    return TrueTypeFont.from_bytes(data, index=index, progress=progress)
