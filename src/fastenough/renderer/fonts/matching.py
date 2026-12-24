"""CSS font selection over replaceable sources, independent of layout."""

from __future__ import annotations

import unicodedata
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from fastenough.css.values import (
    FontDescriptorRange,
    FontStyleRange,
    GenericFamily,
    Percentage,
)

from .source import FontFace, FontSource
from .truetype import FontError

__all__ = ["DEFAULT_GENERIC_FAMILIES", "FontMatch", "FontMatcher"]

# Chrome 158 on Linux, measured with canvas; see ADR 0030.
DEFAULT_FALLBACK_FAMILIES = (
    "DejaVu Sans",
    "Noto Sans Devanagari",
    "Noto Sans Bengali",
    "Noto Sans Thai",
    "Noto Sans Ethiopic",
    # CN is Chrome's choice for Han, kana and full-width forms; it lacks some
    # Extension B ideographs (JP) and the Hangul syllables (KR).
    "Source Han Sans CN",
    "Source Han Sans JP",
    "Source Han Sans KR",
    "Noto Color Emoji",
)

# Chrome 158, Linux, en-US: measured against named fonts with canvas widths.
DEFAULT_GENERIC_FAMILIES: dict[str, tuple[str, ...]] = {
    "serif": ("Liberation Serif",),
    "sans-serif": ("Liberation Sans",),
    "monospace": ("Noto Sans Mono",),
    "cursive": ("Liberation Serif",),
    "fantasy": ("Liberation Serif",),
    "system-ui": ("Noto Sans",),
    "ui-serif": ("Liberation Serif",),
    "ui-sans-serif": ("Liberation Serif",),
    "ui-monospace": ("Liberation Serif",),
    "ui-rounded": ("Liberation Serif",),
    "math": ("Liberation Serif",),
    "emoji": ("Noto Color Emoji",),
    "fangsong": ("Liberation Serif",),
}
_CACHE_LIMIT = 4096
_WIDTHS = (0.0, 50.0, 62.5, 75.0, 87.5, 100.0, 112.5, 125.0, 150.0, 200.0)


@dataclass(frozen=True, slots=True)
class FontMatch:
    """Selected face and the synthetic operations needed to render it."""

    face: FontFace
    synthetic_oblique: bool = False
    synthetic_bold: bool = False
    oblique_angle: float = 0.0


def _number(value: object) -> float:
    return float(value.value if isinstance(value, Percentage) else value)  # type: ignore[arg-type]


def _range(value: object, *, width: bool = False) -> tuple[float, float]:
    if isinstance(value, FontDescriptorRange):
        return _number(value.start), _number(value.end)
    if isinstance(value, tuple):
        return _number(value[0]), _number(value[1])
    n = _number(value)
    if width and n.is_integer() and 1 <= n <= 9:
        n = _WIDTHS[int(n)]
    return n, n


def _direction_key(
    span: tuple[float, float], desired: float, low_first: bool
) -> tuple[int, float]:
    low, high = span
    if low <= desired <= high:
        return 0, 0
    if high < desired:
        return (1 if low_first else 2), desired - high
    return (2 if low_first else 1), low - desired


def _weight_key(span: tuple[float, float], desired: float) -> tuple[int, float]:
    low, high = span
    if low <= desired <= high:
        return 0, 0
    if 400 <= desired <= 500:
        if low > desired and low <= 500:
            return 1, low - desired
        if high < desired:
            return 2, desired - high
        return 3, low - 500
    return _direction_key(span, desired, desired < 400)


def _style_range(value: object) -> tuple[str, float, float]:
    if isinstance(value, FontStyleRange):
        return "oblique", value.start, value.end
    if isinstance(value, tuple):
        return "oblique", float(value[0]), float(value[1])
    if value == "italic":
        return "italic", 1.0, 1.0
    if value == "oblique":
        return "oblique", 14.0, 14.0
    return "oblique", 0.0, 0.0


