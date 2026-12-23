"""Turn values, declaration blocks, selectors, rules and style sheets back
into CSS text.

This is a public module (roadmap steps 7a and 7b), following CSSOM's
serializing idioms ("2.1. Common Serializing Idioms") and rule
serialization ("serialize a CSS rule"), CSS Nesting's absolutization
("6. CSSOM"), CSS Values 4's math-function serialization ("10.13") and
CSS Syntax 3's round-trip rule ("9. Serialization", the empty comment
between tokens that would otherwise merge).

The value-level entry points (7a):

- :func:`serialize_identifier`, :func:`serialize_string` and
  :func:`serialize_url` are the CSSOM idioms, exact to the spec.
- :func:`serialize_number` writes the shortest text that parses back to the
  same ``float``; the CSS tokenizer reads the exponent notation it uses back
  as one number token.
- :func:`serialize_specified` writes one specified longhand or custom
  property value, as :func:`fastenough.css.properties.parse_declaration`
  produces it.
- :func:`serialize_math_function` writes a :class:`~fastenough.css.values.Calc`,
  specified (simplified first) or computed.
- :func:`serialize_computed` writes one computed value, as
  :class:`~fastenough.css.cascade.ComputedStyle` holds it. This is the
  computed value, not CSSOM's resolved value: ``getComputedStyle`` in a
  browser additionally resolves some properties against layout, which does
  not exist here, so a renderer comparing strings with a browser must expect
  differences for those properties.
- :func:`serialize_shorthand` and :func:`serialize_declaration_block`
  serialize into shorthand forms (CSSOM's "serialize a CSS value" through
  "serialize into a shorthand form") and a whole declaration block.
- :func:`serialize_declaration_list` serializes parser ``Declaration``
  objects in source order (a style rule's ``declarations`` or a parsed
  ``style`` attribute): with ``include_unsupported=False`` it is the block
  form of the validated longhands (browsers' ``cssText`` behavior), and
  with ``include_unsupported=True`` it writes the source order back,
  keeping every declaration the engine cannot validate, so the
  critical-CSS extractor and the email CSS inliner lose nothing.

The selector, rule and sheet entry points (7b):

- :func:`serialize_selector` writes a compiled
  :class:`~fastenough.css.selectors.Selector` or one
  :class:`~fastenough.css.selectors.ComplexSelector` per CSSOM's
  "serialize a selector", keeping the pseudo-class names as written and
  absolutizing a nested rule's relative selector (CSS Nesting's ``cssom``).
- :func:`serialize_rule` writes one rule of a parsed sheet per CSSOM's
  "serialize a CSS rule", and :func:`serialize_stylesheet` writes a whole
  :class:`~fastenough.css.stylesheet.StyleSheet`, optionally inlining
  loaded imports for the CSS inliner. Both take
  ``include_unsupported`` and pass it to
  :func:`serialize_declaration_list`, inlined imports included.

Three documented deviations from the spec text: a specified color
serializes through :func:`~fastenough.css.values.serialize_color`
(the source form is not kept, and CSSOM routes a declared sRGB value through
the resolving rules anyway), and every number is written with full
``repr`` precision rather than CSSOM's six decimals, because every
serialization here must parse back to the exact same value, and a child
rule's indent is the spec's fixed two spaces rather than one that grows
with depth, which is what browsers produce (CSSOM issue 5494) and what
keeps the text linear in nesting depth. A color's alpha
is the one place the spec itself rounds (CSS Color 4 "16.1.2" writes six
decimals), so a color round-trips up to its serialized form, which is the
most any CSSOM-conformant serializer can promise.

This module may import ``tokenizer``, ``parser``, ``values``,
``properties``, ``selectors``, ``stylesheet`` and ``_calc``; nothing in
those modules imports it back.
"""

from __future__ import annotations

import contextvars
import math
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import urljoin

from . import _calc, parser, properties, selectors, stylesheet, tokenizer, values
from ._svg_path import SVGPath

__all__ = [
    "serialize_computed",
    "serialize_declaration_block",
    "serialize_declaration_list",
    "serialize_identifier",
    "serialize_math_function",
    "serialize_number",
    "serialize_rule",
    "serialize_selector",
    "serialize_shorthand",
    "serialize_specified",
    "serialize_string",
    "serialize_stylesheet",
    "serialize_url",
]


# -- CSSOM serializing idioms --------------------------------------------------


def _escaped_code_point(char):
    """``\\`` plus the code point in hex plus one space (the spec's escape)."""
    return "\\" + format(ord(char), "x") + " "


def _plain_ident_char(char):
    """Whether a character is an ident code point that needs no escape."""
    return char in "-_" or (char.isascii() and char.isalnum()) or ord(char) >= 0x80


def serialize_identifier(text: str) -> str:
    """Serialize an identifier exactly as CSSOM's "serialize an identifier"."""
    out = []
    for index, char in enumerate(text):
        code = ord(char)
        if code == 0:
            out.append("\ufffd")
        elif (
            code <= 0x1F
            or code == 0x7F
            or ("0" <= char <= "9" and (index == 0 or (index == 1 and text[0] == "-")))
        ):
            out.append(_escaped_code_point(char))
        elif index == 0 and char == "-" and len(text) == 1:
            out.append("\\-")
        elif _plain_ident_char(char):
            out.append(char)
        else:
            out.append("\\" + char)
    return "".join(out)


def serialize_string(text: str) -> str:
    """Serialize a string exactly as CSSOM's "serialize a string"."""
    out = ['"']
    for char in text:
        code = ord(char)
        if code == 0:
            out.append("\ufffd")
        elif code <= 0x1F or code == 0x7F:
            out.append(_escaped_code_point(char))
        elif char in ('"', "\\"):
            out.append("\\" + char)
        else:
            out.append(char)
    out.append('"')
    return "".join(out)


def serialize_url(text: str) -> str:
    """Serialize a URL exactly as CSSOM's "serialize a URL"."""
    return "url(" + serialize_string(text) + ")"


def serialize_number(value: float) -> str:
    """The shortest text that tokenizes back to the same ``float``.

    Integral values have no ``.0``, ``-0.0`` prints as ``0``, and ``repr``'s
    exponent notation (``1e+30``) is kept because the tokenizer reads it as
    one number token. Infinities and NaN are rejected: a value must be
    censored before it reaches this function, and inside a math function they
    serialize as the keywords instead.
    """
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"cannot serialize {value!r} as a CSS number")
    if value == 0:
        return "0"
    text = repr(value)
    if text.endswith(".0"):
        return text[:-2]
    return text


# -- Component values and the comment rule ---------------------------------------


# CSS Syntax 3's serialization table: the first token's pair key maps to the
# second token's pair keys that cannot be written adjacent, or the pair would
# re-tokenize differently (an empty comment must go between them). Whitespace
# never appears as a key: a whitespace token always separates.
_MERGEABLE = frozenset(
    {
        "ident",
        "function",
        "url",
        "bad-url",
        "-",
        "number",
        "percentage",
        "dimension",
        "CDC",
    }
)
_NEEDS_COMMENT = {
    "ident": _MERGEABLE | {"("},
    "at-keyword": _MERGEABLE,
    "hash": _MERGEABLE,
    "dimension": _MERGEABLE,
    "#": _MERGEABLE,
    "-": _MERGEABLE,
    "number": (_MERGEABLE - {"-"}) | {"%"},
    "@": {"ident", "function", "url", "bad-url", "-", "CDC"},
    ".": {"number", "percentage", "dimension"},
    "+": {"number", "percentage", "dimension"},
    "/": {"*"},
}


def _pair_key(component):
    """The serialization-table key of a component value."""
    if isinstance(component, parser.Function):
        return "function"
    if isinstance(component, parser.SimpleBlock):
        return component.type[0]
    if component.type == "delim":
        return component.value
    return component.type


# The URL that relative URLs are resolved against while an imported sheet
# is being inlined (``serialize_stylesheet(include_imports=True)``), else
# None. A context variable, so concurrent serializations stay independent.
_URL_BASE = contextvars.ContextVar("fastenough_css_serialize_url_base", default=None)

# Functions whose string arguments directly inside them are URLs.
_URL_STRING_FUNCTIONS = frozenset({"url", "src", "image-set", "-webkit-image-set"})


def _rebased_url(href, base):
    """``href`` resolved against ``base``, or unchanged when it is empty or a
    fragment-only URL (``url(#id)`` names a part of the document itself)."""
    if not href or href.startswith("#"):
        return href
    return urljoin(base, href)


def _value_text(items, *, trim=False):
    """A specified value's text: :func:`component_values_text`, whose URLs
    are rebased while an imported sheet is inlined.

    Not ``parser.source_text``: the tokenizer drops comments, so ``a/**/b``
    holds two adjacent idents that only the comment rule keeps apart."""
    return component_values_text(items, trim=trim)


def _trailing_backslashes(text, end):
    """How many backslashes come right before ``text[end]``."""
    count = 0
    while end - count - 1 >= 0 and text[end - count - 1] == "\\":
        count += 1
    return count


def _closed_by(text, char, start):
    """Whether ``text`` ends with ``char`` at an index past ``start`` that no
    backslash escapes."""
    return (
        len(text) > start
        and text[-1] == char
        and _trailing_backslashes(text, len(text) - 1) % 2 == 0
    )


def _token_text(token):
    """A token's source text, completed where the input ended inside it.

    The tokenizer accepts an unclosed string or URL, and an escape at the
    end of the input, when the input ends; written back as they were, they
    would swallow whatever the serialization puts after them. CSS Syntax 3
    gives them the values the closed forms have, so those are written."""
    text = token.source_text
    kind = token.type
    if kind == "string":
        if not _closed_by(text, text[0], 1):
            return serialize_string(token.value)
    elif kind == "url":
        if not _closed_by(text, ")", 0):
            return serialize_url(token.value)
    elif kind == "bad-url":
        if not _closed_by(text, ")", 0):
            if _trailing_backslashes(text, len(text)) % 2:
                text = text[:-1]
            return text + ")"
    elif (
        kind not in ("delim", "bad-string", "whitespace")
        and text.endswith("\\")
        and _trailing_backslashes(text, len(text)) % 2
    ):
        # An escape at the end of the input is U+FFFD.
        return text[:-1] + "\ufffd"
    return text


def _trimmed(items):
    """``items`` without leading and trailing whitespace tokens (and the
    parse-error markers that write nothing)."""
    start = 0
    end = len(items)
    while start < end and (
        isinstance(items[start], parser.ParseError)
        or (_is_token(items[start]) and items[start].type == "whitespace")
    ):
        start += 1
    while end > start and (
        isinstance(items[end - 1], parser.ParseError)
        or (_is_token(items[end - 1]) and items[end - 1].type == "whitespace")
    ):
        end -= 1
    return items[start:end]


def _is_token(component):
    return not isinstance(component, (parser.SimpleBlock, parser.Function))


def component_values_text(items, *, trim=False):
    """Serialize component values, inserting ``/**/`` where CSS Syntax 3
    requires it.

    Tokens keep their exact source text, so a value that came from one
    source round-trips as written. Two adjacent tokens that would
    re-tokenize differently (a computed custom property after ``var()``
    substitution, or a source that separated them with a comment, which the
    tokenizer dropped) get the empty comment between them. Iterative, so
    nesting is no limit.

    The text is always closed: a block or function the input ended inside
    gets its closing bracket, an unclosed string or URL its closing
    character, an escape at the very end its U+FFFD, and a bad string or a
    lone ``\\`` keeps the newline that ended it, so text written after
    the value cannot be swallowed by it. ``trim=True`` leaves out leading
    and trailing whitespace tokens (never the space of an escape, as
    ``str.strip`` would).

    While an imported sheet is inlined, a relative URL (a ``url(...)``
    token, or a string directly inside ``url()``, ``src()`` or
    ``image-set()``) is rewritten against the imported sheet's URL, so it
    still names the same resource from the importing sheet.
    """
    items = list(items)
    if trim:
        items = _trimmed(items)
    base = _URL_BASE.get()
    parts = []
    # A bad string or a "\\" delim was written and the newline that ended
    # it in the source is still owed.
    newline_owed = False
    # Frames are [items, position, closing text, trailing pair key]. The
    # trailing key is the last token written in this frame, or None after a
    # bracket, a whitespace token or the start. A fifth item says whether the
    # frame's direct string arguments are URLs.
    stack = [[items, 0, None, None, False]]
    while stack:
        frame = stack[-1]
        items, position, closing, trailing, url_strings = frame
        if position >= len(items):
            stack.pop()
            if closing is not None:
                if newline_owed:
                    parts.append("\n")
                    newline_owed = False
                parts.append(closing)
                if stack:
                    stack[-1][3] = None
            continue
        frame[1] += 1
        component = items[position]
        if isinstance(component, parser.ParseError):
            continue
        if newline_owed and not (
            _is_token(component)
            and component.type == "whitespace"
            and component.source_text.startswith("\n")
        ):
            parts.append("\n")
            frame[3] = trailing = None
        newline_owed = False
        if isinstance(component, parser.SimpleBlock):
            parts.append(component.type[0])
            frame[3] = None
            stack.append([list(component.content), 0, component.type[1], None, False])
        elif isinstance(component, parser.Function):
            parts.append(component.name_source_text)
            parts.append("(")
            frame[3] = None
            stack.append(
                [
                    list(component.arguments),
                    0,
                    ")",
                    None,
                    base is not None
                    and _ascii_lower(component.name) in _URL_STRING_FUNCTIONS,
                ]
            )
        else:
            if component.type == "whitespace":
                frame[3] = None
                parts.append(component.source_text)
                continue
            key = _pair_key(component)
            if trailing is not None and key in _NEEDS_COMMENT.get(trailing, ()):
                parts.append("/**/")
            text = _token_text(component)
            if base is not None:
                if component.type == "url":
                    rebased = _rebased_url(component.value, base)
                    if rebased != component.value:
                        text = serialize_url(rebased)
                elif component.type == "string" and url_strings:
                    rebased = _rebased_url(component.value, base)
                    if rebased != component.value:
                        text = serialize_string(rebased)
            parts.append(text)
            frame[3] = key
            if component.type == "bad-string" or (
                component.type == "delim" and component.value == "\\"
            ):
                newline_owed = True
    if newline_owed:
        parts.append("\n")
    return "".join(parts)


# -- Selectors -------------------------------------------------------------------

# The first spelling of each no-argument pseudo-class filter, used when a
# compound records no source name: a hand-built compound, or one of the
# implicit ``&`` compounds that ``parse_relative_complex`` prepends.
_CANONICAL_PSEUDO_NAMES = {}
for _name, _filter in selectors._SIMPLE_PSEUDO_CLASSES.items():
    _CANONICAL_PSEUDO_NAMES.setdefault(_filter, _name)


def serialize_selector(selector: selectors.Selector | selectors.ComplexSelector) -> str:
    """CSSOM's "serialize a group of selectors" over a compiled selector.

    ``selector`` is a :class:`~fastenough.css.selectors.Selector` (the list
    is joined with ``, ``) or one
    :class:`~fastenough.css.selectors.ComplexSelector`. Compounds are
    written in order with a single space around every combinator (one space
    for the descendant), identifiers and strings through the CSSOM idioms,
    ``An+B`` through CSS Syntax 3's rule, and every pseudo-class through the
    name as written (``_Compound.filter_sources``), so ``:first-child`` and
    ``:-webkit-autofill`` keep their spellings and a type selector or an
    attribute name keeps its case.

    A nested rule's selector serializes absolutized, per CSS Nesting's
    ``cssom``: the implicit ``&`` that ``compile_relative`` inserted is
    written out, so ``> .foo`` becomes ``& > .foo`` and ``.foo`` becomes
    ``& .foo``, while a written ``&`` stays ``&``. Items a forgiving
    ``:is()``/``:where()`` list dropped at parse time are not serialized:
    Selectors 4 makes them disappear from the selector's meaning, and a
    browser's ``selectorText`` shows the surviving items only. An
    ``<An+B>`` spelling is not kept: ``:nth-child(odd)`` serializes as
    ``:nth-child(2n+1)`` and ``:nth-child(0n+5)`` as ``:nth-child(5)``,
    which is what the Syntax rule and browsers produce. A ``:heading(...)``
    argument serializes its levels sorted (the parse keeps a set), and an
    attribute value always serializes as a string, with the ``s`` flag
    dropped because CSSOM defines only the ``i`` flag's serialization.
    """
    if isinstance(selector, selectors.ComplexSelector):
        return _complex_text(selector)
    return ", ".join(_complex_text(item) for item in selector.selectors)


def _complex_text(selector):
    """CSSOM's "serialize a selector": one complex selector."""
    parts = []
    last = len(selector.compounds) - 1
    start = 1 if selector.implicit_scope else 0
    if start:
        combinator = selector.combinators[0]
        if combinator != " ":
            parts.append(f"{combinator} ")
    for index in range(start, last + 1):
        compound = selector.compounds[index]
        # Only the last compound can carry the pseudo-element, and it is
        # written inside that compound's text, where the parser put it.
        parts.append(
            _compound_text(
                compound,
                selector.pseudo_element if index == last else None,
                selector.pseudo_argument,
            )
        )
        if index != last:
            combinator = selector.combinators[index]
            parts.append(combinator if combinator == " " else f" {combinator} ")
    return "".join(parts)


