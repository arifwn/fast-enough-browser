"""Turn specified values, computed values and declaration blocks back into CSS text.

This is a public module (roadmap step 7a), following CSSOM's serializing
idioms ("2.1. Common Serializing Idioms"), CSS Values 4's math-function
serialization ("10.13") and CSS Syntax 3's round-trip rule ("9.
Serialization", the empty comment between tokens that would otherwise merge).
Step 7b will serialize rules, whole style sheets and selectors on top of it.

The entry points:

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

Two documented deviations from the spec text, both matching what browsers
do: a specified color serializes through :func:`~fastenough.css.values.serialize_color`
(the source form is not kept, and CSSOM routes a declared sRGB value through
the resolving rules anyway), and every number is written with full
``repr`` precision rather than CSSOM's six decimals, because every
serialization here must parse back to the exact same value. A color's alpha
is the one place the spec itself rounds (CSS Color 4 "16.1.2" writes six
decimals), so a color round-trips up to its serialized form, which is the
most any CSSOM-conformant serializer can promise.

This module may import ``tokenizer``, ``parser``, ``values``,
``properties`` and ``_calc``; nothing in those modules imports it back.
"""

from __future__ import annotations

import math

from . import _calc, parser, properties, values

__all__ = [
    "serialize_computed",
    "serialize_declaration_block",
    "serialize_identifier",
    "serialize_math_function",
    "serialize_number",
    "serialize_shorthand",
    "serialize_specified",
    "serialize_string",
    "serialize_url",
]


# -- CSSOM serializing idioms --------------------------------------------------


def _escaped_code_point(char):
    """``\\`` plus the code point in hex plus one space (the spec's escape)."""
    return "\\" + format(ord(char), "x") + " "


def _plain_ident_char(char):
    """Whether a character is an ident code point that needs no escape."""
    return char in "-_" or (char.isascii() and char.isalnum()) or ord(char) >= 0x80


def serialize_identifier(text):
    """Serialize an identifier exactly as CSSOM's "serialize an identifier"."""
    out = []
    for index, char in enumerate(text):
        code = ord(char)
        if code == 0:
            out.append("\ufffd")
        elif (
            code <= 0x1F
            or code == 0x7F
            or (char.isdigit() and (index == 0 or (index == 1 and text[0] == "-")))
        ):
            out.append(_escaped_code_point(char))
        elif index == 0 and char == "-" and len(text) == 1:
            out.append("\\-")
        elif _plain_ident_char(char):
            out.append(char)
        else:
            out.append("\\" + char)
    return "".join(out)


def serialize_string(text):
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


def serialize_url(text):
    """Serialize a URL exactly as CSSOM's "serialize a URL"."""
    return "url(" + serialize_string(text) + ")"


def serialize_number(value):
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


def component_values_text(items):
    """Serialize component values, inserting ``/**/`` where CSS Syntax 3
    requires it.

    Tokens keep their exact source text, so a value that came from one
    source round-trips as written. A value assembled from several sources
    (a computed custom property after ``var()`` substitution) can contain two
    adjacent tokens that would re-tokenize differently; the empty comment
    keeps the round trip. Iterative, so nesting is no limit.
    """
    parts = []
    # Frames are [items, position, closing text, trailing pair key]. The
    # trailing key is the last token written in this frame, or None after a
    # bracket, a whitespace token or the start.
    stack = [[list(items), 0, None, None]]
    while stack:
        frame = stack[-1]
        items, position, closing, trailing = frame
        if position >= len(items):
            stack.pop()
            if closing is not None:
                parts.append(closing)
                if stack:
                    stack[-1][3] = None
            elif stack:
                # An unclosed block or function leaves its last inner token
                # adjacent to whatever follows the whole construct.
                stack[-1][3] = trailing
            continue
        frame[1] += 1
        component = items[position]
        if isinstance(component, parser.SimpleBlock):
            parts.append(component.type[0])
            frame[3] = None
            stack.append(
                [
                    list(component.content),
                    0,
                    component.type[1] if component.closed else None,
                    None,
                ]
            )
        elif isinstance(component, parser.Function):
            parts.append(component.name_source_text)
            parts.append("(")
            frame[3] = None
            stack.append(
                [list(component.arguments), 0, ")" if component.closed else None, None]
            )
        elif isinstance(component, parser.ParseError):
            continue
        else:
            if component.type == "whitespace":
                frame[3] = None
                parts.append(component.source_text)
                continue
            key = _pair_key(component)
            if trailing is not None and key in _NEEDS_COMMENT.get(trailing, ()):
                parts.append("/**/")
            parts.append(component.source_text)
            frame[3] = key
    return "".join(parts)


# -- Values ---------------------------------------------------------------------


def _custom_text(value, computed):
    """The text of a custom property value: a component tuple or a keyword."""
    if isinstance(value, str):
        # One of the five CSS-wide keywords, already lowercased.
        return value
    if computed:
        # Substitution can place tokens from different sources next to each
        # other, so the comment rule applies.
        return component_values_text(value).strip()
    # A specified value came from one source, so its own text round-trips.
    return parser.source_text(value).strip()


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


