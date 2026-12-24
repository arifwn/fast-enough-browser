"""Replaceable font sources and a lazy, standard-library system index."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from fastenough.css.values import FontDescriptorRange, FontStyleRange
from fastenough.utils.fontfiles import (
    FontError,
    _family,  # noqa: F401 - used by the tests
    default_directories,
    read_coverage,
    read_font,
    scan_fonts,
)
from fastenough.utils.progress import ProgressEvent

from .truetype import VectorFont, parse_truetype
from .truetype._cmap import CmapSubtable, parse_cmap
from .truetype._tables import parse_maxp

__all__ = ["FontFace", "FontSource", "SystemFontSource"]


@runtime_checkable
class FontFace(Protocol):
    """A face's descriptors, on-demand coverage, and glyph source."""

    family: str
    weight: int | float | FontDescriptorRange | tuple[float, float]
    width: int | float | FontDescriptorRange | tuple[float, float]
    style: str | FontStyleRange | tuple[float, float]

    def open(self) -> VectorFont: ...
    def has_character(self, code_point: int) -> bool: ...


@runtime_checkable
class FontSource(Protocol):
    """A replaceable provider of faces."""

    def faces(self) -> tuple[FontFace, ...]: ...


@dataclass(slots=True)
class _SystemFace:
    family: str
    weight: int
    width: int
    style: str
    path: Path
    index: int
    local_names: tuple[str, ...]
    _source: SystemFontSource = field(repr=False)
    _cmap: CmapSubtable | None = field(default=None, repr=False)
    _font: VectorFont | None = field(default=None, repr=False)

    def open(self) -> VectorFont:
        if self._font is None:
            self._source._progress_failure = None
            try:
                data = self._data()
                self._font = parse_truetype(
                    data,
                    index=self.index,
                    progress=self._source._report if self._source.progress else None,
                )
            except (OSError, FontError) as exc:
                if exc is self._source._progress_failure:
                    raise
                self._source.errors.append((str(self.path), str(exc)))
                raise FontError(str(exc)) from exc
        return self._font

    def has_character(self, code_point: int) -> bool:
        if self._cmap is None:
            try:
                maxp, cmap = self._coverage()
                self._cmap = parse_cmap(cmap, parse_maxp(maxp, cff=True))
            except (OSError, FontError) as exc:
                self._source.errors.append((str(self.path), str(exc)))
                raise FontError(str(exc)) from exc
        return bool(self._cmap.lookup(code_point))

    def _data(self) -> bytes:
        return read_font(self.path)

    def _coverage(self) -> tuple[bytes, bytes]:
        return read_coverage(self.path, self.index)


@dataclass(slots=True)
class _IndexedFace(_SystemFace):
    """A face of an index made elsewhere: its bytes come from ``read``."""

    file: int = 0
    tables: tuple[bytes, bytes] | None = None
    read: Callable[[int], bytes] = field(default=bytes, repr=False)

    def _data(self) -> bytes:
        return self.read(self.file)

    def _coverage(self) -> tuple[bytes, bytes]:
        if self.tables is None:
            raise FontError("the coverage of this font could not be read")
        return self.tables


class SystemFontSource:
    """Index font directories once; full fonts and coverage are loaded on demand.

    ``errors`` holds ``(path, reason)`` pairs, including inaccessible directories.
    Symlink directories are not followed. A cancelled index is not cached.
    """

    def __init__(
        self,
        directories: Iterable[str | os.PathLike[str]] | None = None,
        *,
        progress: Callable[[ProgressEvent], object] | None = None,
    ) -> None:
        if directories is None:
            directories = default_directories()
        self.directories = tuple(Path(path) for path in directories)
        self.progress = progress
        self._progress_failure: BaseException | None = None
        self.errors: list[tuple[str, str]] = []
        self._faces: tuple[FontFace, ...] | None = None
        self._local_names: dict[str, FontFace] = {}

    def local_face(self, name: str) -> FontFace | None:
        """Find a face by its full or PostScript name, case-insensitively."""
        self.faces()
        return self._local_names.get(name.casefold())

    def _report(self, event: ProgressEvent) -> None:
        assert self.progress is not None
        try:
            self.progress(event)
        except BaseException as exc:
            self._progress_failure = exc
            raise

    def faces(self) -> tuple[FontFace, ...]:
        if self._faces is not None:
            return self._faces
        self._progress_failure = None
        found, errors = scan_fonts(
            self.directories, self._report if self.progress else None
        )
        self.errors.extend(errors)
        self._set_faces(
            [
                _SystemFace(
                    face.family,
                    face.weight,
                    face.width,
                    face.style,
                    face.path,
                    face.index,
                    face.local_names,
                    self,
                )
                for face in found
            ]
        )
        assert self._faces is not None
        return self._faces

    def _set_faces(self, faces: list[_SystemFace]) -> None:
        local_names: dict[str, FontFace] = {}
        for face in faces:
            for name in face.local_names:
                local_names.setdefault(name.casefold(), face)
        self._local_names = local_names
        self._faces = tuple(faces)

    @classmethod
    def _from_index(
        cls, data: Mapping[str, Any], read: Callable[[int], bytes]
    ) -> SystemFontSource:
        """A source of the faces in :meth:`FontIndex.data`, in the same order.

        ``read`` returns the bytes of a file of the index by its number. It is
        how a locked engine process, which cannot open files, has system fonts.
        """
        source = cls(())
        tables = [(maxp, cmap) for maxp, cmap in data["tables"]]
        source._set_faces(
            [
                _IndexedFace(
                    face["family"],
                    face["weight"],
                    face["width"],
                    face["style"],
                    Path(f"font file {face['file']}"),
                    face["index"],
                    tuple(face["names"]),
                    source,
                    file=face["file"],
                    tables=None
                    if face["coverage"] is None
                    else tables[face["coverage"]],
                    read=read,
                )
                for face in data["faces"]
            ]
        )
        return source