def _compound_text(compound, pseudo_element=None, pseudo_argument=None):
    """CSSOM's "serialize a selector" over one compound.

    A type selector keeps its written case (``_Compound.type_name_case``) and
    its namespace prefix; a default namespace nothing was written for adds no
    text. The compound's pseudo-element, when it has one, is written as ``::``
    plus its name between the originating element's simple selectors and the
    user action pseudo-classes that follow it (CSSOM: "append '::' followed
    by the name"; the legacy ``:before`` spelling therefore comes back as
    ``::before``, and an unknown ``::-webkit-`` name is already lowercase,
    as Selectors 4 §3.9 requires).
    """
    parts = []
    sources = compound.filter_sources
    states = []
    prefix = ""
    for index, item in enumerate(compound.filters):
        source = sources[index] if index < len(sources) else None
        if isinstance(item, selectors._Nesting):
            parts.append("&")
        elif item[0] == "ns":
            if source is not None:
                prefix = _namespace_prefix(source)
        elif item[0] == "pseudo-state":
            # A user action pseudo-class after the pseudo-element keeps its
            # place after it, as written.
            states.append(_filter_text(item, source))
        elif not (item[0] == "never" and item[1] == "pseudo"):
            parts.append(_filter_text(item, source))
    if compound.type_name == "*":
        parts.insert(0, prefix + "*")
    elif compound.type_name is not None:
        case = compound.type_name_case
        name = case if case is not None else compound.type_name
        parts.insert(0, prefix + serialize_identifier(name))
    if pseudo_element is not None:
        parts.append(_pseudo_element_text(pseudo_element, pseudo_argument))
    parts.extend(states)
    return "".join(parts)


def _namespace_prefix(prefix):
    if prefix in ("", "*"):
        return prefix + "|"
    return serialize_identifier(prefix) + "|"


def _pseudo_element_text(name, argument):
    if name.startswith("highlight("):
        return f"::highlight({serialize_identifier(name[10:-1])})"
    if argument is None:
        return "::" + serialize_identifier(name)
    value, trailing = argument
    if name == "slotted":
        text = f"::slotted({_complex_text(value)})"
    else:
        text = f"::part({' '.join(serialize_identifier(part) for part in value)})"
    for item, source in trailing:
        if item[0] == "::":
            text += "::" + serialize_identifier(item[1])
        else:
            text += _filter_text(item, source)
    return text


def _pseudo_name(item, source):
    """A pseudo-class's name: as written, else its canonical spelling."""
    if source is not None:
        return source
    if item[0] == "pseudo-state":
        return item[1]
    canonical = _CANONICAL_PSEUDO_NAMES.get(item)
    if canonical is not None:
        return canonical
    if item[0] == "webkit-any":
        return "-webkit-any"
    if item[0] == "custom-state":
        return "state"
    if item[0] in ("nth", "nth-of"):
        return item[1]
    return item[0]


def _nth_text(a, b):
    """CSS Syntax 3's "serialize an <An+B> value"."""
    if a == 0:
        return str(b)
    if a == 1:
        text = "n"
    elif a == -1:
        text = "-n"
    else:
        text = f"{a}n"
    if b > 0:
        return text + "+" + str(b)
    if b < 0:
        return text + str(b)
    return text


def _filter_text(item, source):
    """CSSOM's "serialize a simple selector" over one filter."""
    if isinstance(item, selectors._Nesting):
        return "&"
    kind = item[0]
    if kind == "id":
        return "#" + serialize_identifier(item[1])
    if kind == "class":
        return "." + serialize_identifier(item[1])
    if kind in ("attr", "ns-attr"):
        # CSSOM: "[" + the name as an identifier + the operator + the value
        # as a string, " i" when the case-insensitivity flag is present (the
        # "s" spelling is the default and is not kept).
        name_case = item[2] if item[2] is not None else item[1]
        text = "[" + serialize_identifier(name_case)
        if kind == "ns-attr":
            text = "[" + _namespace_prefix(item[6]) + text[1:]
        if item[3] is not None:
            text += item[3] + serialize_string(item[4])
        if item[5]:
            text += " i"
        return text + "]"
    if kind == "never":
        name = source if source is not None else item[1]
        if item[2] is None:
            return ":" + name
        return f":{name}({_complex_text(item[2])})"
    name = _pseudo_name(item, source)
    if kind == "lang":
        ranges = ", ".join(
            serialize_string(value) if quoted else serialize_identifier(value)
            for value, quoted in item[1]
        )
        return f":{name}({ranges})"
    if kind in ("dir", "custom-state"):
        return f":{name}({serialize_identifier(item[1])})"
    if kind == "webkit-any":
        return f":{name}({_group_text(item[1])})"
    if kind == "nth":
        # ":first-child" and its kin are argument-less spellings of an nth
        # filter; a source (or canonical name) that differs from the
        # filter's own function name takes no argument.
        if name.lower() != item[1]:
            return ":" + name
        return f":{name}({_nth_text(item[2], item[3])})"
    if kind == "nth-of":
        return f":{name}({_nth_text(item[2], item[3])} of " + _group_text(item[4]) + ")"
    if kind in selectors._LOGICAL_FUNCTIONS:
        return f":{name}({_group_text(item[1])})"
    if kind == "has":
        return f":{name}({_has_items_text(item[1])})"
    if kind == "heading":
        if item[1] is None:
            return ":" + name
        return f":{name}({', '.join(str(level) for level in sorted(item[1]))})"
    return ":" + name


def _group_text(selectors_):
    """A comma-separated group of complex selectors."""
    return ", ".join(_complex_text(selector) for selector in selectors_)


def _has_items_text(items):
    """:has() items: a leading ``>``, ``+`` or ``~`` and a space, or nothing
    for the descendant combinator."""
    return ", ".join(
        ("" if combinator == " " else combinator + " ") + _complex_text(selector)
        for combinator, selector in items
    )


# -- Values ---------------------------------------------------------------------


def _custom_text(value, computed):
    """The text of a custom property value: a component tuple or a keyword."""
    if isinstance(value, str):
        # One of the five CSS-wide keywords, already lowercased.
        return value
    if computed:
        # Substitution can place tokens from different sources next to each
        # other, so the comment rule applies.
        return component_values_text(value, trim=True)
    # A specified value came from one source, so its own text round-trips.
    return _value_text(value, trim=True)


def _family_text(family):
    """One ``font-family`` entry, following css-fonts-4's quoting rules."""
    if isinstance(family, values.GenericFamily):
        return serialize_identifier(family.keyword)
    words = family.split(" ")
    if (
        # An empty word means an empty name or a space that is not a single
        # separator (leading, trailing or doubled), which only a string keeps.
        all(words)
        and all(serialize_identifier(word) == word for word in words)
        and _ascii_lower(words[0]) not in properties._GENERIC_FAMILIES
        and _ascii_lower(words[0]) not in properties._SYSTEM_FONT_NAMES
        and not any(
            _ascii_lower(word) in properties._CUSTOM_IDENT_EXCLUDED for word in words
        )
    ):
        # Every word is a plain identifier and the parser's unquoted-name
        # rule accepts the sequence (no generic or system keyword first, no
        # CSS-wide keyword or ``default`` anywhere), so it reads unquoted.
        return family
    return serialize_string(family)


def _ascii_lower(text):
    return text.lower() if text.isascii() else text


_TEXT_DECORATION_LINE_ORDER = ("underline", "overline", "line-through")

# Properties whose computed value is a bare number, not pixels: every
# other int/float in a ComputedStyle is a resolved pixel length.
_NUMBER_VALUED = frozenset(
    {
        "font-weight",
        "opacity",
        "fill-opacity",
        "stroke-opacity",
        "stop-opacity",
        "flood-opacity",
        "stroke-miterlimit",
        "z-index",
        "order",
        "flex-grow",
        "flex-shrink",
        "shape-image-threshold",
    }
)


def _cursor_text(value):
    """The text of a ``cursor`` value: the images with their hotspots,
    then the keyword, joined with ``, ``."""
    segments, keyword = value
    parts = []
    for items, x, y in segments:
        text = component_values_text(items, trim=True)
        if x is not None:
            # A hotspot coordinate is a number or a math function.
            text += f" {_single_value_text(x)} {_single_value_text(y)}"
        parts.append(text)
    parts.append(keyword)
    return ", ".join(parts)


def _radius_text(name, value, computed):
    """The text of one corner's ``(horizontal, vertical)`` pair: one value
    when both are equal, two in the horizontal, vertical order."""
    text = serialize_computed if computed else serialize_specified
    horizontal, vertical = value
    if _values_match(horizontal, vertical):
        return text(name, horizontal)
    return f"{text(name, horizontal)} {text(name, vertical)}"


def _shadow_text(name, value, *, computed, spread):
    """The text of a shadow list: each item with the color leading and
    the ``inset`` keyword trailing (the grammar spells ``<color>?`` first
    and ``inset?`` last), the zero blur omitted unless the spread needs
    it, and each item's lengths joined with single spaces."""
    items = []
    for shadow in value:
        lengths = shadow[:-2] if spread else shadow[:-1]
        color = shadow[-2] if spread else shadow[-1]
        inset = bool(spread and shadow[-1])
        text = (
            (lambda item: serialize_computed(name, item))
            if computed
            else _single_value_text
        )
        zero = 0.0 if computed else values.Length(0.0, "px")
        parts = []
        if not _values_match(color, "currentcolor"):
            parts.append(text(color))
        parts.append(text(lengths[0]))
        parts.append(text(lengths[1]))
        blur = lengths[2]
        has_spread = spread and not _values_match(lengths[3], zero)
        if not _values_match(blur, zero) or has_spread:
            parts.append(text(blur))
            if has_spread:
                parts.append(text(lengths[3]))
        if inset:
            parts.append("inset")
        items.append(" ".join(parts))
    return ", ".join(items)


def _transform_argument_text(argument, kind, computed):
    if isinstance(argument, values.Calc):
        return serialize_math_function(argument, computed=computed)
    if isinstance(argument, values.Length):
        return serialize_number(argument.value) + argument.unit
    if isinstance(argument, values.Angle):
        return serialize_number(argument.value) + argument.unit
    if isinstance(argument, values.Percentage):
        return serialize_number(argument.value) + "%"
    if isinstance(argument, str):
        return argument
    if isinstance(argument, float):
        if not computed:
            return serialize_number(argument)
        if kind == "angle":
            return serialize_number(argument) + "deg"
        if kind in ("length", "length-percentage", "perspective"):
            return serialize_number(argument) + "px"
        return serialize_number(argument)
    raise ValueError(f"cannot serialize transform argument {argument!r}")


def _transform_function_text(function, computed):
    parts = []
    for index, argument in enumerate(function.arguments):
        kind = values.transform_argument_kind(function.name, index)
        parts.append(_transform_argument_text(argument, kind, computed))
    return f"{function.name}({', '.join(parts)})"


def _transform_text(value, computed):
    return " ".join(_transform_function_text(function, computed) for function in value)


def _svg_path_text(value):
    data = " ".join(
        " ".join((command, *(serialize_number(number) for number in arguments)))
        for command, arguments in value.commands
    )
    return "path(" + serialize_string(data) + ")"


def _paint_order_text(value):
    default = ("fill", "stroke", "markers")
    order = value + tuple(item for item in default if item not in value)
    if order == default:
        return "normal"
    for count in (1, 2, 3):
        prefix = order[:count]
        if prefix + tuple(item for item in default if item not in prefix) == order:
            return " ".join(prefix)
    return " ".join(order)


def _transform_origin_text(value, computed):
    position, z = value
    text = _position_text(position, computed)
    if computed:
        if z != 0:
            text += " " + serialize_number(z) + "px"
    elif not (isinstance(z, values.Length) and z.unit == "px" and z.value == 0):
        text += " " + _single_value_text(z)
    return text


def _zero_length_percentage(value):
    if isinstance(value, (int, float)):
        return value == 0
    if isinstance(value, values.Length):
        # Only the default ``0px`` is omitted; ``0ch`` stays as written, so
        # specified serialization reparses to the same value.
        return value.unit == "px" and value.value == 0
    return False


def _translate_text(value, computed):
    x, y, z = value
    text = _length_percentage_text(x, computed)
    y_zero = _zero_length_percentage(y)
    z_zero = _zero_length_percentage(z)
    if not z_zero:
        return (
            text
            + " "
            + _length_percentage_text(y, computed)
            + " "
            + _length_percentage_text(z, computed)
        )
    if not y_zero:
        return text + " " + _length_percentage_text(y, computed)
    return text


def _number_text(value, computed):
    if isinstance(value, values.Calc):
        return serialize_math_function(value, computed=computed)
    if isinstance(value, values.Percentage):
        return serialize_number(value.value) + "%"
    return serialize_number(value)


def _rotate_text(value, computed):
    axis, angle = value
    angle_text = _angle_text(angle, computed)
    x, y, z = axis
    if isinstance(x, float) and isinstance(y, float) and isinstance(z, float):
        # Only a positive multiple of a principal axis is that axis: a
        # negative one turns the other way and a zero vector rotates nothing,
        # so both keep their numbers (the parser's ``canonical`` agrees).
        if x == 0 and y == 0 and z > 0:
            return angle_text
        if y == 0 and z == 0 and x > 0:
            return "x " + angle_text
        if x == 0 and z == 0 and y > 0:
            return "y " + angle_text
    return (
        _number_text(x, computed)
        + " "
        + _number_text(y, computed)
        + " "
        + _number_text(z, computed)
        + " "
        + angle_text
    )


def _scale_text(value, computed):
    first, second, third = value
    first_text = _number_text(first, computed)
    second_text = _number_text(second, computed)
    third_text = _number_text(third, computed)
    if _values_match(third, 1.0):
        if _values_match(first, second):
            return first_text
        return first_text + " " + second_text
    return first_text + " " + second_text + " " + third_text


def _aspect_ratio_text(value, computed):
    is_auto, first, second = value
    ratio = _number_text(first, computed) + " / " + _number_text(second, computed)
    return "auto " + ratio if is_auto else ratio


def _caret_color_text(value, computed):
    if value == "auto":
        return "auto"
    text = serialize_computed if computed else serialize_specified
    return " ".join(
        "auto" if item == "auto" else text("caret-color", item) for item in value
    )


def _text_overflow_text(value):
    return " ".join(
        serialize_string(item[1]) if isinstance(item, tuple) else item for item in value
    )


_TRANSITION_ANIMATION_LONGHANDS = frozenset(
    {
        "transition-property",
        "transition-duration",
        "transition-timing-function",
        "transition-delay",
        "transition-behavior",
        "animation-name",
        "animation-duration",
        "animation-timing-function",
        "animation-delay",
        "animation-iteration-count",
        "animation-direction",
        "animation-fill-mode",
        "animation-play-state",
        "animation-composition",
    }
)

_KEYFRAMES_RESERVED_IDENTS = frozenset(
    {"none", "default", "initial", "inherit", "unset", "revert", "revert-layer"}
)


def _is_plain_identifier(text):
    """Whether ``text`` tokenizes as exactly one ident spelling itself."""
    if not text:
        return False
    tokens = [
        token
        for token in tokenizer.tokenize(text)
        if not isinstance(token, tokenizer.WhitespaceToken)
    ]
    return (
        len(tokens) == 1
        and isinstance(tokens[0], tokenizer.IdentToken)
        and tokens[0].value == text
    )


def _keyframes_name_text(name):
    """A ``<keyframes-name>`` as CSSOM serializes it: an identifier unless
    it is a disallowed keyword (``none`` or a CSS-wide keyword), which must
    be written as a string (CSS Animations 1 section 3)."""
    if _ascii_lower(name) not in _KEYFRAMES_RESERVED_IDENTS and _is_plain_identifier(
        name
    ):
        return serialize_identifier(name)
    return serialize_string(name)


def _easing_text(value, computed):
    """One specified or computed ``<easing-function>``."""
    if isinstance(value, str):
        return value
    if isinstance(value, values.CubicBezier):
        arguments = ", ".join(
            serialize_number(item) for item in (value.x1, value.y1, value.x2, value.y2)
        )
        return f"cubic-bezier({arguments})"
    if isinstance(value, values.Steps):
        if value.position in ("end", "jump-end"):
            return f"steps({value.count})"
        return f"steps({value.count}, {value.position})"
    if isinstance(value, values.LinearEasing):
        points = []
        for output, input_ in value.points:
            text = serialize_number(output)
            if input_ is not None:
                text += " " + serialize_number(input_) + "%"
            points.append(text)
        return "linear(" + ", ".join(points) + ")"
    raise ValueError(f"cannot serialize easing function {value!r}")


def _time_text(value, computed):
    """One specified or computed ``<time>``; a computed time is seconds."""
    if isinstance(value, values.Time):
        return serialize_number(value.value) + value.unit
    if isinstance(value, values.Calc):
        return serialize_math_function(value, computed=computed)
    if isinstance(value, float):
        return serialize_number(value) + "s"
    raise ValueError(f"cannot serialize time {value!r}")


def _time_or_auto_text(value, computed):
    if value == "auto":
        return "auto"
    return _time_text(value, computed)


def _number_or_calc_text(value, computed):
    if isinstance(value, values.Calc):
        return serialize_math_function(value, computed=computed)
    return serialize_number(value)


def _transition_animation_list_text(name, value, computed):
    """One comma-separated transition or animation longhand list."""
    if name == "transition-property":
        return ", ".join(serialize_identifier(item) for item in value)
    if name in ("transition-duration", "transition-delay", "animation-delay"):
        return ", ".join(_time_text(item, computed) for item in value)
    if name == "animation-duration":
        return ", ".join(_time_or_auto_text(item, computed) for item in value)
    if name in ("transition-timing-function", "animation-timing-function"):
        return ", ".join(_easing_text(item, computed) for item in value)
    if name == "animation-name":
        return ", ".join(
            "none" if item is None else _keyframes_name_text(item) for item in value
        )
    if name == "animation-iteration-count":
        return ", ".join(
            "infinite" if item == "infinite" else _number_or_calc_text(item, computed)
            for item in value
        )
    return ", ".join(value)


def _will_change_text(value):
    parts = []
    for item in value:
        if item in ("scroll-position", "contents"):
            parts.append(item)
        else:
            parts.append(serialize_identifier(item))
    return ", ".join(parts)


