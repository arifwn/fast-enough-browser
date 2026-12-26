"""CSS support: syntax (``tokenizer`` and ``parser``), selector engine, stylesheets and the cascade.

This package depends only on the standard library. It never imports ``fastenough.dom``:
selectors match against any object implementing the element protocol described in
``fastenough.css.selectors``.

``parse_stylesheet`` here returns a :class:`StyleSheet` with compiled selectors and an
origin; :func:`fastenough.css.parser.parse_stylesheet` keeps returning the raw parser
rule list.
"""

from fastenough.utils.resource import Resource, ResourcePending

from . import serialize, supports
from .cascade import ComputedStyle, StyleResolver
from .document import document_stylesheets
from .stylesheet import (
    IMPORT_REPEAT_ALLOWANCE,
    MAX_IMPORTS,
    MAX_LAYER_DEPTH,
    AnonymousLayer,
    ContainerRule,
    FontFaceRule,
    ImportRule,
    KeyframeRule,
    KeyframesRule,
    LayerBlockRule,
    LayerStatementRule,
    MediaRule,
    NamespaceRule,
    NestedDeclarationsRule,
    Origin,
    PropertyRule,
    ScopeRule,
    StyleRule,
    StyleSheet,
    SupportsRule,
    default_stylesheet,
    parse_stylesheet,
)
from .values import ImageSet, ImageSetOption, select_image_option

__all__ = [
    "IMPORT_REPEAT_ALLOWANCE",
    "MAX_IMPORTS",
    "MAX_LAYER_DEPTH",
    "AnonymousLayer",
    "ComputedStyle",
    "ContainerRule",
    "FontFaceRule",
    "ImageSet",
    "ImageSetOption",
    "ImportRule",
    "KeyframeRule",
    "KeyframesRule",
    "LayerBlockRule",
    "LayerStatementRule",
    "MediaRule",
    "NamespaceRule",
    "NestedDeclarationsRule",
    "Origin",
    "PropertyRule",
    "Resource",
    "ResourcePending",
    "ScopeRule",
    "StyleResolver",
    "StyleRule",
    "StyleSheet",
    "SupportsRule",
    "default_stylesheet",
    "document_stylesheets",
    "parse_stylesheet",
    "select_image_option",
    "serialize",
    "supports",
]