def _single_value_text(value):
    """The text of one non-tuple specified value, by its type."""
    if isinstance(value, str):
        # A keyword, including the CSS-wide ones and "currentcolor".
        return value
    if isinstance(value, values.Length):
        return serialize_number(value.value) + value.unit
    if isinstance(value, values.Percentage):
        return serialize_number(value.value) + "%"
    if isinstance(value, (int, float)):
        return serialize_number(value)
    if isinstance(value, values.Color):
        return values.serialize_color(value)
    if isinstance(value, values.Calc):
        return serialize_math_function(value)
    if isinstance(value, properties.PendingSubstitution):
        # The CSSOM rule (getPropertyValue): a longhand holds the pending
        # value's component values only when it was declared on the longhand
        # itself; from a shorthand it holds nothing to say.
        raise TypeError("PendingSubstitution needs the property name")
    raise ValueError(f"cannot serialize value {value!r}")


def serialize_specified(name, value):
    """The CSSOM serialization of one specified value.

    ``name`` is a longhand or custom property name (as
    :func:`~fastenough.css.properties.parse_declaration` returns) and
    ``value`` the specified value it produced. A ``PendingSubstitution``
    serializes as its source text when the declaration named ``name`` and as
    the empty string when a shorthand produced it. Raises ``ValueError`` for
    a name this engine does not know or a value of the wrong shape.
    """
    if name.startswith("--"):
        return _custom_text(value, computed=False)
    if name not in properties.LONGHANDS:
        raise ValueError(f"unknown property {name!r}")
    if isinstance(value, properties.PendingSubstitution):
        if value.property == name:
            return parser.source_text(value.value).strip()
        return ""
    if isinstance(value, values.GenericFamily):
        return serialize_identifier(value.keyword)
    if isinstance(value, tuple):
        if name == "font-family":
            return ", ".join(_family_text(family) for family in value)
        if name == "border-spacing":
            # The shortest form: one length when both are equal, as CSSOM's
            # "omit what does not change the meaning" gives.
            if value[0] == value[1]:
                return _single_value_text(value[0])
            return " ".join(_single_value_text(item) for item in value)
        raise ValueError(f"cannot serialize tuple {value!r} for {name!r}")
    if isinstance(value, frozenset):
        if name != "text-decoration-line":
            raise ValueError(f"cannot serialize set {value!r} for {name!r}")
        lines = [line for line in _TEXT_DECORATION_LINE_ORDER if line in value]
        return " ".join(lines) if lines else "none"
    return _single_value_text(value)


def serialize_computed(name, value):
    """The serialization of one computed value, as ``ComputedStyle`` holds it.

    Computed lengths are ``Npx``, a ``line-height`` number is a bare number
    (a multiplier, not pixels), and a computed custom property goes through
    the comment rule, because ``var()`` substitution can join tokens that
    never sat next to each other in the source. This is the computed value,
    not the resolved value a browser's ``getComputedStyle`` would report.
    """
    if name.startswith("--"):
        return _custom_text(value, computed=True)
    if name not in properties.LONGHANDS:
        raise ValueError(f"unknown property {name!r}")
    if isinstance(value, values.Number):
        return serialize_number(value.value)
    if isinstance(value, bool):
        raise TypeError(f"cannot serialize {value!r} for {name!r}")
    if isinstance(value, (int, float)):
        if name == "font-weight":
            return serialize_number(value)
        return serialize_number(value) + "px"
    if isinstance(value, values.Length):
        # Not a computed shape, but writing it keeps the function total.
        return serialize_number(value.value) + value.unit
    if isinstance(value, values.Percentage):
        return serialize_number(value.value) + "%"
    if isinstance(value, values.Calc):
        return serialize_math_function(value, computed=True)
    if isinstance(value, tuple):
        if name == "font-family":
            return ", ".join(_family_text(family) for family in value)
        if name == "border-spacing":
            if value[0] == value[1]:
                return serialize_computed("border-spacing", value[0])
            return " ".join(
                serialize_computed("border-spacing", item) for item in value
            )
        raise ValueError(f"cannot serialize tuple {value!r} for {name!r}")
    if isinstance(value, frozenset):
        return serialize_specified(name, value)
    if isinstance(value, str):
        # A keyword, including a defensive "currentcolor".
        return value
    if isinstance(value, values.Color):
        return values.serialize_color(value)
    if isinstance(value, values.GenericFamily):
        return serialize_identifier(value.keyword)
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
        if computed:
            # Every float in a computed tree is resolved pixels.
            if not math.isfinite(node):
                return _keyword_text(node, "px")
            return serialize_number(node) + "px"
        if not math.isfinite(node):
            return _keyword_text(node, None)
        return serialize_number(node)
    if isinstance(node, values.Percentage):
        if not math.isfinite(node.value):
            return _keyword_text(node.value, "%")
        return serialize_number(node.value) + "%"
    if not math.isfinite(node.value):
        return _keyword_text(node.value, node.unit)
    return serialize_number(node.value) + node.unit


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
            # In a computed tree a float is a px dimension, not a number.
            (dimensions if computed else numbers).append(child)
        elif isinstance(child, values.Percentage):
            percentages.append(child)
        else:
            dimensions.append(child)
    dimensions.sort(
        key=lambda item: item.unit if isinstance(item, values.Length) else "px"
    )
    return numbers + percentages + dimensions + rest