_BASIC_SHAPE_TYPES = (
    values.InsetShape,
    values.RectShape,
    values.XywhShape,
    values.CircleShape,
    values.EllipseShape,
    values.PolygonShape,
    values.PathShape,
    values.BasicShapeBox,
)
_SCROLL_VALUE_TYPES = (
    values.OverflowClipMargin,
    values.ScrollSnapType,
    values.ScrollSnapAlign,
    values.ScrollbarColor,
)


def _scroll_value_text(value, *, computed):
    if isinstance(value, values.OverflowClipMargin):
        return _overflow_clip_margin_text(value, computed=computed)
    if isinstance(value, values.ScrollSnapType):
        return (
            value.axis
            if value.strictness == "proximity"
            else f"{value.axis} {value.strictness}"
        )
    if isinstance(value, values.ScrollSnapAlign):
        return (
            value.block
            if value.block == value.inline
            else f"{value.block} {value.inline}"
        )
    if computed:
        return (
            f"{serialize_computed('color', value.thumb)}"
            f" {serialize_computed('color', value.track)}"
        )
    return f"{_single_value_text(value.thumb)} {_single_value_text(value.track)}"


def _collapse_four_texts(texts):
    t, r, b, l = texts
    if t == r == b == l:
        return t
    if t == b and r == l:
        return f"{t} {r}"
    if r == l:
        return f"{t} {r} {b}"
    return f"{t} {r} {b} {l}"


def _shape_radii_text(radii, *, computed):
    hs = [_length_percentage_text(rx, computed=computed) for rx, _ in radii]
    vs = [_length_percentage_text(ry, computed=computed) for _, ry in radii]
    if hs == vs:
        return _collapse_four_texts(hs)
    return f"{_collapse_four_texts(hs)} / {_collapse_four_texts(vs)}"


def _is_center_position(pos, *, computed):
    return (
        isinstance(pos.x, values.Percentage)
        and pos.x.value == 50.0
        and isinstance(pos.y, values.Percentage)
        and pos.y.value == 50.0
    )


def _basic_shape_text(value, *, computed):
    if isinstance(value, values.BasicShapeBox):
        return f"{_basic_shape_text(value.shape, computed=computed)} {value.box}"
    if isinstance(value, values.InsetShape):
        edges = _collapse_four_texts(
            [
                _length_percentage_text(v, computed=computed)
                for v in (value.top, value.right, value.bottom, value.left)
            ]
        )
        if value.radii is not None:
            return f"inset({edges} round {_shape_radii_text(value.radii, computed=computed)})"
        return f"inset({edges})"
    if isinstance(value, values.RectShape):
        edges = " ".join(
            "auto" if v == "auto" else _length_percentage_text(v, computed=computed)
            for v in (value.top, value.right, value.bottom, value.left)
        )
        if value.radii is not None:
            return f"rect({edges} round {_shape_radii_text(value.radii, computed=computed)})"
        return f"rect({edges})"
    if isinstance(value, values.XywhShape):
        edges = " ".join(
            _length_percentage_text(v, computed=computed)
            for v in (value.x, value.y, value.width, value.height)
        )
        if value.radii is not None:
            return f"xywh({edges} round {_shape_radii_text(value.radii, computed=computed)})"
        return f"xywh({edges})"
    if isinstance(value, values.CircleShape):
        parts = []
        if value.radius != "closest-side":
            parts.append(
                value.radius
                if isinstance(value.radius, str)
                else _length_percentage_text(value.radius, computed=computed)
            )
        if not _is_center_position(value.position, computed=computed):
            parts.append("at " + _position_text(value.position, computed=computed))
        return "circle(" + " ".join(parts) + ")"
    if isinstance(value, values.EllipseShape):
        parts = []
        if not (value.rx == "closest-side" and value.ry == "closest-side"):
            parts.append(
                value.rx
                if isinstance(value.rx, str)
                else _length_percentage_text(value.rx, computed=computed)
            )
            parts.append(
                value.ry
                if isinstance(value.ry, str)
                else _length_percentage_text(value.ry, computed=computed)
            )
        if not _is_center_position(value.position, computed=computed):
            parts.append("at " + _position_text(value.position, computed=computed))
        return "ellipse(" + " ".join(parts) + ")"
    if isinstance(value, values.PolygonShape):
        pts = ", ".join(
            f"{_length_percentage_text(x, computed=computed)} {_length_percentage_text(y, computed=computed)}"
            for x, y in value.points
        )
        if value.fill_rule == "evenodd":
            return f"polygon(evenodd, {pts})"
        return f"polygon({pts})"
    if isinstance(value, values.PathShape):
        if value.fill_rule == "evenodd":
            return f"path(evenodd, {serialize_string(value.path)})"
        return f"path({serialize_string(value.path)})"
    raise ValueError(f"cannot serialize shape {value!r}")


def _overflow_clip_margin_text(value, *, computed):
    length_text = _length_percentage_text(value.length, computed=computed)
    is_zero = (isinstance(value.length, float) and value.length == 0.0) or (
        isinstance(value.length, values.Length)
        and value.length.value == 0.0
        and value.length.unit == "px"
    )
    if value.box == "padding-box":
        return length_text
    if is_zero:
        return value.box
    return f"{value.box} {length_text}"


def _single_value_text(value):
    """The text of one non-tuple specified value, by its type."""
    if isinstance(value, str):
        # A keyword, including the CSS-wide ones and "currentcolor".
        return value
    if isinstance(value, values.Length):
        return serialize_number(value.value) + value.unit
    if isinstance(value, values.Percentage):
        return serialize_number(value.value) + "%"
    if isinstance(value, values.Time):
        return serialize_number(value.value) + value.unit
    if isinstance(value, values.Flex):
        return serialize_number(value.value) + "fr"
    if isinstance(value, values.Number):
        return serialize_number(value.value)
    if isinstance(value, (int, float)):
        return serialize_number(value)
    if isinstance(value, values.Color):
        return values.serialize_color(value)
    if isinstance(value, values.MODERN_COLOR_TYPES):
        return values.serialize_color(value)
    if isinstance(value, values.Calc):
        return serialize_math_function(value)
    if isinstance(value, values.MarkerString):
        return serialize_string(value.value)
    if isinstance(value, values.ContentWithAlt):
        return _content_with_alt_text(value, computed=False)
    if isinstance(value, _SCROLL_VALUE_TYPES):
        return _scroll_value_text(value, computed=False)
    if isinstance(value, _BASIC_SHAPE_TYPES):
        return _basic_shape_text(value, computed=False)
    if isinstance(value, properties.PendingSubstitution):
        # The CSSOM rule (getPropertyValue): a longhand holds the pending
        # value's component values only when it was declared on the longhand
        # itself; from a shorthand it holds nothing to say.
        raise TypeError("PendingSubstitution needs the property name")
    raise ValueError(f"cannot serialize value {value!r}")


def _content_item_text(item, *, computed=False):
    """The text of one ``content`` list item."""
    if isinstance(item, str):
        # A <string>.
        return serialize_string(item)
    if isinstance(item, values.QuoteKeyword):
        return item.keyword
    if isinstance(item, values.AttrValue):
        return "attr(" + serialize_identifier(item.name) + ")"
    if isinstance(item, values.CounterValue):
        name = serialize_identifier(item.name)
        if item.style == "decimal":
            return f"counter({name})"
        return f"counter({name}, {serialize_identifier(item.style)})"
    if isinstance(item, values.CountersValue):
        name = serialize_identifier(item.name)
        sep = serialize_string(item.separator)
        if item.style == "decimal":
            return f"counters({name}, {sep})"
        return f"counters({name}, {sep}, {serialize_identifier(item.style)})"
    if isinstance(item, values.IMAGE_TYPES):
        return _image_text(item, computed)
    raise ValueError(f"cannot serialize content item {item!r}")


def _content_text(value, *, computed):
    """The text of a ``content`` list, specified or computed."""
    if computed and any(isinstance(item, values.AttrValue) for item in value):
        # The cascade resolves attr() to the attribute's text (the empty
        # string when missing), so a computed value never holds one.
        raise ValueError("a computed content value holds no attr()")
    return " ".join(_content_item_text(item, computed=computed) for item in value)


def _content_with_alt_text(value, *, computed):
    """The text of a ``content`` value with ``/ <alt-text>``."""
    if computed and (
        any(isinstance(item, values.AttrValue) for item in value.items)
        or any(isinstance(item, values.AttrValue) for item in value.alt)
    ):
        raise ValueError("a computed content value holds no attr()")
    left = " ".join(_content_item_text(item, computed=computed) for item in value.items)
    right = " ".join(_content_item_text(item, computed=computed) for item in value.alt)
    return f"{left} / {right}"


def _filter_list_text(value, *, computed):
    """The text of a ``filter`` or ``backdrop-filter`` value list."""
    parts = []
    for item in value:
        if isinstance(item, values.URL):
            parts.append(_url_text(item))
            continue
        name = item.name
        args = item.arguments
        if not args:
            parts.append(f"{name}()")
        elif name == "blur":
            arg = args[0]
            arg_text = (
                serialize_number(arg) + "px" if computed else _single_value_text(arg)
            )
            parts.append(f"blur({arg_text})")
        elif name == "hue-rotate":
            arg = args[0]
            if computed:
                arg_text = serialize_number(arg) + "deg"
            elif isinstance(arg, values.Calc):
                arg_text = serialize_math_function(arg, computed=False)
            else:
                arg_text = _angle_text(arg, False)
            parts.append(f"hue-rotate({arg_text})")
        elif name == "drop-shadow":
            ox, oy, blur, color = args
            if computed:
                parts.append(
                    f"drop-shadow({values.serialize_color(color)} "
                    f"{serialize_number(ox)}px {serialize_number(oy)}px "
                    f"{serialize_number(blur)}px)"
                )
            else:
                shadow_parts = []
                if not _values_match(color, "currentcolor"):
                    shadow_parts.append(_single_value_text(color))
                shadow_parts.append(_single_value_text(ox))
                shadow_parts.append(_single_value_text(oy))
                if not _values_match(blur, values.Length(0.0, "px")):
                    shadow_parts.append(_single_value_text(blur))
                parts.append(f"drop-shadow({' '.join(shadow_parts)})")
        else:
            arg = args[0]
            arg_text = serialize_number(arg) if computed else _single_value_text(arg)
            parts.append(f"{name}({arg_text})")
    return " ".join(parts)


def _counter_reset_text(value, *, computed):
    parts = []
    for name, val, is_reversed in value:
        ident = serialize_identifier(name)
        head = f"reversed({ident})" if is_reversed else ident
        if val is None:
            parts.append(head)
        else:
            val_text = (
                serialize_number(val)
                if computed or not isinstance(val, values.Calc)
                else serialize_math_function(val, computed=False)
            )
            parts.append(f"{head} {val_text}")
    return " ".join(parts)


def _counter_pairs_text(value, *, computed):
    parts = []
    for name, val in value:
        ident = serialize_identifier(name)
        val_text = (
            serialize_number(val)
            if computed or not isinstance(val, values.Calc)
            else serialize_math_function(val, computed=False)
        )
        parts.append(f"{ident} {val_text}")
    return " ".join(parts)


def _font_variant_alternates_text(value):
    parts = []
    for item in value:
        if item == "historical-forms":
            parts.append("historical-forms")
        else:
            fname, names = item
            args = ", ".join(serialize_identifier(n) for n in names)
            parts.append(f"{fname}({args})")
    return " ".join(parts)


def _font_feature_settings_text(value, *, computed):
    parts = []
    for tag, val in value:
        tag_text = serialize_string(tag)
        if val == 1 and not isinstance(val, values.Calc):
            parts.append(tag_text)
        elif computed:
            parts.append(f"{tag_text} {serialize_number(val)}")
        else:
            parts.append(f"{tag_text} {_single_value_text(val)}")
    return ", ".join(parts)


def _font_variation_settings_text(value, *, computed):
    parts = []
    for tag, val in value:
        tag_text = serialize_string(tag)
        val_text = serialize_number(val) if computed else _single_value_text(val)
        parts.append(f"{tag_text} {val_text}")
    return ", ".join(parts)


def _font_size_adjust_text(value, *, computed):
    metric, val = value
    if val == "from-font":
        val_text = "from-font"
    elif computed:
        val_text = serialize_number(val)
    else:
        val_text = _single_value_text(val)
    if metric == "ex-height":
        return val_text
    return f"{metric} {val_text}"


def _quotes_text(value):
    """The text of a ``quotes`` list: each pair as two strings."""
    return " ".join(serialize_string(string) for pair in value for string in pair)


# -- Images and positions --------------------------------------------------------


def _url_text(url):
    """A ``url()`` value; an inlined import rebases its relative URL."""
    base = _URL_BASE.get()
    href = _rebased_url(url.value, base) if base is not None else url.value
    return serialize_url(href)


def _length_percentage_text(value, computed):
    """One computed or specified ``<length-percentage>``."""
    if isinstance(value, values.Length):
        return serialize_number(value.value) + value.unit
    if isinstance(value, values.Percentage):
        return serialize_number(value.value) + "%"
    if isinstance(value, values.Calc):
        return serialize_math_function(value, computed=computed)
    if isinstance(value, float):
        # A computed length-percentage resolves its lengths to pixels.
        return serialize_number(value) + "px"
    raise ValueError(f"cannot serialize length-percentage {value!r}")


def _position_axis_text(axis, computed):
    if isinstance(axis, str):
        # A specified keyword; a computed axis never holds one.
        return axis
    if isinstance(axis, tuple):
        edge, offset = axis
        return f"{edge} {_length_percentage_text(offset, computed)}"
    return _length_percentage_text(axis, computed)


def _position_text(position, computed):
    return (
        _position_axis_text(position.x, computed)
        + " "
        + _position_axis_text(position.y, computed)
    )


def _gradient_stop_position_text(position, *, angular, computed):
    if angular:
        if isinstance(position, values.Angle):
            return serialize_number(position.value) + position.unit
        if isinstance(position, values.Calc):
            return serialize_math_function(position, computed=computed)
        if isinstance(position, float):
            return serialize_number(position) + "deg"
        return _length_percentage_text(position, computed)
    return _length_percentage_text(position, computed)


def _color_stop_text(stop, *, angular, computed):
    color = stop.color
    text = values.serialize_color(color) if color != "currentcolor" else "currentcolor"
    if stop.positions:
        text += " " + " ".join(
            _gradient_stop_position_text(position, angular=angular, computed=computed)
            for position in stop.positions
        )
    return text


def _gradient_stops_text(stops, *, angular, computed):
    parts = []
    for stop in stops:
        if isinstance(stop, values.ColorStop):
            parts.append(_color_stop_text(stop, angular=angular, computed=computed))
        else:
            parts.append(
                _gradient_stop_position_text(
                    stop.position, angular=angular, computed=computed
                )
            )
    return ", ".join(parts)


def _angle_text(value, computed):
    if isinstance(value, values.Angle):
        return serialize_number(value.value) + value.unit
    if isinstance(value, values.Calc):
        return serialize_math_function(value, computed=computed)
    if isinstance(value, float):
        return serialize_number(value) + "deg"
    if isinstance(value, str):
        return value
    raise ValueError(f"cannot serialize angle {value!r}")


def _bg_size_text(item, computed):
    """One ``<bg-size>``: the shortest form, the second ``auto`` omitted."""
    if isinstance(item, str):
        return item
    width, height = item
    if width == "auto" and height == "auto":
        return "auto"
    if width == "auto":
        return "auto " + _length_percentage_text(height, computed)
    if height == "auto":
        return _length_percentage_text(width, computed)
    return (
        _length_percentage_text(width, computed)
        + " "
        + _length_percentage_text(height, computed)
    )


def _gradient_text(gradient, computed):
    if isinstance(gradient, values.LinearGradient):
        kind = "linear"
        parts = []
        if gradient.direction is not None:
            parts.append(_angle_text(gradient.direction, computed))
        repeating = gradient.repeating
    elif isinstance(gradient, values.RadialGradient):
        kind = "radial"
        parts = []
        if gradient.shape is not None:
            parts.append(gradient.shape)
        if gradient.size is not None:
            if isinstance(gradient.size, str):
                parts.append(gradient.size)
            else:
                parts.append(
                    " ".join(
                        _length_percentage_text(item, computed)
                        for item in gradient.size
                    )
                )
        if gradient.position is not None:
            parts.append("at " + _position_text(gradient.position, computed))
        repeating = gradient.repeating
    elif isinstance(gradient, values.ConicGradient):
        kind = "conic"
        parts = []
        if gradient.angle is not None:
            parts.append("from " + _angle_text(gradient.angle, computed))
        if gradient.position is not None:
            parts.append("at " + _position_text(gradient.position, computed))
        repeating = gradient.repeating
    else:
        raise TypeError(f"cannot serialize gradient {gradient!r}")
    if gradient.interpolation is not None:
        parts.append(gradient.interpolation)
    name = ("repeating-" if repeating else "") + kind + "-gradient"
    stops = _gradient_stops_text(
        gradient.stops, angular=kind == "conic", computed=computed
    )
    if parts:
        return f"{name}({' '.join(parts)}, {stops})"
    return f"{name}({stops})"


def _image_text(image, computed):
    if image == "none":
        return "none"
    if isinstance(image, values.URL):
        return _url_text(image)
    if isinstance(
        image,
        (values.LinearGradient, values.RadialGradient, values.ConicGradient),
    ):
        return _gradient_text(image, computed)
    if isinstance(image, values.ImageSet):
        options = ", ".join(
            _image_set_option_text(option, computed) for option in image.options
        )
        return f"image-set({options})"
    raise ValueError(f"cannot serialize image {image!r}")


def _image_set_option_text(option, computed):
    resolution = serialize_number(option.resolution) + option.unit
    if option.calc:
        resolution = f"calc({resolution})"
    text = f"{_image_text(option.image, computed)} {resolution}"
    if option.type is not None:
        text += f" type({serialize_string(option.type)})"
    return text


