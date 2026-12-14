"""The user-agent rules that only documents in quirks mode have.

The selector rules are in ``data/default_css/quirks.css``. The margin
collapsing quirks of HTML section 15.3.9 are done in layout, as browsers do
them: the cascade only records which default margins came from the user-agent
sheet, and ``renderer/layout/block.py`` drops those where they collapse up to
the start of ``body`` or a cell, or down to the end of a cell.
"""

from __future__ import annotations

import functools
from importlib.resources import files
from typing import Any

from ._states import element_namespace
from .stylesheet import Origin, StyleSheet, parse_stylesheet

_HTML_NAMESPACE = "http://www.w3.org/1999/xhtml"
# HTML's "elements with default margins". The value says which vertical margins
# Chrome's user-agent sheet makes quirky: 1 the start margin, 3 both. Chrome
# gives ``form`` a quirky start margin of zero, which no declaration here says
# (4). It matters for an empty form: its end margin (quirks.css) is then quirky.
_DEFAULT_MARGINS = {
    **dict.fromkeys(
        ("blockquote", "dir", "dl", "menu", "ol", "ul"),
        1,
    ),
    **dict.fromkeys(("h1", "h2", "h3", "h4", "h5", "h6"), 1),
    "form": 1 | 4,
    **dict.fromkeys(("listing", "p", "plaintext", "pre", "xmp"), 3),
}


@functools.cache
def quirks_stylesheet() -> StyleSheet:
    """The quirks-mode user-agent sheet, parsed once."""
    text = (
        files("fastenough") / "css" / "data" / "default_css" / "quirks.css"
    ).read_text(encoding="utf-8")
    return parse_stylesheet(text, origin=Origin.USER_AGENT)


def quirky_margin_sides(element: Any) -> int:
    """The margins of ``element`` that are quirky when the user-agent sheet
    sets them: 1 for the top, 2 for the bottom, and 4 when the top one is
    quirky without a declaration."""
    sides = _DEFAULT_MARGINS.get(element.local_name, 0)
    if sides and element_namespace(element) != _HTML_NAMESPACE:
        return 0
    return sides
