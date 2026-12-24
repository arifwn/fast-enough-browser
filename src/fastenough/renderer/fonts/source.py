"""Replaceable font sources and a lazy, standard-library system index."""

from __future__ import annotations

import itertools
import os
import struct
import sys
import zlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

from fastenough.css.values import FontDescriptorRange, FontStyleRange
from fastenough.utils.progress import ProgressEvent, _reporter

from .truetype import FontError, VectorFont, parse_truetype
from .truetype._cmap import CmapSubtable, parse_cmap
from .truetype._tables import parse_maxp, parse_os2

__all__ = ["FontFace", "FontSource", "SystemFontSource"]

_LIMIT = 64 * 1024 * 1024
_EXTENSIONS = {".ttf", ".otf", ".ttc", ".woff"}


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


def _read(file, offset: int, size: int, length: int) -> bytes:
    if (
        offset < 0
        or size < 0
        or size > _LIMIT
        or offset > length
        or size > length - offset
    ):
        raise FontError("font table outside file or size limit")
    file.seek(offset)
    data = file.read(size)
    if len(data) != size:
        raise FontError("truncated font")
    return data


def _directory(
    file, index: int, length: int
) -> tuple[dict[bytes, tuple[int, int, int]], int]:
    head = _read(file, 0, 12, length)
    magic = head[:4]
    offset = 0
    count_faces = 1
    if magic == b"ttcf":
        major, count_faces = struct.unpack_from(">H2xI", head, 4)
        if major not in (1, 2) or not 0 < count_faces <= min(4096, (length - 12) // 4):
            raise FontError("invalid font collection")
        if index >= count_faces:
            raise FontError("font index out of range")
        offset = struct.unpack(">I", _read(file, 12 + index * 4, 4, length))[0]
        head = _read(file, offset, 12, length)
        magic = head[:4]
    if magic == b"wOFF":
        header = _read(file, 0, 44, length)
        _, flavor, declared, count, reserved, _, _, _, mo, ml, mu, po, pl = (
            struct.unpack(">4sIIHHIHHIIIII", header)
        )
        if (
            flavor not in (0x10000, 0x74727565, 0x4F54544F)
            or declared != length
            or reserved
            or not 0 < count < 4096
        ):
            raise FontError("invalid WOFF header")
        if bool(mo) != bool(ml) or bool(ml) != bool(mu) or bool(po) != bool(pl):
            raise FontError("invalid WOFF auxiliary block")
        spans = [(0, 44 + count * 20)]
        for start, size in ((mo, ml), (po, pl)):
            if size:
                if start % 4 or start + size > length:
                    raise FontError("invalid WOFF auxiliary block")
                spans.append((start, start + size))
        raw = _read(file, 44, count * 20, length)
        entries = {}
        for tag, start, compressed, original, _ in struct.iter_unpack(">4sIIII", raw):
            if (
                tag in entries
                or start % 4
                or not compressed
                or compressed > original
                or original > _LIMIT
                or start + compressed > length
            ):
                raise FontError("invalid WOFF table")
            entries[tag] = (start, compressed, original)
            spans.append((start, start + compressed))
        spans.sort()
        if any(a[1] > b[0] for a, b in itertools.pairwise(spans)):
            raise FontError("overlapping WOFF blocks")
        return entries, 1
    if magic not in (b"\x00\x01\x00\x00", b"true", b"OTTO"):
        raise FontError("unsupported sfnt version")
    count = struct.unpack_from(">H", head, 4)[0]
    if not 0 < count < 4096:
        raise FontError("invalid sfnt table count")
    raw = _read(file, offset + 12, count * 16, length)
    entries = {}
    for tag, _, start, size in struct.iter_unpack(">4sIII", raw):
        if tag in entries or size > _LIMIT or start > length or size > length - start:
            raise FontError("invalid sfnt table")
        entries[tag] = (start, size, size)
    return entries, count_faces


def _table(
    file, entries: dict[bytes, tuple[int, int, int]], tag: bytes, length: int
) -> bytes:
    if tag not in entries:
        raise FontError(f"missing {tag!r} table")
    start, compressed, original = entries[tag]
    data = _read(file, start, compressed, length)
    if compressed != original:
        try:
            decoder = zlib.decompressobj()
            data = decoder.decompress(data, original + 1)
        except zlib.error as exc:
            raise FontError("invalid WOFF compression") from exc
        if len(data) != original or not decoder.eof or decoder.unused_data:
            raise FontError("invalid WOFF expanded length")
    return data


def _names(data: bytes) -> dict[int, str]:
    if len(data) < 6:
        raise FontError("name table too short")
    fmt, count, strings = struct.unpack_from(">HHH", data)
    if fmt not in (0, 1) or 6 + count * 12 > len(data) or strings > len(data):
        raise FontError("invalid name table")
    names: dict[int, tuple[int, str]] = {}
    for platform, encoding, lang, name, size, offset in struct.iter_unpack(
        ">6H", data[6 : 6 + count * 12]
    ):
        if strings + offset + size > len(data):
            raise FontError("name record out of bounds")
        if name not in (1, 4, 6, 16):
            continue
        if platform == 3 and encoding in (1, 10):
            codec, rank = "utf-16-be", 4 if lang == 0x409 else 3
        elif platform == 0:
            codec, rank = "utf-16-be", 2
        elif platform == 1 and encoding == 0:
            codec, rank = "mac_roman", 1
        else:
            continue
        try:
            value = data[strings + offset : strings + offset + size].decode(codec)
        except UnicodeDecodeError as exc:
            raise FontError("invalid family name") from exc
        if value and (name not in names or names[name][0] < rank):
            names[name] = (rank, value)
    result = {name: value for name, (_, value) in names.items()}
    family = result.get(16, result.get(1, ""))
    if not family:
        raise FontError("missing family name")
    return result


def _family(data: bytes) -> str:
    names = _names(data)
    return names.get(16, names.get(1, ""))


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
                with self.path.open("rb") as file:
                    data = file.read(_LIMIT + 1)
                if len(data) > _LIMIT:
                    raise FontError("font exceeds size limit")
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
                with self.path.open("rb") as file:
                    length = os.fstat(file.fileno()).st_size
                    entries, _ = _directory(file, self.index, length)
                    glyphs = parse_maxp(
                        _table(file, entries, b"maxp", length), cff=True
                    )
                    self._cmap = parse_cmap(
                        _table(file, entries, b"cmap", length), glyphs
                    )
            except (OSError, FontError) as exc:
                self._source.errors.append((str(self.path), str(exc)))
                raise FontError(str(exc)) from exc
        return bool(self._cmap.lookup(code_point))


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
            if sys.platform == "darwin":
                directories = (
                    "/System/Library/Fonts",
                    "/Library/Fonts",
                    Path.home() / "Library/Fonts",
                )
            elif sys.platform == "win32":
                directories = (
                    Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
                    Path.home() / "AppData/Local/Microsoft/Windows/Fonts",
                )
            else:
                directories = (
                    "/usr/share/fonts",
                    "/usr/local/share/fonts",
                    Path.home() / ".local/share/fonts",
                )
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
        reporter = _reporter(self._report if self.progress else None)
        work = None if reporter is None else reporter.start("index-fonts")
        faces: list[FontFace] = []
        errors: list[tuple[str, str]] = []
        try:
            pending = list(reversed(self.directories))
            while pending:
                path = pending.pop()
                try:
                    with os.scandir(path) as directory:
                        entries = sorted(directory, key=lambda entry: entry.name)
                    for entry in entries:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                pending.append(Path(entry.path))
                            elif Path(entry.name).suffix.lower() in _EXTENSIONS:
                                try:
                                    if not entry.is_file():
                                        raise FontError("not a regular file")
                                    with open(entry.path, "rb") as file:
                                        length = os.fstat(file.fileno()).st_size
                                        records, count = _directory(file, 0, length)
                                        for index in range(count):
                                            if index:
                                                records, _ = _directory(
                                                    file, index, length
                                                )
                                            if b"CFF2" in records and not (
                                                {b"CFF ", b"glyf"} & records.keys()
                                            ):
                                                raise FontError(
                                                    "CFF2 (variable) fonts are "
                                                    "not supported"
                                                )
                                            names = _names(
                                                _table(file, records, b"name", length)
                                            )
                                            family = names.get(16, names.get(1, ""))
                                            os2 = parse_os2(
                                                _table(file, records, b"OS/2", length)
                                            )
                                            style = (
                                                "oblique"
                                                if os2.fs_selection & 0x200
                                                else "italic"
                                                if os2.fs_selection & 1
                                                else "normal"
                                            )
                                            faces.append(
                                                _SystemFace(
                                                    family,
                                                    os2.weight_class,
                                                    os2.width_class,
                                                    style,
                                                    Path(entry.path),
                                                    index,
                                                    tuple(
                                                        names[n]
                                                        for n in (4, 6)
                                                        if n in names
                                                    ),
                                                    self,
                                                )
                                            )
                                except (OSError, FontError) as exc:
                                    errors.append((entry.path, str(exc)))
                                if work is not None:
                                    work.advance()
                        except OSError as exc:
                            if reporter is not None:
                                reporter.check(exc)
                            errors.append((entry.path, str(exc)))
                except OSError as exc:
                    if reporter is not None:
                        reporter.check(exc)
                    errors.append((str(path), str(exc)))
            if work is not None:
                work.end()
        except BaseException as exc:
            if reporter is not None:
                reporter._abort(exc)
            raise
        self.errors.extend(errors)
        local_names: dict[str, FontFace] = {}
        for face in faces:
            assert isinstance(face, _SystemFace)
            for name in face.local_names:
                local_names.setdefault(name.casefold(), face)
        self._local_names = local_names
        self._faces = tuple(faces)
        return self._faces