def _image_list_text(images, computed):
    return ", ".join(_image_text(image, computed) for image in images)


def _position_list_text(positions, computed):
    return ", ".join(_position_text(position, computed) for position in positions)


def _bg_size_list_text(sizes, computed):
    return ", ".join(_bg_size_text(size, computed) for size in sizes)


def _repeat_text(repeat):
    """One computed ``<repeat-style>`` pair, in its shortest form."""
    horizontal, vertical = repeat
    if horizontal == vertical:
        return horizontal
    if (horizontal, vertical) == ("repeat", "no-repeat"):
        return "repeat-x"
    if (horizontal, vertical) == ("no-repeat", "repeat"):
        return "repeat-y"
    return f"{horizontal} {vertical}"


def _repeat_list_text(repeats):
    return ", ".join(_repeat_text(repeat) for repeat in repeats)


def _keyword_list_text(items):
    return ", ".join(items)


def serialize_specified(name: str, value: Any) -> str:
    """The CSSOM serialization of one specified value.

    ``name`` is a longhand or custom property name (as
    :func:`~fastenough.css.properties.parse_declaration` returns) and
    ``value`` the specified value it produced. A ``PendingSubstitution``
    serializes as its source text when the declaration named ``name`` and as
    the empty string when a shorthand produced it. Raises ``ValueError`` for
    a name this engine does not know or a value of the wrong shape.
    """
    if isinstance(value, SVGPath) and name == "d":
        return _svg_path_text(value)
    if name.startswith("--"):
        return _custom_text(value, computed=False)
    # "all" stays one declaration in a block, so it serializes like one.
    if name not in properties.LONGHANDS and (
        name != "all" or not isinstance(value, str | properties.PendingSubstitution)
    ):
        raise ValueError(f"unknown property {name!r}")
    if isinstance(value, properties.PendingSubstitution):
        if value.property == name:
            return _value_text(value.value, trim=True)
        return ""
    if isinstance(value, values.GenericFamily):
        return serialize_identifier(value.keyword)
    if isinstance(value, _GRID_VALUE_TYPES):
        return _grid_value_text(value, computed=False)
    if isinstance(value, values.Position):
        return _position_text(value, computed=False)
    if isinstance(value, values.IMAGE_TYPES):
        return _image_text(value, computed=False)
    if isinstance(value, tuple):
        if name == "paint-order":
            return _paint_order_text(value)
        if name == "stroke-dasharray":
            return ", ".join(_single_value_text(item) for item in value)
        if (
            name in ("fill", "stroke", "marker-start", "marker-mid", "marker-end")
            and len(value) == 2
            and isinstance(value[0], values.URL)
        ):
            fallback = (
                ""
                if value[1] is None
                else " "
                + (
                    value[1]
                    if isinstance(value[1], str)
                    else values.serialize_color(value[1])
                )
            )
            return "url(" + serialize_string(value[0].value) + ")" + fallback
        if name in _TRANSITION_ANIMATION_LONGHANDS:
            return _transition_animation_list_text(name, value, computed=False)
        if name == "transform":
            return _transform_text(value, computed=False)
        if name == "transform-origin":
            return _transform_origin_text(value, computed=False)
        if name == "translate":
            return _translate_text(value, computed=False)
        if name == "rotate":
            return _rotate_text(value, computed=False)
        if name == "scale":
            return _scale_text(value, computed=False)
        if name == "aspect-ratio":
            return _aspect_ratio_text(value, computed=False)
        if name == "caret-color":
            return _caret_color_text(value, computed=False)
        if name == "text-overflow":
            return _text_overflow_text(value)
        if name == "will-change":
            return _will_change_text(value)
        if name == "color-scheme":
            return " ".join(serialize_identifier(item) for item in value)
        if name == "container-name":
            return " ".join(serialize_identifier(item) for item in value)
        if name == "font-family":
            return ", ".join(_family_text(family) for family in value)
        if name == "border-spacing":
            # The shortest form: one length when both are equal, as CSSOM's
            # "omit what does not change the meaning" gives.
            if value[0] == value[1]:
                return _single_value_text(value[0])
            return " ".join(_single_value_text(item) for item in value)
        if name == "content":
            return _content_text(value, computed=False)
        if name == "quotes":
            return _quotes_text(value)
        if name == "cursor":
            return _cursor_text(value)
        if name in ("background-image", "mask-image"):
            return _image_list_text(value, computed=False)
        if name == "mask-position":
            return _position_list_text(value, computed=False)
        if name in ("background-position-x", "background-position-y"):
            return ", ".join(_position_axis_text(axis, False) for axis in value)
        if name in ("background-size", "mask-size"):
            return _bg_size_list_text(value, computed=False)
        if name in ("background-repeat", "mask-repeat"):
            return _repeat_list_text(value)
        if name in (
            "background-attachment",
            "background-origin",
            "background-clip",
            "mask-mode",
            "mask-clip",
            "mask-origin",
            "mask-composite",
        ):
            return _keyword_list_text(value)
        if name.startswith("border-") and name.endswith("-radius"):
            return _radius_text(name, value, computed=False)
        if name == "box-shadow":
            return _shadow_text(name, value, computed=False, spread=True)
        if name == "text-shadow":
            return _shadow_text(name, value, computed=False, spread=False)
        if name == "grid-template-areas":
            return " ".join(serialize_string(row) for row in value)
        if name in ("grid-auto-columns", "grid-auto-rows"):
            return " ".join(_track_size_text(item, computed=False) for item in value)
        if name in ("filter", "backdrop-filter"):
            return _filter_list_text(value, computed=False)
        if name == "counter-reset":
            return _counter_reset_text(value, computed=False)
        if name in ("counter-increment", "counter-set"):
            return _counter_pairs_text(value, computed=False)
        if name in (
            "font-variant-ligatures",
            "font-variant-numeric",
            "font-variant-east-asian",
        ):
            return " ".join(value)
        if name == "font-variant-alternates":
            return _font_variant_alternates_text(value)
        if name == "font-feature-settings":
            return _font_feature_settings_text(value, computed=False)
        if name == "font-variation-settings":
            return _font_variation_settings_text(value, computed=False)
        if name == "font-size-adjust":
            return _font_size_adjust_text(value, computed=False)
        if name == "font-language-override":
            return serialize_string(value[0])
        raise ValueError(f"cannot serialize tuple {value!r} for {name!r}")
    if isinstance(value, frozenset):
        if name != "text-decoration-line":
            raise ValueError(f"cannot serialize set {value!r} for {name!r}")
        lines = [line for line in _TEXT_DECORATION_LINE_ORDER if line in value]
        return " ".join(lines) if lines else "none"
    return _single_value_text(value)


def serialize_computed(
    name: str, value: Any, *, color: values.Color | None = None
) -> str:
    """The serialization of one computed value, as ``ComputedStyle`` holds it.

    Computed lengths are ``Npx``, a ``line-height`` number is a bare number
    (a multiplier, not pixels), and a computed custom property goes through
    the comment rule, because ``var()`` substitution can join tokens that
    never sat next to each other in the source. This is the computed value,
    not the resolved value a browser's ``getComputedStyle`` would report.
    """
    if (
        name in ("fill", "stroke", "stop-color", "flood-color", "lighting-color")
        and value == "currentcolor"
        and color is not None
    ):
        value = color
    if isinstance(value, SVGPath) and name == "d":
        return _svg_path_text(value)
    if name.startswith("--"):
        return _custom_text(value, computed=True)
    if name not in properties.LONGHANDS:
        raise ValueError(f"unknown property {name!r}")
    if isinstance(value, values.Number):
        return serialize_number(value.value)
    if isinstance(value, bool):
        raise TypeError(f"cannot serialize {value!r} for {name!r}")
    if isinstance(value, (int, float)):
        if name in _NUMBER_VALUED:
            return serialize_number(value)
        return serialize_number(value) + "px"
    if isinstance(value, values.Length):
        # Not a computed shape, but writing it keeps the function total.
        return serialize_number(value.value) + value.unit
    if isinstance(value, values.Percentage):
        return serialize_number(value.value) + "%"
    if isinstance(value, values.Calc):
        return serialize_math_function(value, computed=True)
    if isinstance(value, _GRID_VALUE_TYPES):
        return _grid_value_text(value, computed=True)
    if isinstance(value, values.Position):
        return _position_text(value, computed=True)
    if isinstance(value, values.IMAGE_TYPES):
        return _image_text(value, computed=True)
    if isinstance(value, tuple):
        if name == "paint-order":
            return _paint_order_text(value)
        if name == "stroke-dasharray":
            return ", ".join(serialize_computed("stroke-width", item) for item in value)
        if (
            name in ("fill", "stroke", "marker-start", "marker-mid", "marker-end")
            and len(value) == 2
            and isinstance(value[0], values.URL)
        ):
            fallback = (
                ""
                if value[1] is None
                else " " + serialize_computed(name, value[1], color=color)
            )
            return "url(" + serialize_string(value[0].value) + ")" + fallback
        if name in _TRANSITION_ANIMATION_LONGHANDS:
            return _transition_animation_list_text(name, value, computed=True)
        if name == "transform":
            return _transform_text(value, computed=True)
        if name == "transform-origin":
            return _transform_origin_text(value, computed=True)
        if name == "translate":
            return _translate_text(value, computed=True)
        if name == "rotate":
            return _rotate_text(value, computed=True)
        if name == "scale":
            return _scale_text(value, computed=True)
        if name == "aspect-ratio":
            return _aspect_ratio_text(value, computed=True)
        if name == "caret-color":
            return _caret_color_text(value, computed=True)
        if name == "text-overflow":
            return _text_overflow_text(value)
        if name == "will-change":
            return _will_change_text(value)
        if name == "color-scheme":
            return " ".join(serialize_identifier(item) for item in value)
        if name == "container-name":
            return " ".join(serialize_identifier(item) for item in value)
        if name == "font-family":
            return ", ".join(_family_text(family) for family in value)
        if name == "border-spacing":
            if value[0] == value[1]:
                return serialize_computed("border-spacing", value[0])
            return " ".join(
                serialize_computed("border-spacing", item) for item in value
            )
        if name == "content":
            return _content_text(value, computed=True)
        if name == "quotes":
            return _quotes_text(value)
        if name == "cursor":
            # cursor computes as specified (only its URLs would become
            # absolute, and this engine resolves no URLs).
            return _cursor_text(value)
        if name in ("background-image", "mask-image"):
            return _image_list_text(value, computed=True)
        if name == "mask-position":
            return _position_list_text(value, computed=True)
        if name in ("background-position-x", "background-position-y"):
            return ", ".join(_position_axis_text(axis, True) for axis in value)
        if name in ("background-size", "mask-size"):
            return _bg_size_list_text(value, computed=True)
        if name in ("background-repeat", "mask-repeat"):
            return _repeat_list_text(value)
        if name in (
            "background-attachment",
            "background-origin",
            "background-clip",
            "mask-mode",
            "mask-clip",
            "mask-origin",
            "mask-composite",
        ):
            return _keyword_list_text(value)
        if name.startswith("border-") and name.endswith("-radius"):
            return _radius_text(name, value, computed=True)
        if name == "box-shadow":
            return _shadow_text(name, value, computed=True, spread=True)
        if name == "text-shadow":
            return _shadow_text(name, value, computed=True, spread=False)
        if name == "grid-template-areas":
            return " ".join(serialize_string(row) for row in value)
        if name in ("grid-auto-columns", "grid-auto-rows"):
            return " ".join(_track_size_text(item, computed=True) for item in value)
        if name in ("filter", "backdrop-filter"):
            return _filter_list_text(value, computed=True)
        if name == "counter-reset":
            return _counter_reset_text(value, computed=True)
        if name in ("counter-increment", "counter-set"):
            return _counter_pairs_text(value, computed=True)
        if name in (
            "font-variant-ligatures",
            "font-variant-numeric",
            "font-variant-east-asian",
        ):
            return " ".join(value)
        if name == "font-variant-alternates":
            return _font_variant_alternates_text(value)
        if name == "font-feature-settings":
            return _font_feature_settings_text(value, computed=True)
        if name == "font-variation-settings":
            return _font_variation_settings_text(value, computed=True)
        if name == "font-size-adjust":
            return _font_size_adjust_text(value, computed=True)
        if name == "font-language-override":
            return serialize_string(value[0])
        raise ValueError(f"cannot serialize tuple {value!r} for {name!r}")
    if isinstance(value, frozenset):
        return serialize_specified(name, value)
    if isinstance(value, str):
        # A keyword, including a defensive "currentcolor".
        return value
    if isinstance(value, values.Color):
        return values.serialize_color(value)
    if isinstance(value, values.MODERN_COLOR_TYPES):
        return values.serialize_color(value)
    if isinstance(value, values.GenericFamily):
        return serialize_identifier(value.keyword)
    if isinstance(value, values.MarkerString):
        return serialize_string(value.value)
    if isinstance(value, values.ContentWithAlt):
        return _content_with_alt_text(value, computed=True)
    if isinstance(value, _SCROLL_VALUE_TYPES):
        return _scroll_value_text(value, computed=True)
    if isinstance(value, _BASIC_SHAPE_TYPES):
        return _basic_shape_text(value, computed=True)
    raise ValueError(f"cannot serialize {value!r} for {name!r}")


# -- Math functions --------------------------------------------------------------


def _keyword_text(value, unit):
    """An infinity or NaN leaf: the draft's keyword form, times ``1`` in the
    canonical unit when the leaf is not a plain number.

    A percentage gets ``1%`` rather than the length unit its type hints at:
    the draft names ``px`` only for a plain ``<length>``, and ``1%`` is the
    form that reads back as the same tree.
    """
    if math.isnan(value):
        keyword = "NaN"
    elif value > 0:
        keyword = "infinity"
    else:
        keyword = "-infinity"
    if unit is None:
        return keyword
    return f"{keyword} * 1{unit}"


def _leaf_text(node, computed):
    """One numeric leaf of a calculation tree."""
    if isinstance(node, float):
        # A computed tree marks its resolved lengths and angles.
        unit = _resolved_unit(node) if computed else None
        if unit is not None:
            if not math.isfinite(node):
                return _keyword_text(node, unit)
            return serialize_number(node) + unit
        if not math.isfinite(node):
            return _keyword_text(node, None)
        return serialize_number(node)
    if isinstance(node, values.Percentage):
        if not math.isfinite(node.value):
            return _keyword_text(node.value, "%")
        return serialize_number(node.value) + "%"
    if isinstance(node, values.Flex):
        if not math.isfinite(node.value):
            return _keyword_text(node.value, "fr")
        return serialize_number(node.value) + "fr"
    if not math.isfinite(node.value):
        return _keyword_text(node.value, node.unit)
    return serialize_number(node.value) + node.unit


def _resolved_unit(node):
    """The unit of a resolved float in a computed tree, ``None`` for a number."""
    if isinstance(node, _calc.Px):
        return "px"
    return "deg" if isinstance(node, _calc.Deg) else None


def _sort_calc_children(children, computed):
    """The draft's "sort a calculation's children": the number first, then
    the percentage, then dimensions by unit, then the rest as written."""
    numbers = []
    percentages = []
    dimensions = []
    rest = []
    for child in children:
        if isinstance(child, tuple):
            rest.append(child)
        elif isinstance(child, float):
            if computed and _resolved_unit(child) is not None:
                dimensions.append(child)
            else:
                numbers.append(child)
        elif isinstance(child, values.Percentage):
            percentages.append(child)
        else:
            dimensions.append(child)
    dimensions.sort(
        key=lambda item: (
            "fr"
            if isinstance(item, values.Flex)
            else (
                item.unit
                if isinstance(item, (values.Length, values.Angle, values.Time))
                else _resolved_unit(item)
            )
        )
    )
    return numbers + percentages + dimensions + rest


def _negated(node):
    if isinstance(node, float):
        return type(node)(-node)
    if isinstance(node, values.Percentage):
        return values.Percentage(-node.value)
    if isinstance(node, values.Flex):
        return values.Flex(-node.value)
    if isinstance(node, values.Angle):
        return values.Angle(-node.value, node.unit)
    if isinstance(node, values.Time):
        return values.Time(-node.value, node.unit)
    return values.Length(-node.value, node.unit)


_GRID_VALUE_TYPES = (
    values.Flex,
    values.GridTrackList,
    values.GridSubgrid,
    values.GridLine,
    values.TrackMinMax,
    values.TrackFitContent,
)


def _grid_value_text(value, computed):
    """One top-level grid value (step 9f), behind a single type check so the
    other properties' serialization pays one ``isinstance`` for all six."""
    if isinstance(value, values.GridTrackList):
        return _track_list_text(value, computed)
    if isinstance(value, values.GridSubgrid):
        return _subgrid_text(value, computed)
    if isinstance(value, values.GridLine):
        return _grid_line_text(value, computed)
    return _track_size_text(value, computed)


def _track_breadth_text(value, computed):
    if isinstance(value, str):
        return value
    if isinstance(value, float):
        return serialize_number(value) + "px"
    if isinstance(value, values.Length):
        return serialize_number(value.value) + value.unit
    if isinstance(value, values.Percentage):
        return serialize_number(value.value) + "%"
    if isinstance(value, values.Flex):
        return serialize_number(value.value) + "fr"
    if isinstance(value, values.Calc):
        return serialize_math_function(value, computed=computed)
    raise ValueError(f"cannot serialize track breadth {value!r}")


def _track_size_text(value, computed):
    if isinstance(value, values.TrackMinMax):
        return (
            f"minmax({_track_breadth_text(value.min, computed)}, "
            f"{_track_breadth_text(value.max, computed)})"
        )
    if isinstance(value, values.TrackFitContent):
        return f"fit-content({_track_breadth_text(value.limit, computed)})"
    return _track_breadth_text(value, computed)


