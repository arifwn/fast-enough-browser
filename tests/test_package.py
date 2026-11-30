from importlib.metadata import version
from importlib.resources import files

import fastenough


def test_version_matches_installed_metadata():
    assert version("fastenough") == fastenough.__version__


def test_default_stylesheet_is_bundled():
    stylesheet = files("fastenough") / "css/data/default_css/html.css"

    assert stylesheet.is_file()
    assert "display: block" in stylesheet.read_text(encoding="utf-8")
