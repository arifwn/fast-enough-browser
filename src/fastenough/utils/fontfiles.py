"""Finding and reading font files: what an index of the system's fonts needs.

The renderer's :class:`~fastenough.renderer.SystemFontSource` is made of this,
and so is the index that the browser process builds for a locked engine process
(ADR 0043): it needs the names, styles and coverage of every face without
importing anything that parses pages or draws.
"""

from __future__ import annotations

import itertools
import os
import struct
import sys
import zlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .progress import ProgressEvent, _reporter

__all__ = [
    "FontError",
    "FontFile",
    "FontIndex",
    "Os2Table",
    "default_directories",
    "parse_os2",
    "read_font",
    "scan_fonts",
]

FONT_LIMIT = 64 * 1024 * 1024
_LIMIT = FONT_LIMIT
_EXTENSIONS = {".ttf", ".otf", ".ttc", ".woff"}


class FontError(ValueError):
    """Raised when a font file is malformed, truncated, or unsupported."""


@dataclass(frozen=True, slots=True)
class Os2Table:
    version: int
    weight_class: int
    width_class: int
    fs_selection: int
    typo_ascender: int
    typo_descender: int
    typo_line_gap: int
    win_ascent: int
    win_descent: int
    x_height: int | None
    cap_height: int | None

    @property
    def use_typo_metrics(self) -> bool:
        return bool(self.fs_selection & 0x0080)


def parse_os2(data: bytes) -> Os2Table:
    if len(data) < 78:
        raise FontError("OS/2 table too short")
    version, _xavg, weight_class, width_class = struct.unpack_from(">HhHH", data, 0)
    fs_selection = struct.unpack_from(">H", data, 62)[0]
    typo_ascender, typo_descender, typo_line_gap, win_ascent, win_descent = (
        struct.unpack_from(">3h2H", data, 68)
    )
    x_height: int | None = None
    cap_height: int | None = None
    if version >= 2 and len(data) >= 90:
        x_height, cap_height = struct.unpack_from(">hh", data, 86)
    return Os2Table(
        version=version,
        weight_class=weight_class,
        width_class=width_class,
        fs_selection=fs_selection,
        typo_ascender=typo_ascender,
        typo_descender=typo_descender,
        typo_line_gap=typo_line_gap,
        win_ascent=win_ascent,
        win_descent=win_descent,
        x_height=x_height,
        cap_height=cap_height,
    )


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


@dataclass(frozen=True, slots=True)
class FontFile:
    """One face found in a font file."""

    family: str
    weight: int
    width: int
    style: str
    path: Path
    index: int
    local_names: tuple[str, ...]


def default_directories() -> tuple[str | Path, ...]:
    """Where this system keeps its fonts."""
    if sys.platform == "darwin":
        return (
            "/System/Library/Fonts",
            "/Library/Fonts",
            Path.home() / "Library/Fonts",
        )
    if sys.platform == "win32":
        return (
            Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
            Path.home() / "AppData/Local/Microsoft/Windows/Fonts",
        )
    return (
        "/usr/share/fonts",
        "/usr/local/share/fonts",
        Path.home() / ".local/share/fonts",
    )


def scan_fonts(
    directories: Iterable[str | os.PathLike[str]],
    progress: Callable[[ProgressEvent], object] | None = None,
) -> tuple[list[FontFile], list[tuple[str, str]]]:
    """The faces in ``directories``, and ``(path, reason)`` for what failed.

    Symlink directories are not followed.
    """
    directories = tuple(directories)
    reporter = _reporter(progress)
    work = None if reporter is None else reporter.start("index-fonts")
    faces: list[FontFile] = []
    errors: list[tuple[str, str]] = []
    try:
        pending = [Path(p) for p in reversed(directories)]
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
                                            records, _ = _directory(file, index, length)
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
                                            FontFile(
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
    return faces, errors


def read_font(path: Path) -> bytes:
    """A whole font file, within the size limit."""
    with path.open("rb") as file:
        data = file.read(FONT_LIMIT + 1)
    if len(data) > FONT_LIMIT:
        raise FontError("font exceeds size limit")
    return data


def read_coverage(path: Path, index: int) -> tuple[bytes, bytes]:
    """The ``maxp`` and ``cmap`` tables of a face, which say what it covers."""
    with path.open("rb") as file:
        length = os.fstat(file.fileno()).st_size
        entries, _ = _directory(file, index, length)
        return (
            _table(file, entries, b"maxp", length),
            _table(file, entries, b"cmap", length),
        )


class FontIndex:
    """The system's fonts as plain data, and their files by number.

    A locked engine process gets :meth:`data` when it starts and asks for files
    by their number only, which :meth:`read` answers. The paths never leave this
    process.
    """

    def __init__(
        self,
        directories: Iterable[str | os.PathLike[str]] | None = None,
        *,
        progress: Callable[[ProgressEvent], object] | None = None,
    ) -> None:
        if directories is None:
            directories = default_directories()
        found, self.errors = scan_fonts(directories, progress)
        files: dict[Path, int] = {}
        tables: dict[tuple[bytes, bytes], int] = {}
        faces: list[dict[str, Any]] = []
        for face in found:
            number = files.setdefault(face.path, len(files))
            coverage = None
            try:
                pair = read_coverage(face.path, face.index)
            except (OSError, FontError) as error:
                self.errors.append((str(face.path), str(error)))
            else:
                coverage = tables.setdefault(pair, len(tables))
            faces.append(
                {
                    "family": face.family,
                    "weight": face.weight,
                    "width": face.width,
                    "style": face.style,
                    "file": number,
                    "index": face.index,
                    "names": list(face.local_names),
                    "coverage": coverage,
                }
            )
        self._paths = tuple(files)
        self._data = {
            "files": len(files),
            "tables": [list(pair) for pair in tables],
            "faces": faces,
        }

    @property
    def file_count(self) -> int:
        return len(self._paths)

    def data(self) -> dict[str, Any]:
        return self._data

    def read(self, number: int) -> bytes:
        """The bytes of file ``number``."""
        if not 0 <= number < len(self._paths):
            raise ValueError("no such font file")
        return read_font(self._paths[number])
