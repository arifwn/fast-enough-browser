import gzip
import tomllib
from importlib.metadata import metadata, version
from importlib.resources import files
from pathlib import Path

import fastenough

_ROOT = Path(__file__).resolve().parent.parent


def test_version_matches_installed_metadata() -> None:
    assert version("fastenough") == fastenough.__version__


def test_default_stylesheet_is_bundled() -> None:
    stylesheet = files("fastenough") / "css/data/default_css/html.css"

    assert stylesheet.is_file()
    assert "display: block" in stylesheet.read_text(encoding="utf-8")


def test_py_typed_is_bundled() -> None:
    marker = files("fastenough") / "py.typed"
    assert marker.is_file()


def test_package_data_declares_py_typed_and_default_css() -> None:
    pyproject = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    package_data = pyproject["tool"]["setuptools"]["package-data"]["fastenough"]
    assert "py.typed" in package_data
    assert "css/data/default_css/*.css" in package_data
    assert "renderer/fonts/data/*.bdf.gz" in package_data
    assert "net/data/*.gz" in package_data
    assert "ui/wayland/data/*.gz" in package_data


def test_keysyms_table_is_bundled() -> None:
    packed = files("fastenough") / "ui/wayland/data/keysyms.tsv.gz"
    assert packed.is_file()
    header = gzip.decompress(packed.read_bytes())[:200].decode("utf-8")
    assert "xkbcommon-keysyms.h" in header


def test_public_suffix_list_is_bundled() -> None:
    packed = files("fastenough") / "net/data/public_suffix_list.dat.gz"
    assert packed.is_file()
    header = gzip.decompress(packed.read_bytes())[:400].decode("ascii")
    assert "Public Suffix List" in header
    assert "Mozilla Public" in header


def test_regexp_unicode_tables_are_bundled() -> None:
    for name in ("properties.gz", "case.gz", "strings.gz"):
        assert (files("fastenough") / f"js/python/regexp/data/{name}").is_file()


def test_spleen_fonts_are_bundled() -> None:
    for size in ("6x12", "8x16", "12x24", "16x32", "32x64"):
        font_file = files("fastenough") / f"renderer/fonts/data/spleen-{size}.bdf.gz"
        assert font_file.is_file()


def test_license_expression_and_notices() -> None:
    pyproject = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    expected_license = (
        "MPL-2.0 AND BSD-3-Clause AND BSD-2-Clause AND MIT AND Unicode-3.0"
    )
    assert pyproject["project"]["license"] == expected_license
    assert pyproject["project"]["license-files"] == ["LICENSE", "THIRD_PARTY_NOTICES"]
    assert metadata("fastenough")["License-Expression"] == expected_license
    notices = (_ROOT / "THIRD_PARTY_NOTICES").read_text(encoding="utf-8")
    assert "BSD 3-Clause License" in notices
    assert "BSD 2-Clause License" in notices
    assert "MIT License" in notices
    assert "html.css" in notices
    assert "encoding.py" in notices
    assert "Spleen" in notices
    assert "Public Suffix List" in notices
    assert "Wayland protocol specifications" in notices
    assert "xkbcommon-keysyms.h" in notices
    assert "Unicode License V3" in notices
