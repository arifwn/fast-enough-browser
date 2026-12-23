"""System font index, lazy opening, and cancellation."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from fastenough.renderer import FontError, FontFace, FontSource, SystemFontSource
from fastenough.utils.progress import ProgressCancelled

_spec = importlib.util.spec_from_file_location(
    "_font_source_make", Path(__file__).parent / "data" / "ttf" / "make.py"
)
assert _spec
assert _spec.loader
_make = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_make)


def test_source_is_lazy_and_cached(tmp_path: Path) -> None:
    path = tmp_path / "font.ttf"
    path.write_bytes(_make.make_sample_font())
    source = SystemFontSource([tmp_path])
    assert isinstance(source, FontSource)
    faces = source.faces()
    assert len(faces) == 1
    face = faces[0]
    assert isinstance(face, FontFace)
    assert face.family
    assert face.weight == 400
    assert face.width == 5
    assert face.style == "normal"
    assert face.has_character(ord("A"))
    assert not face.has_character(0x10FFFF)
    assert face.open().glyph_id(ord("A")) != 0
    path.unlink()
    assert source.faces() is faces
    assert face.open() is face.open()


def test_bad_files_and_symlink_loop(tmp_path: Path) -> None:
    (tmp_path / "bad.ttf").write_bytes(b"broken")
    (tmp_path / "empty.otf").touch()
    (tmp_path / "loop").symlink_to(tmp_path, target_is_directory=True)
    (tmp_path / "font.ttf").write_bytes(_make.make_sample_font())
    missing = tmp_path / "missing"
    source = SystemFontSource([tmp_path, missing])
    assert len(source.faces()) == 1
    assert len(source.errors) == 3


def test_font_open_failure_recorded(tmp_path: Path) -> None:
    path = tmp_path / "font.ttf"
    path.write_bytes(_make.make_sample_font())
    source = SystemFontSource([tmp_path])
    face = source.faces()[0]
    path.unlink()
    with pytest.raises(FontError):
        face.open()
    assert source.errors[-1][0] == str(path)


def test_collection_indexes_each_face(tmp_path: Path) -> None:
    font = _make.make_sample_font()
    (tmp_path / "faces.ttc").write_bytes(_make.build_ttc([font, font]))
    source = SystemFontSource([tmp_path])
    faces = source.faces()
    assert len(faces) == 2
    assert all(face.has_character(ord("A")) for face in faces)
    assert all(face.open().glyph_id(ord("A")) for face in faces)


def test_cancel_at_each_report_and_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastenough.utils import progress

    for i in range(4):
        (tmp_path / f"{i}.ttf").write_bytes(_make.make_sample_font())
    monkeypatch.setattr(progress, "_INTERVAL", 0)
    monkeypatch.setattr(progress, "_STRIDE_LIMIT", 1)
    reports = []
    SystemFontSource([tmp_path], progress=reports.append).faces()
    assert {event.phase for event in reports} == {"start", "step", "end"}
    for cancel_at in range(len(reports)):
        count = 0

        def cancel(event):
            nonlocal count
            if count == cancel_at:  # noqa: B023
                raise ProgressCancelled()
            count += 1

        source = SystemFontSource([tmp_path], progress=cancel)
        with pytest.raises(ProgressCancelled):
            source.faces()
        assert not source.errors
        source.progress = None
        assert len(source.faces()) == 4


def test_woff_index_and_coverage(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location(
        "_font_source_woff_test", Path(__file__).with_name("test_woff.py")
    )
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / "font.woff").write_bytes(module._woff(_make.make_sample_font()))
    source = SystemFontSource([tmp_path])
    face = source.faces()[0]
    assert face.has_character(ord("A"))
    assert face.open().glyph_id(ord("A"))


def test_typographic_family_preferred() -> None:
    import struct

    from fastenough.renderer.fonts.source import _family

    names = [(1, "Legacy"), (16, "Preferred")]
    strings = bytearray()
    records = bytearray()
    for name_id, value in names:
        encoded = value.encode("utf-16-be")
        records.extend(
            struct.pack(">6H", 3, 1, 0x409, name_id, len(encoded), len(strings))
        )
        strings.extend(encoded)
    table = struct.pack(">3H", 0, len(names), 6 + len(records)) + records + strings
    assert _family(table) == "Preferred"


@pytest.mark.slow
def test_hostile_directories_scale_linearly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    import time

    root = tmp_path / "fonts"
    root.mkdir()
    for i in range(2500):
        (root / f"{i}.ttf").write_bytes(b"x" if i % 2 else b"")
    (root / "loop").symlink_to(root, target_is_directory=True)
    denied = tmp_path / "denied"
    denied.mkdir()
    real_scandir = os.scandir

    def scandir(path):
        if Path(path) == denied:
            raise PermissionError("unreadable directory")
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", scandir)
    source = SystemFontSource([root, denied])
    start = time.perf_counter()
    assert not source.faces()
    smaller = time.perf_counter() - start
    assert len(source.errors) == 2501
    for i in range(2500, 5000):
        (root / f"{i}.ttf").write_bytes(b"x" if i % 2 else b"")
    source = SystemFontSource([root, denied])
    start = time.perf_counter()
    assert not source.faces()
    larger = time.perf_counter() - start
    assert len(source.errors) == 5001
    assert larger < max(smaller * 4, 0.1)