def _negated(node):
    if isinstance(node, float):
        return -node
    if isinstance(node, values.Percentage):
        return values.Percentage(-node.value)
    return values.Length(-node.value, node.unit)


def _calc_child_text(node, computed):
    """A serialized child of an operator node, with the parens the draft
    puts around nested Sum, Negate, Product and Invert nodes."""
    if not isinstance(node, tuple):
        return _leaf_text(node, computed)
    kind, payload = node
    if kind == "sum":
        return "(" + _sum_text(payload, computed) + ")"
    if kind == "product":
        return "(" + _product_text(payload, computed) + ")"
    if kind == "negate":
        return "(-1 * " + _calc_child_text(payload, computed) + ")"
    if kind == "invert":
        return "(1 / " + _calc_child_text(payload, computed) + ")"
    # min(), max() and clamp(): the arguments joined by ", ", with the
    # outermost parens of an argument removed, as the draft says.
    arguments = []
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


def serialize_math_function(calc, *, computed=False):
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
    if kind == "sum":
        return "calc(" + _sum_text(payload, computed) + ")"
    if kind == "product":
        return "calc(" + _product_text(payload, computed) + ")"
    if kind in ("negate", "invert"):
        return "calc(" + _calc_child_text(tree, computed) + ")"
    return _calc_child_text(tree, computed)


# -- Shorthands and declaration blocks ------------------------------------------


def _values_match(first, second):
    """Value equality for shorthand decisions: math functions compare after
    specified-time simplification, colors through their serialization."""
    if isinstance(first, values.Calc) and isinstance(second, values.Calc):
        return _calc.simplify_specified(first.expression) == _calc.simplify_specified(
            second.expression
        )
    if isinstance(first, values.Color) and isinstance(second, values.Color):
        return values.serialize_color(first) == values.serialize_color(second)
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
        if longhand in shorthand.longhands
    ]
    candidates.sort()
    candidates.sort(key=lambda name: -len(properties.SHORTHANDS[name].longhands))
    return tuple(candidates)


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


def _shorthand_text(name, mapping):
    """The candidate shorthand value, before the round-trip check."""
    if name in ("margin", "padding", "inset"):
        return _box_text(properties.SHORTHANDS[name], mapping)
    if name in ("border-width", "border-style", "border-color"):
        return _box_text(properties.SHORTHANDS[name], mapping)
    if name == "border":
        return _border_text(mapping)
    if name in ("border-top", "border-right", "border-bottom", "border-left"):
        return _border_side_text(mapping, name[len("border-") :])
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
        return _omit_initial_text(mapping, ("list-style-type", "list-style-position"))
    if name == "text-decoration":
        return _omit_initial_text(
            mapping,
            ("text-decoration-line", "text-decoration-style", "text-decoration-color"),
        )
    if name == "background":
        # The one tracked component is never omitted: dropping it would
        # leave no shorthand form at all.
        return serialize_specified("background-color", mapping["background-color"])
    raise AssertionError(f"unknown shorthand {name!r}")


def serialize_shorthand(name, values_by_longhand):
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
            return parser.source_text(first.value).strip()
        return ""
    if any(
        isinstance(value, properties.PendingSubstitution)
        or (isinstance(value, str) and value in properties.CSS_WIDE_KEYWORDS)
        for value in values
    ):
        # A keyword or pending value mixed with plain values.
        return ""
    text = _shorthand_text(name, mapping)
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
    return f"{name}: {text}" + (" !important" if important else "") + ";"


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
        text = parser.source_text(value.value).strip()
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


def serialize_declaration_block(longhands, *, computed=False):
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
    for declaration in longhands:
        if declaration.name not in order:
            order[declaration.name] = len(order)
        previous = reduced.get(declaration.name)
        if previous is not None and previous.important and not declaration.important:
            # An important declaration beats a later normal one in the same
            # block, as the cascade decides; the block must keep it.
            continue
        reduced[declaration.name] = declaration
    names = sorted(reduced, key=order.__getitem__)

    restores, covered = _pending_restores(names, reduced, order)
    parts = list(restores)
    already = set()
    for name in names:
        if name in already or name in covered:
            continue
        declaration = reduced[name]
        if not name.startswith("--"):
            emitted = False
            for shorthand in _shorthand_candidates(name):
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