def _style_key(value: object, requested: str, angle: float) -> tuple[int, int, float]:
    kind, low, high = _style_range(value)
    if requested == "normal" or (requested == "oblique" and angle == 0):
        if low <= 0 <= high and kind == "oblique":
            return 0, 0, 0
        if low >= 0:
            return (1 if kind == "oblique" else 2), 0, low
        return (3 if kind == "oblique" else 4), 0, -high
    if requested == "italic":
        if kind == "italic":
            return (0, *_direction_key((low, high), 1.0, False))
        if high > 0:
            return (1, *_direction_key((max(low, 0.000001), high), 11.0, False))
        return 2, 0, -high
    sign = 1 if angle > 0 else -1
    if kind == "italic":
        return 1, 0, 0
    if sign < 0:
        low, high = -high, -low
    desired = abs(angle)
    if high > 0:
        return (0, *_direction_key((max(low, 0.0), high), desired, desired < 11))
    # Normal is preferred to italic for shallow angles.
    return 2, 0, -high


def _selection_key(
    face: FontFace, width: float, style: str, angle: float, weight: float
) -> tuple:
    return (
        _direction_key(_range(face.width, width=True), width, width <= 100),
        _style_key(face.style, style, angle),
        _weight_key(_range(face.weight), weight),
    )