def _line_names_text(names):
    if not names:
        return "[]"
    return "[" + " ".join(serialize_identifier(name) for name in names) + "]"


def _repeat_count_text(count, computed):
    if isinstance(count, str):
        return count
    if isinstance(count, values.Calc):
        return serialize_math_function(count, computed=computed)
    return str(count)


def _track_repeat_text(repeat, computed):
    count_text = _repeat_count_text(repeat.count, computed)
    if isinstance(repeat.tracks, values.GridTrackList):
        body = _track_list_text(repeat.tracks, computed)
    else:
        body = " ".join(_line_names_text(names) for names in repeat.tracks)
    return f"repeat({count_text}, {body})"


def _track_list_text(track_list, computed):
    parts = []
    for names, track in zip(track_list.line_names[:-1], track_list.tracks, strict=True):
        if names:
            parts.append(_line_names_text(names))
        if isinstance(track, values.TrackRepeat):
            parts.append(_track_repeat_text(track, computed))
        else:
            parts.append(_track_size_text(track, computed))
    if track_list.line_names[-1]:
        parts.append(_line_names_text(track_list.line_names[-1]))
    return " ".join(parts)


def _subgrid_text(subgrid, computed):
    if not subgrid.line_names:
        return "subgrid"
    parts = ["subgrid"]
    for entry in subgrid.line_names:
        if isinstance(entry, values.TrackRepeat):
            parts.append(_track_repeat_text(entry, computed))
        else:
            parts.append(_line_names_text(entry))
    return " ".join(parts)


def _grid_line_text(line, computed):
    if line == "auto":
        return "auto"
    parts = []
    if line.span:
        parts.append("span")
    if line.integer is not None:
        if isinstance(line.integer, values.Calc):
            parts.append(serialize_math_function(line.integer, computed=computed))
        else:
            parts.append(str(line.integer))
    if line.ident is not None:
        parts.append(serialize_identifier(line.ident))
    return " ".join(parts)


def _calc_child_text(node, computed):
    """A serialized child of an operator node, with the parens the draft
    puts around nested Sum, Negate, Product and Invert nodes."""
    if not isinstance(node, tuple):
        return _leaf_text(node, computed)
    kind, payload = node
    if kind == "channel":
        return payload
    if kind == "sum":
        return "(" + _sum_text(payload, computed) + ")"
    if kind == "product":
        return "(" + _product_text(payload, computed) + ")"
    if kind == "negate":
        return "(-1 * " + _calc_child_text(payload, computed) + ")"
    if kind == "invert":
        return "(1 / " + _calc_child_text(payload, computed) + ")"
    # A math function: the arguments joined by ", ", with the outermost
    # parens of an argument removed, as the draft says. round() writes its
    # strategy first, and omits the default one.
    arguments = []
    if kind.startswith("round-"):
        if kind != "round-nearest":
            arguments.append(kind[6:])
        kind = "round"
    for child in payload:
        text = _calc_child_text(child, computed)
        if text.startswith("(") and text.endswith(")"):
            text = text[1:-1]
        arguments.append(text)
    return f"{kind}({', '.join(arguments)})"


def _sum_text(children, computed):
    ordered = _sort_calc_children(children, computed)
    parts = [_calc_child_text(ordered[0], computed)]
    for child in ordered[1:]:
        if isinstance(child, tuple) and child[0] == "negate":
            parts.append(" - " + _calc_child_text(child[1], computed))
        elif not isinstance(child, tuple) and _is_negative(child):
            parts.append(" - " + _calc_child_text(_negated(child), computed))
        else:
            parts.append(" + " + _calc_child_text(child, computed))
    return "".join(parts)


def _is_negative(node):
    if isinstance(node, float):
        return node < 0
    return node.value < 0


def _product_text(children, computed):
    ordered = _sort_calc_children(children, computed)
    parts = [_calc_child_text(ordered[0], computed)]
    for child in ordered[1:]:
        if isinstance(child, tuple) and child[0] == "invert":
            parts.append(" / " + _calc_child_text(child[1], computed))
        else:
            parts.append(" * " + _calc_child_text(child, computed))
    return "".join(parts)


def serialize_math_function(calc: values.Calc, *, computed: bool = False) -> str:
    """Serialize a :class:`~fastenough.css.values.Calc` per CSS Values 4.

    A specified value is simplified first (the "simplify a calculation tree"
    rules that apply before computed-value time: absolute lengths to the
    canonical ``px``, numbers folded, same-unit terms combined), then its
    children are sorted and written. A top-level ``calc()`` stays around a
    single value, ``min()``/``max()``/``clamp()`` keep their names when they
    survive simplification, and infinities and NaN serialize as the keywords
    the draft defines. A computed tree is written as is: every ``float`` in
    it is resolved pixels.
    """
    tree = calc.expression if computed else _calc.simplify_specified(calc.expression)
    if not isinstance(tree, tuple):
        # The root is a numeric value; the calc() wrapper stays around it.
        return "calc(" + _leaf_text(tree, computed) + ")"
    kind, payload = tree
    if kind == "channel":
        return "calc(" + payload + ")"
    if kind == "sum":
        return "calc(" + _sum_text(payload, computed) + ")"
    if kind == "product":
        return "calc(" + _product_text(payload, computed) + ")"
    if kind in ("negate", "invert"):
        return "calc(" + _calc_child_text(tree, computed) + ")"
    return _calc_child_text(tree, computed)


# -- Shorthands and declaration blocks ------------------------------------------


# Values compared by plain equality in ``_values_match``: a math function,
# color or compound value is never one of these, so nothing else can match.
_PLAIN_VALUE_TYPES = frozenset({str, int, float, bool, type(None)})
# Compound values compared field by field, so a math function inside one
# still compares through its simplification.
_FIELDWISE_KINDS = frozenset(
    {
        values.LinearGradient,
        values.RadialGradient,
        values.ConicGradient,
        values.TrackMinMax,
        values.TrackFitContent,
        values.TrackRepeat,
        values.GridTrackList,
        values.GridSubgrid,
        values.GridLine,
        values.FilterFunction,
        values.ContentWithAlt,
        values.CounterValue,
        values.CountersValue,
        values.MarkerString,
        values.OverflowClipMargin,
        values.ScrollSnapType,
        values.ScrollSnapAlign,
        values.ScrollbarColor,
        values.InsetShape,
        values.RectShape,
        values.XywhShape,
        values.CircleShape,
        values.EllipseShape,
        values.PolygonShape,
        values.PathShape,
        values.BasicShapeBox,
    }
)


def _values_match(first, second):
    """Value equality for shorthand decisions: math functions compare after
    specified-time simplification, colors through their serialization, and
    compound values (a position, a gradient, a radius corner's pair, a shadow
    list) field-wise, so a math function inside one still compares through
    its simplification."""
    kind = type(first)
    if kind in _PLAIN_VALUE_TYPES:
        return first == second
    if kind in _FIELDWISE_KINDS:
        # Exact types: these frozen dataclasses are never subclassed.
        if type(second) is not kind:
            return False
        return all(
            _values_match(getattr(first, name), getattr(second, name))
            for name in kind.__dataclass_fields__
        )
    if isinstance(first, values.Calc) and isinstance(second, values.Calc):
        return _calc.simplify_specified(first.expression) == _calc.simplify_specified(
            second.expression
        )
    if isinstance(first, values.Color) and isinstance(second, values.Color):
        return values.serialize_color(first) == values.serialize_color(second)
    if isinstance(first, values.MODERN_COLOR_TYPES) and isinstance(
        second, values.MODERN_COLOR_TYPES
    ):
        return values.serialize_color(first) == values.serialize_color(second)
    if isinstance(first, values.URL) and isinstance(second, values.URL):
        # Compare through the URL text so an inlined import's rebased form
        # still matches the source value it was built from.
        return _url_text(first) == _url_text(second)
    if isinstance(first, values.ImageSet) and isinstance(second, values.ImageSet):
        return _image_text(first, False) == _image_text(second, False)
    if isinstance(first, values.Position) and isinstance(second, values.Position):
        return _values_match(first.x, second.x) and _values_match(first.y, second.y)
    if isinstance(first, values.TransformFunction) and isinstance(
        second, values.TransformFunction
    ):
        return first.name == second.name and _values_match(
            first.arguments, second.arguments
        )
    if isinstance(first, values.ColorStop) and isinstance(second, values.ColorStop):
        return _values_match(first.color, second.color) and _values_match(
            first.positions, second.positions
        )
    if isinstance(first, values.ColorHint) and isinstance(second, values.ColorHint):
        return _values_match(first.position, second.position)
    if isinstance(first, tuple) and isinstance(second, tuple):
        return len(first) == len(second) and all(
            _values_match(one, other) for one, other in zip(first, second, strict=True)
        )
    return first == second


def _round_trips(first, second):
    """Whether re-parsing the serialization of ``first`` produced the equal
    value ``second``: ``_values_match``, plus pending values compared through
    their source text."""
    if isinstance(first, properties.PendingSubstitution) and isinstance(
        second, properties.PendingSubstitution
    ):
        return first.property == second.property and parser.source_text(
            first.value
        ) == parser.source_text(second.value)
    return _values_match(first, second)


def _shorthand_candidates(longhand):
    """The shorthands ``longhand`` expands to, in CSSOM's preferred order:
    lexicographic first, then the one covering more longhands first."""
    candidates = [
        name
        for name, shorthand in properties.SHORTHANDS.items()
        # "all" is kept as one declaration (_overridden_by_all), never rebuilt.
        if longhand in shorthand.longhands and name != "all"
    ]
    candidates.sort()
    candidates.sort(key=lambda name: -len(properties.SHORTHANDS[name].longhands))
    return tuple(candidates)


_SHORTHAND_CANDIDATES = {
    name: _shorthand_candidates(name) for name in properties.LONGHANDS
}


def _shorthand_other_groups(shorthand):
    """Deduplicated ``(group, not is_logical)`` keys for CSSOM's intermixed check."""
    groups = []
    seen = set()
    for longhand in shorthand.longhands:
        entry = properties.LOGICAL_GROUP.get(longhand)
        if entry is None:
            continue
        other = (entry[0], not entry[1])
        if other not in seen:
            seen.add(other)
            groups.append(other)
    return tuple(groups)


_SHORTHAND_OTHER_GROUPS = {
    name: _shorthand_other_groups(shorthand)
    for name, shorthand in properties.SHORTHANDS.items()
}


def _box_text(shorthand, mapping):
    """The four-sided collapse: one, two, three or four values, whichever
    shortest form parses back to the same four."""
    names = shorthand.longhands
    texts = [serialize_specified(name, mapping[name]) for name in names]
    top, right, bottom, left = (mapping[name] for name in names)
    if (
        _values_match(top, right)
        and _values_match(bottom, left)
        and _values_match(top, bottom)
    ):
        return texts[0]
    if _values_match(top, bottom) and _values_match(right, left):
        return f"{texts[0]} {texts[1]}"
    if _values_match(right, left):
        return f"{texts[0]} {texts[1]} {texts[2]}"
    return " ".join(texts)


_BORDER_SIDES = ("top", "right", "bottom", "left")


def _border_side_text(mapping, side):
    """One border side: width, style and color with the components at their
    initial value omitted (CSSOM's shortest-form rule; browsers do the
    same). All three at their initial value leaves no form at all."""
    parts = []
    for suffix in ("width", "style", "color"):
        name = f"border-{side}-{suffix}"
        value = mapping[name]
        if _values_match(value, properties.LONGHANDS[name].initial):
            continue
        parts.append(serialize_specified(name, value))
    return " ".join(parts)


def _border_text(mapping):
    """The ``border`` shorthand: all four sides must be equal."""
    for suffix in ("width", "style", "color"):
        first = mapping[f"border-top-{suffix}"]
        for side in _BORDER_SIDES:
            if not _values_match(mapping[f"border-{side}-{suffix}"], first):
                return ""
    return _border_side_text(mapping, "top")


def _border_axis_text(mapping, axis):
    """The ``border-block`` or ``border-inline`` shorthand: both sides equal."""
    start = f"{axis}-start"
    end = f"{axis}-end"
    for suffix in ("width", "style", "color"):
        if not _values_match(
            mapping[f"border-{start}-{suffix}"], mapping[f"border-{end}-{suffix}"]
        ):
            return ""
    return _border_side_text(mapping, start)


_PAIR_SHORTHANDS = frozenset(
    {
        "margin-block",
        "margin-inline",
        "padding-block",
        "padding-inline",
        "inset-block",
        "inset-inline",
        "border-block-width",
        "border-inline-width",
        "border-block-style",
        "border-inline-style",
        "border-block-color",
        "border-inline-color",
        "scroll-margin-block",
        "scroll-margin-inline",
        "scroll-padding-block",
        "scroll-padding-inline",
        "overscroll-behavior",
    }
)
_LOGICAL_BORDER_SIDES = frozenset(
    {
        "border-block-start",
        "border-block-end",
        "border-inline-start",
        "border-inline-end",
    }
)


def _omit_initial_text(mapping, names):
    """A ``||`` grammar's serialization: the components in grammar order,
    with those at their initial value omitted."""
    parts = []
    for name in names:
        value = mapping[name]
        if _values_match(value, properties.LONGHANDS[name].initial):
            continue
        parts.append(serialize_specified(name, value))
    return " ".join(parts)


_BACKGROUND_LIST_NAMES = (
    "background-image",
    "background-position-x",
    "background-position-y",
    "background-size",
    "background-repeat",
    "background-attachment",
    "background-origin",
    "background-clip",
)
_BACKGROUND_INITIAL_POSITION = values.Position(
    values.Percentage(0.0), values.Percentage(0.0)
)
_BACKGROUND_INITIAL_COLOR = values.Color(0, 0, 0, 0)


def _list_style_text(mapping):
    """The ``list-style`` shorthand; a lone ``none`` sets image and type."""
    type_value = mapping["list-style-type"]
    image = mapping["list-style-image"]
    parts = []
    if type_value != "disc" or image != "none":
        if type_value == "none":
            parts.append("none")
        elif type_value != "disc":
            parts.append(serialize_specified("list-style-type", type_value))
        if image != "none":
            parts.append(_image_text(image, False))
    position = mapping["list-style-position"]
    if position != "outside":
        parts.append(position)
    return " ".join(parts)


_MASK_LIST_NAMES = (
    "mask-image",
    "mask-position",
    "mask-size",
    "mask-repeat",
    "mask-origin",
    "mask-clip",
    "mask-composite",
    "mask-mode",
)


def _mask_text(mapping):
    """The ``mask`` shorthand: one layer per mask-image, ``""`` on mismatched lengths."""
    lists = [mapping[name] for name in _MASK_LIST_NAMES]
    counts = {len(items) for items in lists}
    if len(counts) != 1:
        return ""
    count = counts.pop()
    layers = []
    for index in range(count):
        layer = []
        image = mapping["mask-image"][index]
        if image != "none":
            layer.append(_image_text(image, False))
        position = mapping["mask-position"][index]
        size = mapping["mask-size"][index]
        if size != ("auto", "auto"):
            layer.append(
                _position_text(position, False) + " / " + _bg_size_text(size, False)
            )
        elif position != _BACKGROUND_INITIAL_POSITION:
            layer.append(_position_text(position, False))
        repeat = mapping["mask-repeat"][index]
        if repeat != ("repeat", "repeat"):
            layer.append(_repeat_text(repeat))
        origin = mapping["mask-origin"][index]
        clip = mapping["mask-clip"][index]
        if origin != "border-box" or clip != "border-box":
            if clip == "no-clip" and origin == "border-box":
                layer.append("no-clip")
            elif origin == clip:
                layer.append(origin)
            else:
                layer.append(origin)
                layer.append(clip)
        composite = mapping["mask-composite"][index]
        if composite != "add":
            layer.append(composite)
        mode = mapping["mask-mode"][index]
        if mode != "match-source":
            layer.append(mode)
        if not layer:
            layer.append("none")
        layers.append(" ".join(layer))
    return ", ".join(layers)


def _joined_position(x, y):
    """The two axis values as one ``<bg-position>``.

    An edge offset on one axis needs the other to name its edge or be a
    keyword: ``right 10px 20%`` is not in the grammar.
    """
    if isinstance(x, tuple) and not isinstance(y, str | tuple):
        y = ("top", y)
    elif isinstance(y, tuple) and not isinstance(x, str | tuple):
        x = ("left", x)
    return values.Position(x, y)


def _background_position_text(mapping, computed=False):
    xs = mapping["background-position-x"]
    ys = mapping["background-position-y"]
    if len(xs) != len(ys):
        return ""
    return _position_list_text(
        [_joined_position(x, y) for x, y in zip(xs, ys, strict=True)], computed
    )


def _background_text(mapping):
    """The ``background`` shorthand: one layer per image, color last.

    Returns ``""`` when the longhands' layer counts differ, the case CSSOM
    gives no shorthand for, and when the layers produce no valid text.
    """
    lists = [mapping[name] for name in _BACKGROUND_LIST_NAMES]
    counts = {len(items) for items in lists}
    if len(counts) != 1:
        return ""
    count = counts.pop()
    layers = []
    for index in range(count):
        layer = []
        image = mapping["background-image"][index]
        if image != "none":
            layer.append(_image_text(image, False))
        position = _joined_position(
            mapping["background-position-x"][index],
            mapping["background-position-y"][index],
        )
        size = mapping["background-size"][index]
        if size != ("auto", "auto"):
            layer.append(
                _position_text(position, False) + " / " + _bg_size_text(size, False)
            )
        elif position != _BACKGROUND_INITIAL_POSITION:
            layer.append(_position_text(position, False))
        repeat = mapping["background-repeat"][index]
        if repeat != ("repeat", "repeat"):
            layer.append(_repeat_text(repeat))
        attachment = mapping["background-attachment"][index]
        if attachment != "scroll":
            layer.append(attachment)
        origin = mapping["background-origin"][index]
        clip = mapping["background-clip"][index]
        if origin != "padding-box" or clip != "border-box":
            if clip == "text" and origin == "border-box":
                layer.append("text")
            elif origin == clip:
                layer.append(origin)
            else:
                layer.append(origin)
                layer.append(clip)
        if index == count - 1:
            color = mapping["background-color"]
            if color != _BACKGROUND_INITIAL_COLOR:
                layer.append(serialize_specified("background-color", color))
        if not layer:
            layer.append("none")
        layers.append(" ".join(layer))
    return ", ".join(layers)


