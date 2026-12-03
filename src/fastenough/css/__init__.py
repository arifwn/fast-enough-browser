"""CSS support: syntax (``tokenizer`` and ``parser``), selector engine, stylesheets and the cascade.

This package depends only on the standard library. It never imports ``fastenough.dom``:
selectors match against any object implementing the element protocol described in
``fastenough.css.selectors``.

``parse_stylesheet`` here returns a :class:`StyleSheet` with compiled selectors and an
origin; :func:`fastenough.css.parser.parse_stylesheet` keeps returning the raw parser
rule list.
"""

from . import supports
from .cascade import ComputedStyle, StyleResolver
from .stylesheet import (
    AnonymousLayer,
    LayerBlockRule,
    LayerStatementRule,
    MediaRule,
    Origin,
    StyleRule,
    StyleSheet,
    SupportsRule,
    default_stylesheet,
    parse_stylesheet,
)

__all__ = [
    "AnonymousLayer",
    "ComputedStyle",
    "LayerBlockRule",
    "LayerStatementRule",
    "MediaRule",
    "Origin",
    "StyleResolver",
    "StyleRule",
    "StyleSheet",
    "SupportsRule",
    "default_stylesheet",
    "parse_stylesheet",
    "supports",
]