class FontMatcher:
    """Select faces by CSS properties and character coverage.

    Sources are considered in order. Errors are appended to ``errors`` and
    failed faces are skipped. ``base`` keeps a combining mark with its base
    face, including when the mark is missing. The per-instance cache holds
    4096 choices.
    """

    def __init__(
        self,
        sources: Sequence[FontSource],
        generic: Mapping[str, Sequence[str]] | None = None,
        fallback: Sequence[str] | None = None,
    ) -> None:
        self.sources = tuple(sources)
        self.fallback = tuple(
            DEFAULT_FALLBACK_FAMILIES if fallback is None else fallback
        )
        self.generic = {
            key.casefold(): tuple(value)
            for key, value in (
                DEFAULT_GENERIC_FAMILIES if generic is None else generic
            ).items()
        }
        self.errors: list[tuple[object, str]] = []
        self._families: dict[str, list[FontFace]] | None = None
        self._family_names: tuple[str, ...] = ()
        self._all: list[FontFace] = []
        self._failed: set[int] = set()
        self._cache: OrderedDict[tuple, FontMatch] = OrderedDict()

    def _index(self) -> None:
        if self._families is not None:
            return
        families: dict[str, list[FontFace]] = {}
        all_faces: list[FontFace] = []
        web_families: set[str] = set()
        for source in self.sources:
            try:
                faces = source.faces()
            except Exception as exc:
                if exc is getattr(source, "_progress_failure", None):
                    raise
                self.errors.append((source, str(exc)))
                continue
            for face in faces:
                family = face.family.casefold()
                if getattr(source, "_web_font_source", False):
                    if family not in web_families:
                        families[family] = []
                        web_families.add(family)
                elif family in web_families:
                    continue
                families.setdefault(family, []).append(face)
                all_faces.append(face)
        self._all = [
            face
            for face in all_faces
            if face.family.casefold() not in web_families
            or getattr(face, "_web_face", False)
        ]
        self._families = families
        self._family_names = tuple(sorted(families))

    def _usable(self, face: FontFace, code_point: int | None) -> bool:
        if id(face) in self._failed:
            return False
        try:
            if code_point is not None and not face.has_character(code_point):
                return False
            face.open()
            return True
        except Exception as exc:
            if any(
                exc is getattr(source, "_progress_failure", None)
                for source in self.sources
            ):
                raise
            self._failed.add(id(face))
            self.errors.append((face, str(exc)))
            return False

    def _drawable(self, face: FontFace, code_point: int) -> bool:
        """Whether a web face can draw a mark that stays with its base."""
        check = getattr(face, "check_glyph", None)
        if check is None:
            return True
        try:
            check(code_point)
        except FontError as exc:
            self._failed.add(id(face))
            self.errors.append((face, str(exc)))
            return False
        return True

    def match(
        self,
        style: Mapping[str, object],
        code_point: int,
        *,
        base: FontMatch | None = None,
    ) -> FontMatch:
        """Return a choice for one Unicode scalar or raise if no face opens."""
        if not isinstance(code_point, int) or not 0 <= code_point <= 0x10FFFF:
            raise ValueError("code point out of range")
        return self._match(style, code_point, base=base)

    def first(self, style: Mapping[str, object]) -> FontMatch:
        """Return the first usable face in the family list for line metrics."""
        return self._match(style, None)

    def _match(
        self,
        style: Mapping[str, object],
        code_point: int | None,
        *,
        base: FontMatch | None = None,
    ) -> FontMatch:
        families = tuple(style.get("font-family", (GenericFamily("serif"),)))  # type: ignore[arg-type]
        width = _number(style.get("font-width", 100))
        weight = _number(style.get("font-weight", 400))
        requested = style.get("font-style", "normal")
        if isinstance(requested, tuple):
            requested, angle = requested
            angle = float(angle)
        else:
            angle = 14.0 if requested in ("italic", "oblique") else 0.0
        synthesis_style = style.get("font-synthesis-style", "auto")
        synth_style = synthesis_style != "none" and not (
            synthesis_style == "oblique-only" and requested == "italic"
        )
        synth_weight = style.get("font-synthesis-weight", "auto") != "none"
        key = (
            families,
            width,
            weight,
            requested,
            angle,
            synth_style,
            synth_weight,
            code_point,
            id(base.face) if base else None,
        )
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        self._index()
        assert self._families is not None
        selected: FontFace | None = None
        if (
            base is not None
            and code_point is not None
            and unicodedata.category(chr(code_point)).startswith("M")
            and self._usable(base.face, None)
            and self._drawable(base.face, code_point)
        ):
            selected = base.face
        names: list[str] = []
        for family in (*families, GenericFamily("serif"), *self.fallback):
            if isinstance(family, GenericFamily):
                names.extend(self.generic.get(family.keyword.casefold(), ()))
            else:
                names.append(str(family))
        seen: set[str] = set()
        preferred: list[FontFace] = []
        names.extend(self._family_names)
        for name in names:
            if selected is not None:
                break
            folded = name.casefold()
            if folded in seen:
                continue
            seen.add(folded)
            candidates = self._families.get(folded, ())
            ordered = sorted(
                candidates,
                key=lambda face: _selection_key(
                    face, width, str(requested), angle, weight
                ),
            )
            matched_key = None
            for face in ordered:
                if id(face) in self._failed:
                    continue
                is_web = getattr(face, "_web_face", False)
                if (
                    code_point is None
                    and is_web
                    and getattr(face, "_font", None) is None
                ):
                    continue
                if is_web:
                    face_key = _selection_key(
                        face, width, str(requested), angle, weight
                    )
                    if matched_key is not None and face_key != matched_key:
                        break
                preferred.append(face)
                if self._usable(face, code_point):
                    selected = face
                    break
                if is_web and id(face) not in self._failed:
                    matched_key = face_key
                # A missing glyph goes to the next family; a broken face may
                # be replaced by another face in the same family.
                if id(face) not in self._failed and not is_web:
                    break
        if selected is None:
            for face in (*preferred, *self._all):
                if (
                    getattr(face, "_web_face", False)
                    and getattr(face, "_font", None) is None
                ):
                    continue
                if self._usable(face, None):
                    selected = face
                    break
        if selected is None:
            raise FontError("no usable font face")
        family_faces = self._families[selected.family.casefold()]
        has_slanted = any(
            _style_range(face.style)[1:] != (0.0, 0.0) for face in family_faces
        )
        oblique = (
            synth_style
            and requested in ("italic", "oblique")
            and angle != 0
            and not has_slanted
        )
        bold = synth_weight and weight >= 600 and _range(selected.weight)[1] < 600
        result = FontMatch(selected, oblique, bold, angle if oblique else 0.0)
        if code_point is not None or not any(
            getattr(source, "_web_font_source", False) for source in self.sources
        ):
            self._cache[key] = result
            if len(self._cache) > _CACHE_LIMIT:
                self._cache.popitem(last=False)
        return result