_TRANSITION_EASING_KEYWORDS = frozenset(
    {"linear", "ease", "ease-in", "ease-out", "ease-in-out", "step-start", "step-end"}
)
_ANIMATION_NAME_HOMES = {
    "linear": "animation-timing-function",
    "ease": "animation-timing-function",
    "ease-in": "animation-timing-function",
    "ease-out": "animation-timing-function",
    "ease-in-out": "animation-timing-function",
    "step-start": "animation-timing-function",
    "step-end": "animation-timing-function",
    "infinite": "animation-iteration-count",
    "normal": "animation-direction",
    "reverse": "animation-direction",
    "alternate": "animation-direction",
    "alternate-reverse": "animation-direction",
    "none": "animation-fill-mode",
    "forwards": "animation-fill-mode",
    "backwards": "animation-fill-mode",
    "both": "animation-fill-mode",
    "running": "animation-play-state",
    "paused": "animation-play-state",
    "auto": "animation-duration",
}


def _same_list_lengths(mapping, names):
    lengths = {len(mapping[name]) for name in names}
    return len(lengths) == 1


def _transition_text(mapping):
    names = (
        "transition-property",
        "transition-duration",
        "transition-timing-function",
        "transition-delay",
        "transition-behavior",
    )
    if not _same_list_lengths(mapping, names):
        return ""
    zero = values.Time(0.0, "s")
    layers = []
    for index in range(len(mapping["transition-property"])):
        prop = mapping["transition-property"][index]
        duration = mapping["transition-duration"][index]
        timing = mapping["transition-timing-function"][index]
        delay = mapping["transition-delay"][index]
        behavior = mapping["transition-behavior"][index]
        parts = []
        duration_default = _values_match(duration, zero)
        delay_default = _values_match(delay, zero)
        timing_default = timing == "ease"
        behavior_default = behavior == "normal"
        prop_lower = prop.lower() if prop.isascii() else prop
        if not duration_default:
            parts.append(_time_text(duration, False))
        elif not delay_default:
            # The first time is the duration, so a delay needs it written.
            parts.append("0s")
        if not timing_default:
            parts.append(_easing_text(timing, False))
        elif prop_lower in _TRANSITION_EASING_KEYWORDS:
            parts.append("ease")
        if not delay_default:
            parts.append(_time_text(delay, False))
        if not behavior_default:
            parts.append(behavior)
        elif prop_lower in ("normal", "allow-discrete"):
            parts.append("normal")
        if prop != "all" or not parts:
            # An all-default item still needs a word in a list.
            parts.append(serialize_identifier(prop))
        layers.append(" ".join(parts))
    return ", ".join(layers)


def _animation_text(mapping):
    names = (
        "animation-name",
        "animation-duration",
        "animation-timing-function",
        "animation-delay",
        "animation-iteration-count",
        "animation-direction",
        "animation-fill-mode",
        "animation-play-state",
        "animation-composition",
    )
    if not _same_list_lengths(mapping, names):
        return ""
    zero = values.Time(0.0, "s")
    layers = []
    for index in range(len(mapping["animation-name"])):
        name = mapping["animation-name"][index]
        duration = mapping["animation-duration"][index]
        timing = mapping["animation-timing-function"][index]
        delay = mapping["animation-delay"][index]
        iteration = mapping["animation-iteration-count"][index]
        direction = mapping["animation-direction"][index]
        fill = mapping["animation-fill-mode"][index]
        play = mapping["animation-play-state"][index]
        # A name that is also another property's keyword must not be read
        # as that property, so that property's default is written before it
        # when it would otherwise be omitted (CSS Animations 1 section
        # 4.9's serialization rule).
        home = _ANIMATION_NAME_HOMES.get(name) if name is not None else None
        parts = []
        if duration != "auto":
            parts.append(_time_text(duration, False))
        elif not _values_match(delay, zero) or home == "animation-duration":
            # A delay needs a first time, and an "auto" animation name needs
            # its keyword consumed by the duration position.
            parts.append("auto")
        if timing != "ease":
            parts.append(_easing_text(timing, False))
        elif home == "animation-timing-function":
            parts.append("ease")
        if not _values_match(delay, zero):
            parts.append(_time_text(delay, False))
        if iteration != 1:
            parts.append(
                "infinite"
                if iteration == "infinite"
                else _number_or_calc_text(iteration, False)
            )
        elif home == "animation-iteration-count":
            parts.append("1")
        if direction != "normal":
            parts.append(direction)
        elif home == "animation-direction":
            parts.append("normal")
        if fill != "none":
            parts.append(fill)
        elif home == "animation-fill-mode":
            parts.append("none")
        if play != "running":
            parts.append(play)
        elif home == "animation-play-state":
            parts.append("running")
        if name is not None:
            parts.append(_keyframes_name_text(name))
        elif not parts:
            # An all-default item still needs a word in a list.
            parts.append("none")
        layers.append(" ".join(parts))
    return ", ".join(layers)


def _shorthand_text(name, mapping):
    """The candidate shorthand value, before the round-trip check."""
    if name in ("margin", "padding", "inset", "scroll-margin", "scroll-padding"):
        return _box_text(properties.SHORTHANDS[name], mapping)
    if name in ("border-width", "border-style", "border-color"):
        return _box_text(properties.SHORTHANDS[name], mapping)
    if name == "border":
        return _border_text(mapping)
    if name in ("border-top", "border-right", "border-bottom", "border-left"):
        return _border_side_text(mapping, name[len("border-") :])
    if name in _PAIR_SHORTHANDS:
        first_name, second_name = properties.SHORTHANDS[name].longhands
        first, second = mapping[first_name], mapping[second_name]
        if _values_match(first, second):
            return serialize_specified(first_name, first)
        return (
            serialize_specified(first_name, first)
            + " "
            + serialize_specified(second_name, second)
        )
    if name in _LOGICAL_BORDER_SIDES:
        return _border_side_text(mapping, name[len("border-") :])
    if name in ("border-block", "border-inline"):
        return _border_axis_text(mapping, name[len("border-") :])
    if name == "overflow":
        first, second = mapping["overflow-x"], mapping["overflow-y"]
        if _values_match(first, second):
            return serialize_specified("overflow-x", first)
        return (
            serialize_specified("overflow-x", first)
            + " "
            + serialize_specified("overflow-y", second)
        )
    if name == "list-style":
        return _list_style_text(mapping)
    if name == "text-decoration":
        return _omit_initial_text(
            mapping,
            (
                "text-decoration-line",
                "text-decoration-thickness",
                "text-decoration-style",
                "text-decoration-color",
            ),
        )
    if name == "background":
        return _background_text(mapping)
    if name == "background-position":
        return _background_position_text(mapping)
    if name == "mask":
        return _mask_text(mapping)
    if name == "outline":
        return _outline_text(mapping)
    if name == "font":
        return _font_text(mapping)
    if name == "font-variant":
        return _font_variant_text(mapping)
    if name == "font-synthesis":
        return _font_synthesis_text(mapping)
    if name == "white-space":
        pair = (mapping["white-space-collapse"], mapping["text-wrap-mode"])
        for keyword, longhands in properties._WHITE_SPACE_KEYWORDS.items():
            if longhands == pair:
                return keyword
        return " ".join(pair)
    if name == "text-wrap":
        mode, style = mapping["text-wrap-mode"], mapping["text-wrap-style"]
        if style == "auto":
            return mode
        return style if mode == "wrap" else f"{mode} {style}"
    if name == "flex-flow":
        return _omit_initial_text(mapping, ("flex-direction", "flex-wrap"))
    if name == "flex":
        return _flex_text(mapping)
    if name == "border-radius":
        return _border_radius_text(mapping)
    if name == "transition":
        return _transition_text(mapping)
    if name == "animation":
        return _animation_text(mapping)
    if name == "gap":
        first, second = mapping["row-gap"], mapping["column-gap"]
        if _values_match(first, second):
            return serialize_specified("row-gap", first)
        return (
            serialize_specified("row-gap", first)
            + " "
            + serialize_specified("column-gap", second)
        )
    if name == "place-content":
        first = mapping["align-content"]
        second = mapping["justify-content"]
        text = serialize_specified("align-content", first)
        # An omitted second value is the first, except that a
        # <baseline-position> defaults justify-content to start.
        default = (
            "start"
            if first in ("baseline", "first baseline", "last baseline")
            else first
        )
        if _values_match(second, default):
            return text
        return text + " " + serialize_specified("justify-content", second)
    if name in ("place-items", "place-self"):
        align, justify = properties.SHORTHANDS[name].longhands
        first = mapping[align]
        second = mapping[justify]
        text = serialize_specified(align, first)
        if _values_match(second, first):
            return text
        return text + " " + serialize_specified(justify, second)
    if name in ("grid-row", "grid-column"):
        start_name, end_name = properties.SHORTHANDS[name].longhands
        start = mapping[start_name]
        end = mapping[end_name]
        default_end = start if _is_custom_ident_grid_line(start) else "auto"
        if _values_match(end, default_end):
            return serialize_specified(start_name, start)
        return (
            serialize_specified(start_name, start)
            + " / "
            + serialize_specified(end_name, end)
        )
    if name == "grid-area":
        return _grid_area_text(mapping)
    if name == "grid-template":
        return _grid_template_text(mapping)
    if name == "grid":
        return _grid_text(mapping)
    if name == "container":
        name_text = serialize_specified("container-name", mapping["container-name"])
        type_value = mapping["container-type"]
        if type_value == "normal":
            return name_text
        return f"{name_text} / {type_value}"
    raise AssertionError(f"unknown shorthand {name!r}")


def _is_custom_ident_grid_line(value):
    return (
        isinstance(value, values.GridLine)
        and not value.span
        and value.integer is None
        and value.ident is not None
    )


def _grid_area_text(mapping):
    rs = mapping["grid-row-start"]
    cs = mapping["grid-column-start"]
    re = mapping["grid-row-end"]
    ce = mapping["grid-column-end"]
    default_ce = cs if _is_custom_ident_grid_line(cs) else "auto"
    default_re = rs if _is_custom_ident_grid_line(rs) else "auto"
    default_cs = rs if _is_custom_ident_grid_line(rs) else "auto"
    rs_text = serialize_specified("grid-row-start", rs)
    if _values_match(ce, default_ce):
        if _values_match(re, default_re):
            if _values_match(cs, default_cs):
                return rs_text
            return rs_text + " / " + serialize_specified("grid-column-start", cs)
        return (
            rs_text
            + " / "
            + serialize_specified("grid-column-start", cs)
            + " / "
            + serialize_specified("grid-row-end", re)
        )
    return (
        rs_text
        + " / "
        + serialize_specified("grid-column-start", cs)
        + " / "
        + serialize_specified("grid-row-end", re)
        + " / "
        + serialize_specified("grid-column-end", ce)
    )


def _grid_template_text(mapping):
    rows = mapping["grid-template-rows"]
    cols = mapping["grid-template-columns"]
    areas = mapping["grid-template-areas"]
    if areas == "none":
        if rows == "none" and cols == "none":
            return "none"
        return (
            serialize_specified("grid-template-rows", rows)
            + " / "
            + serialize_specified("grid-template-columns", cols)
        )
    if not isinstance(rows, values.GridTrackList):
        return ""
    if len(rows.tracks) != len(areas):
        return ""
    if any(isinstance(track, values.TrackRepeat) for track in rows.tracks):
        return ""
    if cols != "none" and (
        not isinstance(cols, values.GridTrackList)
        or any(isinstance(track, values.TrackRepeat) for track in cols.tracks)
    ):
        return ""
    parts = []
    for names, track, row_str in zip(
        rows.line_names[:-1], rows.tracks, areas, strict=True
    ):
        if names:
            parts.append(_line_names_text(names))
        parts.append(serialize_string(row_str))
        if track != "auto":
            parts.append(_track_size_text(track, computed=False))
    if rows.line_names[-1]:
        parts.append(_line_names_text(rows.line_names[-1]))
    if cols != "none":
        parts.append("/")
        parts.append(_track_list_text(cols, computed=False))
    return " ".join(parts)


def _grid_text(mapping):
    rows = mapping["grid-template-rows"]
    cols = mapping["grid-template-columns"]
    areas = mapping["grid-template-areas"]
    auto_rows = mapping["grid-auto-rows"]
    auto_cols = mapping["grid-auto-columns"]
    auto_flow = mapping["grid-auto-flow"]
    if (
        _values_match(auto_rows, ("auto",))
        and _values_match(auto_cols, ("auto",))
        and auto_flow == "row"
    ):
        return _grid_template_text(mapping)
    if areas != "none":
        return ""
    if (
        auto_flow in ("row", "dense")
        and rows == "none"
        and _values_match(auto_cols, ("auto",))
    ):
        left = ["auto-flow"]
        if auto_flow == "dense":
            left.append("dense")
        if not _values_match(auto_rows, ("auto",)):
            left.append(serialize_specified("grid-auto-rows", auto_rows))
        return (
            " ".join(left) + " / " + serialize_specified("grid-template-columns", cols)
        )
    if (
        auto_flow in ("column", "column dense")
        and cols == "none"
        and _values_match(auto_rows, ("auto",))
    ):
        right = ["auto-flow"]
        if auto_flow == "column dense":
            right.append("dense")
        if not _values_match(auto_cols, ("auto",)):
            right.append(serialize_specified("grid-auto-columns", auto_cols))
        return serialize_specified("grid-template-rows", rows) + " / " + " ".join(right)
    return ""


def _corner_collapse_text(name, corners):
    """One to four corner values: the shortest form that re-expands to
    the same four, as the box shorthands collapse their sides."""
    texts = [serialize_specified(name, corner) for corner in corners]
    if all(_values_match(corner, corners[0]) for corner in corners[1:]):
        return texts[0]
    if _values_match(corners[0], corners[2]) and _values_match(corners[1], corners[3]):
        return f"{texts[0]} {texts[1]}"
    if _values_match(corners[1], corners[3]):
        return f"{texts[0]} {texts[1]} {texts[2]}"
    return " ".join(texts)


def _border_radius_text(mapping):
    """The ``border-radius`` shorthand: the horizontal radii collapsed
    one to four, and the vertical radii after a slash only when some
    corner's pair is not square."""
    horizontals = [mapping[name][0] for name in _RADIUS_CORNER_NAMES]
    verticals = [mapping[name][1] for name in _RADIUS_CORNER_NAMES]
    if all(
        _values_match(vertical, horizontal)
        for vertical, horizontal in zip(verticals, horizontals, strict=True)
    ):
        return _corner_collapse_text("border-top-left-radius", horizontals)
    horizontal_text = _corner_collapse_text("border-top-left-radius", horizontals)
    vertical_text = _corner_collapse_text("border-top-left-radius", verticals)
    return f"{horizontal_text} / {vertical_text}"


_RADIUS_CORNER_NAMES = properties.SHORTHANDS["border-radius"].longhands


def _outline_text(mapping):
    """The ``outline`` shorthand: width, style and color with the initial
    components omitted; a style and color both ``auto`` collapse into the
    single ``auto`` the shorthand's ambiguous rule reads back the same."""
    parts = []
    width = mapping["outline-width"]
    if not _values_match(width, properties.LONGHANDS["outline-width"].initial):
        parts.append(serialize_specified("outline-width", width))
    style = mapping["outline-style"]
    color = mapping["outline-color"]
    if style == "auto" and color == "auto":
        parts.append("auto")
    else:
        if not _values_match(style, properties.LONGHANDS["outline-style"].initial):
            parts.append(serialize_specified("outline-style", style))
        if not _values_match(color, properties.LONGHANDS["outline-color"].initial):
            parts.append(serialize_specified("outline-color", color))
    return " ".join(parts)


def _font_variant_text(mapping):
    lig = mapping["font-variant-ligatures"]
    others = (
        "font-variant-caps",
        "font-variant-alternates",
        "font-variant-numeric",
        "font-variant-east-asian",
        "font-variant-position",
        "font-variant-emoji",
    )
    if lig == "none":
        if any(mapping[name] != "normal" for name in others):
            return ""
        return "none"
    parts = []
    for name in ("font-variant-ligatures", *others):
        value = mapping[name]
        if value != "normal":
            parts.append(serialize_specified(name, value))
    return " ".join(parts)


def _font_synthesis_text(mapping):
    parts = []
    if mapping["font-synthesis-weight"] == "auto":
        parts.append("weight")
    style = mapping["font-synthesis-style"]
    if style == "auto":
        parts.append("style")
    elif style == "oblique-only":
        parts.append("oblique-only")
    if mapping["font-synthesis-small-caps"] == "auto":
        parts.append("small-caps")
    if mapping["font-synthesis-position"] == "auto":
        parts.append("position")
    return " ".join(parts) if parts else "none"


_FONT_RESET_ITEMS = tuple(properties._FONT_RESET_DEFAULTS.items())


