"""CSS support: syntax (``tokenizer`` and ``parser``), selector engine, stylesheets and the cascade.

This package depends only on the standard library. It never imports ``fastenough.dom``:
selectors match against any object implementing the element protocol described in
``fastenough.css.selectors``.

``parse_stylesheet`` here returns a :class:`StyleSheet` with compiled selectors and an
origin; :func:`fastenough.css.parser.parse_stylesheet` keeps returning the raw parser
rule list.
"""

from fastenough.utils.resource import Resource

from . import serialize, supports
from .cascade import ComputedStyle, StyleResolver
from .document import document_stylesheets
from .stylesheet import (
    IMPORT_REPEAT_ALLOWANCE,
    MAX_IMPORTS,
    MAX_LAYER_DEPTH,
    AnonymousLayer,
    FontFaceRule,
    ImportRule,
    KeyframeRule,
    KeyframesRule,
    LayerBlockRule,
    LayerStatementRule,
    MediaRule,
    NestedDeclarationsRule,
    Origin,
    StyleRule,
    StyleSheet,
    SupportsRule,
    default_stylesheet,
    parse_stylesheet,
)

__all__ = [
    "IMPORT_REPEAT_ALLOWANCE",
    "MAX_IMPORTS",
    "MAX_LAYER_DEPTH",
    "AnonymousLayer",
    "ComputedStyle",
    "FontFaceRule",
    "ImportRule",
    "KeyframeRule",
    "KeyframesRule",
    "LayerBlockRule",
    "LayerStatementRule",
    "MediaRule",
    "NestedDeclarationsRule",
    "Origin",
    "Resource",
    "StyleResolver",
    "StyleRule",
    "StyleSheet",
    "SupportsRule",
    "default_stylesheet",
    "document_stylesheets",
    "parse_stylesheet",
    "serialize",
    "supports",
]