def _font_text(mapping):
    """The ``font`` shorthand: the prefix keywords that are not at their
    initial value (CSSOM's shortest form; the shorthand resets the rest),
    then the size with ``/`` the line height when it is not ``normal``,
    then the family. A system-font expansion has no keyword form here:
    the fixed values are written out instead, which round-trips to the
    same longhands. Returns ``""`` if any reset-only longhand is not
    initial or ``font-variant-caps`` is not a CSS 2 keyword."""
    for name, default in _FONT_RESET_ITEMS:
        if mapping[name] != default:
            return ""
    if mapping["font-variant-caps"] not in ("normal", "small-caps"):
        return ""
    parts = []
    for name in ("font-style", "font-variant-caps", "font-weight", "font-width"):
        value = mapping[name]
        if _values_match(value, properties.LONGHANDS[name].initial):
            continue
        parts.append(serialize_specified(name, value))
    size_text = serialize_specified("font-size", mapping["font-size"])
    line_height = mapping["line-height"]
    if not _values_match(line_height, properties.LONGHANDS["line-height"].initial):
        size_text += "/" + serialize_specified("line-height", line_height)
    parts.append(size_text)
    parts.append(serialize_specified("font-family", mapping["font-family"]))
    return " ".join(parts)


def _flex_text(mapping):
    """The ``flex`` shorthand, shortest form first: ``none``, then the
    one-value forms whose omitted parts the grammar fills in, then the
    two- and three-value forms."""
    grow = mapping["flex-grow"]
    shrink = mapping["flex-shrink"]
    basis = mapping["flex-basis"]
    if (
        _values_match(grow, 0.0)
        and _values_match(shrink, 0.0)
        and _values_match(basis, "auto")
    ):
        return "none"
    if _values_match(shrink, 1.0) and _values_match(basis, values.Length(0.0, "px")):
        return serialize_specified("flex-grow", grow)
    if _values_match(grow, 1.0) and _values_match(shrink, 1.0):
        return serialize_specified("flex-basis", basis)
    if _values_match(shrink, 1.0):
        return (
            serialize_specified("flex-grow", grow)
            + " "
            + serialize_specified("flex-basis", basis)
        )
    return " ".join(
        (
            serialize_specified("flex-grow", grow),
            serialize_specified("flex-shrink", shrink),
            serialize_specified("flex-basis", basis),
        )
    )


# The text of a shorthand whose components builders omit at their initial
# values when every one is initial, so nothing would be left: one component
# written out, the one browsers write (``border: none``, ``outline: none``).
# The round-trip check below still verifies it.
_ALL_INITIAL_FORMS = {
    "border": "none",
    "border-top": "none",
    "border-right": "none",
    "border-bottom": "none",
    "border-left": "none",
    "border-block": "none",
    "border-inline": "none",
    "border-block-start": "none",
    "border-block-end": "none",
    "border-inline-start": "none",
    "border-inline-end": "none",
    "outline": "none",
    "text-decoration": "none",
    "list-style": "disc",
    "background": "none",
    "mask": "none",
    "flex-flow": "row",
    "transition": "all",
    "animation": "none",
    "grid-row": "auto",
    "grid-column": "auto",
    "grid-area": "auto",
    "grid-template": "none",
    "grid": "none",
    "font-variant": "normal",
    "font-synthesis": "weight style small-caps position",
}


def serialize_shorthand(name: str, values_by_longhand: Mapping[str, Any]) -> str:
    """The CSSOM shorthand value for a mapping holding every longhand of
    ``name``, or ``""`` when there is no shorthand form.

    Every longhand of the shorthand must be present (``ValueError``
    otherwise). One CSS-wide keyword on every longhand is that keyword; one
    shared ``PendingSubstitution`` from this shorthand is its source text;
    mixed keywords or pending values have no form. The value built from the
    components is the shortest form that parses back to the same longhands,
    and it is verified to do so before it is returned.
    """
    shorthand = properties.SHORTHANDS.get(name)
    if shorthand is None:
        raise ValueError(f"unknown shorthand {name!r}")
    mapping = {}
    for longhand in shorthand.longhands:
        if longhand not in values_by_longhand:
            raise ValueError(f"{name!r} needs its longhand {longhand!r}")
        mapping[longhand] = values_by_longhand[longhand]
    values = list(mapping.values())
    if all(
        isinstance(value, str) and value in properties.CSS_WIDE_KEYWORDS
        for value in values
    ):
        return values[0] if all(value == values[0] for value in values) else ""
    if all(isinstance(value, properties.PendingSubstitution) for value in values):
        first = values[0]
        if first.property == name and all(
            value.property == name
            and parser.source_text(value.value) == parser.source_text(first.value)
            for value in values
        ):
            return _value_text(first.value, trim=True)
        return ""
    if any(
        isinstance(value, properties.PendingSubstitution)
        or (isinstance(value, str) and value in properties.CSS_WIDE_KEYWORDS)
        for value in values
    ):
        # A keyword or pending value mixed with plain values.
        return ""
    text = _shorthand_text(name, mapping) or _ALL_INITIAL_FORMS.get(name, "")
    if not text:
        return ""
    parsed = properties.parse_declaration(name, text)
    if parsed is None or set(parsed) != set(mapping):
        return ""
    for longhand, value in mapping.items():
        if not _round_trips(value, parsed[longhand]):
            return ""
    return text


def _declaration_text(name, value, important, computed):
    """CSSOM's "serialize a CSS declaration": the name, ``": "``, the value
    when it has any non-whitespace characters, ``" !important"`` and ``";"``."""
    text = (
        serialize_computed(name, value)
        if computed
        else serialize_specified(name, value)
    )
    return (
        f"{_property_name_text(name)}: {text}"
        + (" !important" if important else "")
        + ";"
    )


# Properties written under another name. css-fonts-4 renamed font-stretch to
# font-width and keeps the old name as a legacy alias, but only Safari reads
# font-width yet, while every browser reads font-stretch; serialized text is
# meant to be read by browsers, so it keeps the name they all understand.
_OUTPUT_NAMES = {"font-width": "font-stretch"}


def _property_name_text(name):
    """A property name as written in a declaration: a supported name as is
    (``font-width`` as ``font-stretch``), any other name, custom properties
    included, through :func:`serialize_identifier`."""
    if name in properties.LONGHANDS or name in properties.SHORTHANDS:
        return _OUTPUT_NAMES.get(name, name)
    return serialize_identifier(name)


def _pending_restores(names, reduced, order):
    """Source declarations to emit before the walk, one per shorthand whose
    pending value survived in only some of its longhands.

    A block like ``margin: var(--m); margin-top: 1px`` holds one plain
    longhand and three pending ones; no shorthand form covers it, so the
    pending source declaration is written first and the overriding
    longhands follow it immediately, exactly as the source had them.
    Returns the parts and the names they cover (the pending ones plus the
    overrides already written).
    """
    parts = []
    covered = set()
    emitted = set()
    seen = set()
    for name in names:
        value = reduced[name].value
        if (
            not isinstance(value, properties.PendingSubstitution)
            or value.property == name
            or value.property in seen
        ):
            continue
        seen.add(value.property)
        needed = properties.SHORTHANDS[value.property].longhands
        holders = [reduced[longhand] for longhand in needed if longhand in reduced]
        if len(holders) != len(needed):
            continue
        if (
            all(
                isinstance(holder.value, properties.PendingSubstitution)
                and holder.value is value
                for holder in holders
            )
            and len({holder.important for holder in holders}) == 1
        ):
            # Every longhand holds the one pending value: the walk's
            # shorthand form covers it.
            continue
        text = _value_text(value.value, trim=True)
        importance = next(
            holder.important
            for holder in holders
            if isinstance(holder.value, properties.PendingSubstitution)
            and holder.value is value
        )
        parts.append(
            f"{value.property}: {text}" + (" !important" if importance else "") + ";"
        )
        covered.update(
            longhand
            for longhand, holder in zip(needed, holders, strict=True)
            if isinstance(holder.value, properties.PendingSubstitution)
            and holder.value is value
        )
        # The longhands that override the restored declaration follow it
        # immediately, so the block stays a fixed point: reading it back
        # puts the override in the same place, not earlier.
        for longhand, holder in zip(needed, holders, strict=True):
            if longhand in covered or longhand in emitted:
                continue
            parts.append(
                _declaration_text(
                    longhand, holder.value, holder.important, computed=False
                )
            )
            emitted.add(longhand)
    return parts, covered | emitted


def _declaration_runs(validated):
    """Split validated source declarations into (run, unsupported) pieces.

    ``validated`` is a list of ``(declaration, name, parsed)`` triples in
    source order. Yields ``("run", longhands)`` for each maximal run of
    consecutive validated declarations (already as
    :class:`~fastenough.css.properties.LonghandDeclaration` objects, with the
    source position as index) and ``("raw", declaration, name)`` for each
    declaration between them that did not validate.
    """
    run = []
    for position, (declaration, name, parsed) in enumerate(validated):
        if parsed is None:
            if run:
                yield "run", run
                run = []
            yield "raw", declaration, name
            continue
        for longhand, value in parsed.items():
            run.append(
                properties.LonghandDeclaration(
                    longhand, value, declaration.important, position
                )
            )
    if run:
        yield "run", run


def serialize_declaration_list(
    declarations: Iterable[Any], *, include_unsupported: bool = False
) -> str:
    """Serialize parser ``Declaration`` objects, in source order.

    ``declarations`` are as ``StyleRule.declarations`` or a parsed ``style``
    attribute holds them (anything that is not a ``Declaration`` is dropped:
    parser-level junk never became one and cannot be kept). They are
    validated the way the stylesheet validates them, names lowercased for
    non-custom properties, custom properties kept as written.

    With ``include_unsupported=False`` the result is exactly
    :func:`serialize_declaration_block` over the validated longhands, which
    is what browsers' ``cssText`` writes: every declaration the engine
    cannot validate is dropped.

    With ``include_unsupported=True`` the source order is written back
    instead: each maximal run of consecutive validated declarations goes
    through ``serialize_declaration_block`` (so shorthand folding still
    happens inside a run), and each unsupported declaration in between is
    written as ``name: value;`` with ``!important`` when it had it, its value
    through :func:`component_values_text` and trimmed, so a relative
    ``url()`` is rebased while an import is inlined. A declaration is never
    moved across an unsupported one: order matters when the engine cannot
    know how two properties interact (``background: red; background-image:
    url(x)``), and the written order is the order the cascade will re-read.
    Unsupported names are written lowercased (property names are ASCII
    case-insensitive); custom properties keep their case, as now.
    """
    validated = []
    for declaration in declarations:
        if not isinstance(declaration, parser.Declaration):
            continue
        name = declaration.name
        if not name.startswith("--"):
            name = _ascii_lower(name)
        parsed = properties.parse_declaration(name, declaration.value)
        if parsed is not None:
            parsed = properties.collapse_all(name, parsed)
        validated.append((declaration, name, parsed))
    if not include_unsupported:
        longhands = []
        for position, (declaration, _, parsed) in enumerate(validated):
            if parsed is None:
                continue
            for longhand, value in parsed.items():
                longhands.append(
                    properties.LonghandDeclaration(
                        longhand, value, declaration.important, position
                    )
                )
        return serialize_declaration_block(longhands)

    parts = []
    for piece in _declaration_runs(validated):
        if piece[0] == "run":
            text = serialize_declaration_block(piece[1])
            if text:
                parts.append(text)
        else:
            _, declaration, name = piece
            value = component_values_text(declaration.value, trim=True)
            parts.append(
                f"{_property_name_text(name)}: {value}"
                + (" !important" if declaration.important else "")
                + ";"
            )
    if not parts:
        return ""
    return "; ".join(part[:-1] for part in parts) + ";"


def _overridden_by_all(name, declaration, reduced, order) -> bool:
    """Apply ``all`` within one declaration block.

    An ``all`` drops the earlier declarations it covers, unless they are
    important and it is not; a later normal declaration loses to an important
    ``all``. Returns whether ``declaration`` itself loses.
    """
    covered = properties.SHORTHANDS["all"].longhands
    if name != "all":
        every = reduced["all"]
        return every.important and not declaration.important and name in covered
    previous = reduced.get("all")
    if previous is not None and previous.important and not declaration.important:
        return True
    dropped = [
        other
        for other, earlier in reduced.items()
        if other in covered and (declaration.important or not earlier.important)
    ]
    for other in ["all", *dropped]:
        reduced.pop(other, None)
        order.pop(other, None)
    return False


def _fold_expanded_all(reduced, order) -> None:
    """Fold a block that holds every longhand of ``all``, expanded, with one
    CSS-wide keyword and one importance, back into ``all``."""
    covered = properties.SHORTHANDS["all"].longhands
    if len(reduced) < len(covered) or any(name not in reduced for name in covered):
        return
    first = reduced[covered[0]]
    value = first.value
    if not isinstance(value, str) or value not in properties.CSS_WIDE_KEYWORDS:
        return
    if any(
        reduced[name].value != value or reduced[name].important != first.important
        for name in covered
    ):
        return
    position = min(order.pop(name) for name in covered)
    for name in covered:
        del reduced[name]
    reduced["all"] = properties.LonghandDeclaration("all", value, first.important, 0)
    order["all"] = position


def serialize_declaration_block(
    longhands: Mapping[str, Any] | Iterable[Any], *, computed: bool = False
) -> str:
    """CSSOM's "serialize a CSS declaration block" over
    :class:`~fastenough.css.properties.LonghandDeclaration` objects, as
    ``StyleRule.longhands`` and the inline style's longhands hold them.

    Declarations are walked in order, the last one winning unless an earlier
    one is important and it is not (the cascade's rule inside one block),
    and a shorthand replaces its longhands whenever every longhand is
    present with the same importance and has a form, preferring the
    shorthand that covers more longhands (``border`` over ``border-top``).
    ``!important`` is written as ``" !important"`` and the declarations are
    joined by ``"; "``, with a final ``";"``. Custom properties pass
    through by name and value.
    """
    order = {}
    reduced = {}
    last_seen_logic = {}
    has_logical = False
    for seq, declaration in enumerate(longhands):
        dname = declaration.name
        group_entry = properties.LOGICAL_GROUP.get(dname)
        if (dname == "all" or "all" in reduced) and _overridden_by_all(
            dname, declaration, reduced, order
        ):
            continue
        previous = reduced.get(dname)
        if previous is not None and previous.important and not declaration.important:
            # An important declaration beats a later normal one in the same
            # block, as the cascade decides; the block must keep it.
            continue
        if dname not in order:
            order[dname] = seq
        elif group_entry is not None:
            # If an opposite-logic declaration of the same logical property
            # group appeared after the earlier position, move this declaration
            # to the later position so re-parsing preserves the cascade winner.
            group, is_logical = group_entry
            if last_seen_logic.get((group, not is_logical), -1) > order[dname]:
                order[dname] = seq
        reduced[dname] = declaration
        if group_entry is not None:
            last_seen_logic[group_entry] = seq
            if group_entry[1]:
                has_logical = True
    if "all" not in reduced:
        _fold_expanded_all(reduced, order)
    names = sorted(reduced, key=order.__getitem__)

    if has_logical:
        pos = {n: i for i, n in enumerate(names)}
        pos_by_group_logic = {}
        for i, n in enumerate(names):
            group_entry = properties.LOGICAL_GROUP.get(n)
            if group_entry is not None:
                pos_by_group_logic.setdefault(group_entry, []).append(i)

    restores, covered = _pending_restores(names, reduced, order)
    parts = list(restores)
    already = set()
    for name in names:
        if name in already or name in covered:
            continue
        declaration = reduced[name]
        if not name.startswith("--"):
            emitted = False
            for shorthand in _SHORTHAND_CANDIDATES.get(name, ()):
                needed = properties.SHORTHANDS[shorthand].longhands
                if any(
                    longhand not in reduced
                    or longhand in already
                    or longhand in covered
                    for longhand in needed
                ):
                    continue
                used = [reduced[longhand] for longhand in needed]
                if len({entry.important for entry in used}) > 1:
                    continue
                if has_logical:
                    other_groups = _SHORTHAND_OTHER_GROUPS[shorthand]
                    if other_groups:
                        positions = [pos[longhand] for longhand in needed]
                        lo = min(positions)
                        hi = max(positions)
                        if any(
                            lo < other_pos < hi
                            for gk in other_groups
                            for other_pos in pos_by_group_logic.get(gk, ())
                        ):
                            continue
                value = serialize_shorthand(
                    shorthand,
                    {
                        longhand: entry.value
                        for longhand, entry in zip(needed, used, strict=True)
                    },
                )
                if not value:
                    continue
                parts.append(
                    f"{shorthand}: {value}"
                    + (" !important" if used[0].important else "")
                    + ";"
                )
                already.update(needed)
                emitted = True
                break
            if emitted:
                continue
        parts.append(
            _declaration_text(name, declaration.value, declaration.important, computed)
        )
        already.add(name)
    if not parts:
        return ""
    return "; ".join(part[:-1] for part in parts) + ";"


# -- Rules and style sheets ------------------------------------------------------


def serialize_rule(rule: Any, *, include_unsupported: bool = False) -> str:
    """CSSOM's "serialize a CSS rule" for every rule of a parsed sheet.

    A style rule is the serialized selector group, ``" {"``, the
    declaration block (from :attr:`~fastenough.css.stylesheet.StyleRule.longhands`
    by default, and through :func:`serialize_declaration_list` with
    ``include_unsupported=True``, so unknown properties stay dropped in
    the default, as a browser's ``cssText`` drops them), the nested rules
    and ``"}"``: on
    one line when there are no nested rules (``a { color: red; }``,
    ``a { }``), otherwise the declarations and each child rule on their
    own lines, as the CSSOM draft and WPT's
    ``nested-declarations-cssom-whitespace.html`` specify. The two-space
    indent is the spec's fixed two spaces, not cumulative: a child at any
    depth has its first line indented once and its own lines relative to
    itself, which is what browsers produce (CSSOM issue 5494) and what
    keeps the text linear in nesting depth. A
    :class:`~fastenough.css.stylesheet.NestedDeclarationsRule` serializes
    as its declaration block alone (CSS Nesting's ``cssom``), and one with
    nothing to write is the empty string, which a parent skips.

    ``@media``, ``@supports`` and ``@layer`` blocks serialize their parsed
    media, condition and name, the child rules indented like a style
    rule's, and an empty block as ``name { }`` (the draft's steps would
    leave a blank line there; the style rule's both-empty case is the
    model, as in CSS Cascade's ``@layer foo.bar { }`` example). A
    ``@layer a, b;`` statement joins its names with ``, ``. An ``@import``
    rule writes the URL, then ``layer`` / ``layer(name)``, ``supports()``
    and the media list, each through its normalized form. Raw at-rules
    (``@charset``, ``@font-face``, ``@keyframes``, ``@container``,
    ``@scope`` and unknown names) keep their source prelude and block
    through :func:`component_values_text`, framed as
    ``@name prelude { content }`` or ``@name prelude;``.

    Deeply nested rules serialize through an explicit stack, so nesting
    depth is no limit, like the parser.
    """
    return _rule_text(rule, include_unsupported)


def serialize_stylesheet(
    sheet: stylesheet.StyleSheet,
    *,
    include_imports: bool = False,
    include_unsupported: bool = False,
) -> str:
    """Serialize a :class:`~fastenough.css.stylesheet.StyleSheet`.

    The rules are joined by newlines. An :class:`ImportRule` serializes as
    the ``@import`` rule, never as the imported sheet's contents.

    With ``include_imports=True`` each successfully loaded import is
    replaced by its sheet's rules, wrapped so the meaning stays the same:
    ``@layer`` for a layer (anonymous for a bare ``layer``), ``@supports``
    for a supports condition and ``@media`` for a media list, with the
    media list outermost so the layer is declared exactly when the
    original import's media matches, as the resolver indexes it.

    An import is kept as the ``@import`` rule when it did not load (a
    failed load still declares its layer) or when its sheet itself contains
    an ``@import`` (loaded or not): an import inside a wrapping block is
    dropped on reparse, so no wrapping preserves its position. A kept
    import also pins every import before it, because inlined content would
    end the import section and drop it on reparse; the imports after the
    last kept one are the ones inlined, which keeps every rule's position.
    This is the CSS inliner's main need.

    ``include_unsupported`` is :func:`serialize_declaration_list`'s flag,
    honored by the inlined imports too.
    """
    cutoff = _inline_cutoff(sheet.rules) if include_imports else -1
    parts = []
    for index, rule in enumerate(sheet.rules):
        if (
            include_imports
            and index > cutoff
            and isinstance(rule, stylesheet.ImportRule)
            and rule.stylesheet is not None
            and not _sheet_has_imports(rule.stylesheet)
        ):
            text = _inlined_import_text(rule, include_unsupported)
            if text:
                parts.append(text)
            continue
        text = _rule_text(rule, include_unsupported)
        if text:
            parts.append(text)
    return "\n".join(parts)


def _layer_path_text(segments):
    """A layer name: its segments joined with ``.``, each an identifier."""
    return ".".join(serialize_identifier(segment) for segment in segments)


def _visible_children(rules, include_unsupported):
    """The child rules whose serialization is not the empty string.

    CSSOM's group serializations skip a rule that serializes to ``""``,
    which here is a nested declarations rule with nothing to write: no
    valid longhands (the default), or with the unsupported kept, no
    declarations at all (an empty run never becomes a rule, but a rule
    built by hand or by a later change can be empty).
    """
    result = []
    for child in rules:
        if isinstance(child, parser.ParseError):
            continue
        # A declaration block serializes to "" exactly when it is empty.
        if isinstance(child, stylesheet.NestedDeclarationsRule) and not (
            child.declarations if include_unsupported else child.longhands
        ):
            continue
        result.append(child)
    return result


def _block_header(rule):
    """The opening line text of a block at-rule, without the brace."""
    if isinstance(rule, stylesheet.MediaRule):
        media = "" if rule.media is None else str(rule.media)
        # An empty media list is written without a space: "@media {".
        return ("@media " if media else "@media") + media + " {"
    if isinstance(rule, stylesheet.SupportsRule):
        condition = "" if rule.condition is None else str(rule.condition)
        return ("@supports " if condition else "@supports") + condition + " {"
    if isinstance(rule, stylesheet.ScopeRule):
        parts = ["@scope"]
        if rule.start is not None:
            parts.append(f"({serialize_selector(rule.start)})")
        if rule.end is not None:
            parts.append(f"to ({serialize_selector(rule.end)})")
        parts.append("{")
        return " ".join(parts)
    if isinstance(rule, stylesheet.ContainerRule):
        return f"@container {rule.condition_text} {{"
    if rule.name is None:
        return "@layer {"
    return "@layer " + _layer_path_text(rule.name) + " {"


def _font_src_item_text(item):
    if isinstance(item, values.FontSrcLocal):
        return f"local({serialize_string(item.name)})"
    parts = [_url_text(item.url)]
    if item.format is not None:
        parts.append(f"format({item.format})")
    if item.tech:
        parts.append(f"tech({', '.join(item.tech)})")
    return " ".join(parts)


def _font_face_descriptor_text(name, value):
    if name == "font-family":
        return serialize_string(value)
    if name == "src":
        return ", ".join(_font_src_item_text(item) for item in value)
    if name == "font-style":
        if isinstance(value, values.FontStyleRange):
            if value.start == value.end:
                return f"oblique {serialize_number(value.start)}deg"
            return f"oblique {serialize_number(value.start)}deg {serialize_number(value.end)}deg"
        return value
    if name == "font-weight":
        if isinstance(value, values.FontDescriptorRange):
            return f"{serialize_number(value.start)} {serialize_number(value.end)}"
        if isinstance(value, float):
            return serialize_number(value)
        return value
    if name == "font-width":
        if isinstance(value, values.FontDescriptorRange):
            return (
                f"{serialize_number(value.start.value)}%"
                f" {serialize_number(value.end.value)}%"
            )
        if isinstance(value, values.Percentage):
            return f"{serialize_number(value.value)}%"
        return value
    if name == "unicode-range":
        return ", ".join(
            f"U+{start:X}" if start == end else f"U+{start:X}-{end:X}"
            for start, end in value
        )
    if name == "font-feature-settings":
        return _font_feature_settings_text(value, computed=True)
    if name == "font-variation-settings":
        return _font_variation_settings_text(value, computed=True)
    if name == "font-language-override":
        return "normal" if value == "normal" else serialize_string(value[0])
    if isinstance(value, values.Percentage):
        return f"{serialize_number(value.value)}%"
    return value


def _font_face_declarations_text(rule, include_unsupported):
    if not include_unsupported:
        parts = [
            f"{_OUTPUT_NAMES.get(name, name)}: {_font_face_descriptor_text(name, value)};"
            for name, value in rule.descriptors.items()
        ]
        return " ".join(parts)
    parts = []
    for decl in rule.declarations:
        if not decl.important:
            parsed = properties.parse_font_face_descriptor(decl.name, decl.value)
            if parsed is not None:
                canon, value = parsed
                out_name = _OUTPUT_NAMES.get(canon, canon)
                parts.append(f"{out_name}: {_font_face_descriptor_text(canon, value)};")
                continue
        name_text = (
            decl.name
            if decl.name.startswith("--")
            else serialize_identifier(_ascii_lower(decl.name))
        )
        val_text = component_values_text(decl.value, trim=True)
        imp = " !important" if decl.important else ""
        if val_text:
            parts.append(f"{name_text}: {val_text}{imp};")
        else:
            parts.append(f"{name_text}:{imp};")
    return " ".join(parts)


def _rule_declarations_text(rule, include_unsupported):
    """One rule's declaration block text.

    The default mode uses the rule's precomputed ``longhands`` (built at
    parse time), which is the same output ``serialize_declaration_list``
    validates without the re-validation cost. With the flag the raw
    ``declarations`` are revalidated, because the unvalidated ones between
    them decide the runs.
    """
    if not include_unsupported:
        return serialize_declaration_block(rule.longhands)
    return serialize_declaration_list(rule.declarations, include_unsupported=True)


def _start_rule(rule, prefix, lines, include_unsupported):
    """Write one rule's own lines, returning its open group frame or None.

    ``prefix`` applies to the rule's first line only, so a parent indents
    a child item with two spaces whatever the depth; the child's own
    lines and closing brace stay relative to the child. That is the
    browsers' output (CSSOM issue 5494) and it keeps the text linear in
    nesting depth. A frame is ``[children, next index]``; the caller
    writes the children and the closing ``}`` line when they run out.
    Single-line rules return ``None``.
    """
    if isinstance(rule, stylesheet.NestedDeclarationsRule):
        # CSS Nesting's cssom: the nested declarations rule is its
        # declaration block, with no selector and no braces.
        text = _rule_declarations_text(rule, include_unsupported)
        if text:
            lines.append(prefix + text)
        return None
    if isinstance(rule, stylesheet.StyleRule):
        header = f"{serialize_selector(rule.selector)} {{"
        decls = _rule_declarations_text(rule, include_unsupported)
        children = _visible_children(rule.rules, include_unsupported)
        if not children:
            lines.append(
                f"{prefix}{header} {decls} }}" if decls else prefix + header + " }"
            )
            return None
        lines.append(prefix + header)
        if decls:
            # CSSOM prepends the declarations to the child rules as one item.
            lines.append("  " + decls)
        return [children, 0]
    if isinstance(
        rule,
        (
            stylesheet.MediaRule,
            stylesheet.SupportsRule,
            stylesheet.LayerBlockRule,
            stylesheet.ScopeRule,
            stylesheet.ContainerRule,
        ),
    ):
        children = _visible_children(rule.rules, include_unsupported)
        header = prefix + _block_header(rule)
        if not children:
            lines.append(header + " }")
            return None
        lines.append(header)
        return [children, 0]
    if isinstance(rule, stylesheet.FontFaceRule):
        decls = _font_face_declarations_text(rule, include_unsupported)
        if decls:
            lines.append(f"{prefix}@font-face {{ {decls} }}")
        else:
            lines.append(f"{prefix}@font-face {{ }}")
        return None
    if isinstance(rule, stylesheet.PropertyRule):
        text = (
            f"{prefix}@property {serialize_identifier(rule.name)} {{"
            f" syntax: {serialize_string(rule.syntax)};"
            f" inherits: {'true' if rule.inherits else 'false'};"
        )
        if rule.initial_value is not None:
            value = _custom_text(rule.initial_value, computed=False)
            text += f" initial-value: {value};"
        lines.append(text + " }")
        return None
    if isinstance(rule, stylesheet.KeyframesRule):
        children = _visible_children(rule.rules, include_unsupported)
        header = prefix + "@keyframes " + _keyframes_name_text(rule.name) + " {"
        if not children:
            lines.append(header + " }")
            return None
        lines.append(header)
        return [children, 0]
    if isinstance(rule, stylesheet.KeyframeRule):
        selectors = ", ".join(serialize_number(offset) + "%" for offset in rule.offsets)
        decls = _rule_declarations_text(rule, include_unsupported)
        if decls:
            lines.append(f"{prefix}{selectors} {{ {decls} }}")
        else:
            lines.append(f"{prefix}{selectors} {{ }}")
        return None
    if isinstance(rule, stylesheet.LayerStatementRule):
        names = ", ".join(_layer_path_text(name) for name in rule.names)
        lines.append(f"{prefix}@layer {names};")
        return None
    if isinstance(rule, stylesheet.NamespaceRule):
        name = "" if rule.prefix is None else serialize_identifier(rule.prefix) + " "
        lines.append(f"{prefix}@namespace {name}{serialize_url(rule.uri)};")
        return None
    if isinstance(rule, stylesheet.ImportRule):
        lines.append(prefix + _import_text(rule))
        return None
    if isinstance(rule, parser.AtRule):
        lines.append(prefix + _raw_at_rule_text(rule))
        return None
    raise TypeError(f"cannot serialize a rule of type {type(rule).__name__}")


def _rule_text(rule, include_unsupported):
    """One rule's serialization, nested rules included, iteratively.

    The parser walks deeply nested blocks with an explicit stack; this
    matches it, so 10,000 nested rules serialize without recursion. A
    ``ParseError`` (an invalid rule the stylesheet keeps as a marker, such
    as a stray ``}``) writes nothing.
    """
    if isinstance(rule, parser.ParseError):
        return ""
    lines = []
    stack = []
    current, prefix = rule, ""
    while True:
        frame = _start_rule(current, prefix, lines, include_unsupported)
        if frame is None:
            while True:
                if not stack:
                    return "\n".join(lines)
                top = stack[-1]
                if top[1] < len(top[0]):
                    current, prefix = top[0][top[1]], "  "
                    top[1] += 1
                    break
                lines.append("}")
                stack.pop()
        else:
            stack.append(frame)
            # Descend into the frame's first child.
            current, prefix = frame[0][0], "  "
            frame[1] = 1


def _supports_argument_text(condition):
    """The inner text of an import's ``supports()`` condition.

    A declaration term's normalized text is parenthesized and the function
    already supplies the parentheses, so one pair that wraps the whole
    text is dropped: ``supports(display: flex)``, not
    ``supports((display: flex))``. The reparse accepts both; this is the
    form browsers write.
    """
    text = str(condition)
    if not (text.startswith("(") and text.endswith(")")):
        return text
    depth = 0
    for index, char in enumerate(text):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0 and index != len(text) - 1:
                # The first group ends before the text does: not one pair.
                return text
    return text[1:-1] if depth == 0 else text


def _import_text(rule):
    """An ``@import`` rule: URL, layer, supports condition, media list."""
    parts = ["@import " + serialize_url(rule.href)]
    if rule.layer is not None:
        if isinstance(rule.layer[0], stylesheet.AnonymousLayer):
            # A bare "layer" keyword: the anonymous layer has no name.
            parts.append(" layer")
        else:
            parts.append(" layer(" + _layer_path_text(rule.layer) + ")")
    if rule.supports is not None:
        parts.append(" supports(" + _supports_argument_text(rule.supports) + ")")
    if rule.media is not None and str(rule.media):
        # CSSOM writes the media only when the list is not empty.
        parts.append(" " + str(rule.media))
    return "".join(parts) + ";"


def _raw_at_rule_text(rule):
    """A raw at-rule in its source form: prelude and block as written."""
    prelude = component_values_text(rule.prelude, trim=True)
    header = "@" + serialize_identifier(rule.name) + (" " + prelude if prelude else "")
    if rule.content is None:
        return header + ";"
    content = component_values_text(rule.content, trim=True)
    if not content:
        return header + " { }"
    return f"{header} {{ {content} }}"


def _sheet_has_imports(sheet):
    """Whether the sheet contains an ``@import``, loaded or not.

    Imports are only parsed at a sheet's top level, so one scan suffices.
    An import inside a wrapping block would be dropped on reparse, so an
    import whose sheet has one stays as the ``@import`` rule.
    """
    return any(isinstance(rule, stylesheet.ImportRule) for rule in sheet.rules)


def _inline_cutoff(rules):
    """The index of the last import that must stay an ``@import`` rule.

    Only the imports after it are inlined: their wrapped rules keep their
    position after every kept import, so the import section stays valid
    and every rule keeps its source position. An import is kept when it
    did not load, or when its sheet itself contains an import.
    """
    cutoff = -1
    for index, rule in enumerate(rules):
        if isinstance(rule, stylesheet.ImportRule) and (
            rule.stylesheet is None or _sheet_has_imports(rule.stylesheet)
        ):
            cutoff = index
    return cutoff


def _wrap_block(header, items):
    """Wrap a group's child items, already indented, in one block.

    ``items`` is the block's children with each one's first line indented
    two spaces, or ``""`` when there are none.
    """
    if not items:
        return header + " { }"
    return header + " {\n" + items + "\n}"


def _group_items(rules, include_unsupported):
    """A group's child rules, each one's first line indented two spaces."""
    items = [
        text
        for text in (_rule_text(rule, include_unsupported) for rule in rules)
        if text
    ]
    return "\n".join("  " + item for item in items)


def _inlined_import_text(rule, include_unsupported):
    """A loaded import's contents, wrapped so the meaning stays the same.

    The wraps nest media outermost, supports, then layer, because the
    resolver indexes an import's layer only when its supports condition
    and media both match; an ``@layer`` block inside them declares the
    layer under exactly the same conditions. The first wrap takes the
    imported rules as its items and every later one takes the previous
    block as its single item. With no layer, supports condition or media
    list the rules are already top-level and need no wrap.

    Relative URLs in the imported rules are resolved against the imported
    sheet's URL (its resolved ``url``, else the ``href`` as written), so
    ``url(f.woff)`` in ``s/a.css`` becomes ``url("s/f.woff")`` or the
    absolute URL; fragment-only URLs stay as written.
    """
    token = _URL_BASE.set(rule.url if rule.url is not None else rule.href)
    try:
        return _inlined_import_body(rule, include_unsupported)
    finally:
        _URL_BASE.reset(token)


def _inlined_import_body(rule, include_unsupported):
    """:func:`_inlined_import_text` without the URL context."""
    wraps = []
    if rule.layer is not None:
        if isinstance(rule.layer[0], stylesheet.AnonymousLayer):
            wraps.append("@layer")
        else:
            wraps.append("@layer " + _layer_path_text(rule.layer))
    if rule.supports is not None:
        wraps.append("@supports " + str(rule.supports))
    if rule.media is not None and str(rule.media):
        wraps.append("@media " + str(rule.media))
    if not wraps:
        return "\n".join(
            text
            for text in (
                _rule_text(child, include_unsupported)
                for child in rule.stylesheet.rules
            )
            if text
        )
    body = _group_items(rule.stylesheet.rules, include_unsupported)
    for index, header in enumerate(wraps):
        items = body if index == 0 else "  " + body
        body = _wrap_block(header, items)
    return body
