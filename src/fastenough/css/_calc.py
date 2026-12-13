"""Math functions of CSS Values 4: ``calc()`` and its family.

Private helpers behind ``css.values`` and ``css.properties``: the parser, the
type checker, the compute-time simplifier and the evaluator for the math
functions of CSS Values 4 (roadmap steps 6a and 11a). Besides the four below
these are ``round()``, ``mod()``, ``rem()``, ``abs()``, ``sign()``, ``sin()``,
``cos()``, ``tan()``, ``asin()``, ``acos()``, ``atan()``, ``atan2()``,
``pow()``, ``sqrt()``, ``hypot()``, ``log()`` and ``exp()``, each a node named
after it (``round()`` carries its strategy, as in ``round-up``). This module may import the
tokenizer, the parser and ``values``; ``values`` and ``properties`` call into
it, so it must never import ``properties`` (or ``cascade``, ``dom`` or
``selectors``) and it stays standard library only.

Grammar ("10.8. Syntax")::

    <calc()>   = calc( <calc-sum> )
    <min()>    = min( <calc-sum># )
    <max()>    = max( <calc-sum># )
    <clamp()>  = clamp( <calc-sum>, <calc-sum>, <calc-sum> )
    <calc-sum> = <calc-product> [ [ '+' | '-' ] <calc-product> ]*
    <calc-value> = <number> | <dimension> | <percentage> | <calc-keyword>
                 | ( <calc-sum> ) | <math-function>

``+`` and ``-`` must have whitespace on both sides; ``*`` and ``/`` need none.
The tokenizer makes ``1px+2px`` and ``1px -2px`` single dimension tokens, so
those inputs arrive as two values with no operator and fail naturally. The
constants ``e``, ``pi``, ``infinity``, ``-infinity`` and ``NaN`` are
``<number>``s, ASCII case-insensitive, and resolve at parse time.

Type checking follows the current Editor's Draft's relaxed rules ("10.9. Type
Checking"), which the major browsers shipped as "CSS typed arithmetic": ``*``
and ``/`` accept any operand types and the result type is the product of the
operand types, so ``calc(1px * 1px / 1px)`` is a valid ``<length>`` and
``calc(100% / 1px)`` a valid ``<number>`` (invalid for ``width``, which does
not accept numbers). A sum's terms must share one type, and a type matches a
category only through its exponent map: ``{}`` is ``<number>`` and
``{length: 1}`` is ``<length>``. Length and angle dimension leaves are
accepted (step 9c added ``values.Angle`` for color hues and gradient angles),
so ``calc(10deg / 10deg)`` is a valid number; time, frequency and resolution
leaves remain invalid. The contexts decide how a percentage leaf is typed:
against a length for the layout properties, as a plain percentage for a color
channel, or as either a number or a percentage for a channel that accepts
both (the two must never be summed).

The calculation tree (the draft's "parse a calculation") is a tuple per
operator with the children as a tuple, or a single child for the unary
operators, so trees are immutable and hashable:

- leaves: ``float`` (numbers, and computed pixels), ``values.Length`` (a
  specified length, any unit) and ``values.Percentage``;
- ``("sum", (child, ...))``, ``("product", (child, ...))`` (a ``/`` right-hand
  operand is an ``("invert", child)`` node, per the draft), ``("negate",
  child)`` (a ``-`` right-hand operand), ``("min", (child, ...))``,
  ``("max", (child, ...))`` and ``("clamp", (min, val, max))``, which is
  ``max(MIN, min(VAL, MAX))`` and favors the minimum.

A specified ``Calc`` keeps the parse tree unsimplified (there is no
serializer yet, and algebraic simplification does not change validity); the
compute-time simplifier follows the draft's "simplify a calculation tree"
where it affects the computed value's type. Following its note, percentages
block ``min()``/``max()``/``clamp()`` simplification (a negative basis can
flip the comparison), so ``min(50%, 60%)`` stays a computed ``Calc`` rather
than folding to ``50%``.

Infinities and NaN ("10.9.2") follow IEEE inside the tree: ``1px / 0`` is
infinity, ``0 / 0`` is NaN, signed zeros keep their sign, and only a
top-level result is censored (NaN to zero) or clamped to the property's
range. One documented deviation: a computed ``Calc`` that still contains a
percentage cannot wait for its basis, and a ``ComputedStyle`` must never hold
``inf`` or ``nan``, so unresolved leaf values are clamped to the finite float
range (NaN to zero) when they are stored; the range clamp in
:meth:`fastenough.css.values.Calc.resolve` keeps that answer-preserving
except for trees whose infinities cancel to a NaN, such as
``calc(infinity% / infinity% * 1px)``.
"""

from __future__ import annotations

import math
import sys

from . import parser as _parser
from . import tokenizer as _tokens
from . import values

# Nesting cap: every function or parenthesized block level counts, the
# outermost math function being 1. Deeper input is invalid, never a
# RecursionError, matching the spec's "at least 32 levels of nesting".
MAX_CALC_DEPTH = 32

_ROUND_STRATEGIES = frozenset({"nearest", "up", "down", "to-zero"})
# Functions of one <number> (or, for the three that take one, an <angle>).
_TRIG = frozenset({"sin", "cos", "tan"})
_ARC = frozenset({"asin", "acos", "atan"})
# name -> accepted argument counts.
_ARITY = {
    "abs": (1,),
    "sign": (1,),
    "sin": (1,),
    "cos": (1,),
    "tan": (1,),
    "asin": (1,),
    "acos": (1,),
    "atan": (1,),
    "atan2": (2,),
    "sqrt": (1,),
    "exp": (1,),
    "pow": (2,),
    "log": (1, 2),
    "mod": (2,),
    "rem": (2,),
}
MATH_FUNCTIONS = frozenset(
    {"calc", "min", "max", "clamp", "round", "hypot"} | _ARITY.keys()
)
# The tree operators with a single child; every other operator node holds a
# tuple of children. ``round()``'s strategy is part of the operator name.
_UNARY_OPERATORS = frozenset({"negate", "invert"})

# The <calc-keyword> constants, ASCII case-insensitive. They are <number>s
# and resolve at parse time.
_CONSTANTS = {
    "e": math.e,
    "pi": math.pi,
    "infinity": math.inf,
    "-infinity": -math.inf,
    "nan": math.nan,
}

# Property contexts. They decide the <percentage> leaf's type (the draft
# types a percentage against the value it resolves to, and every
# percentage-capable property in the table resolves against a length) and
# which result categories the context accepts.
NUMBER = 0
LENGTH = 1
LENGTH_PERCENTAGE = 2
# line-height accepts <number> or <length-percentage>; the two must not mix,
# so its percentages are typed against the length resolution and the result
# category decides the branch.
NUMBER_OR_LENGTH_PERCENTAGE = 3
# A plain <percentage>, with no property type to resolve it against (the
# color channels of step 9c and the `opacity`/`font-width` gaps of 9a).
PERCENTAGE = 4
# A color channel that accepts either <number> or <percentage> but, as the
# type algebra says, never a sum of the two.
NUMBER_OR_PERCENTAGE = 5
# A <hue> position: <angle> leaves (step 9c, also used by gradient angles).
ANGLE = 6
# An <angle-percentage> (step 9d: conic gradient stops and `from` angles):
# a percentage is typed against an angle, the way the length-percentage
# contexts type one against a length.
ANGLE_PERCENTAGE = 7
# A <time> (step 9e: transition and animation durations and delays).
TIME = 8
# A <flex> (step 9f: grid track breadth ``fr`` unit).
FLEX = 9
# A <length-percentage> or <flex> (step 9f: grid track breadth).
LENGTH_PERCENTAGE_OR_FLEX = 10


class Px(float):
    """A resolved ``<length>`` in pixels inside a computed tree.

    Behaves as the float it is; the type tells the type checker and the
    serializer that it is not a ``<number>``.
    """

    __slots__ = ()


class Deg(float):
    """A resolved ``<angle>`` in degrees inside a calculation tree."""

    __slots__ = ()


def _tag(value, node_type):
    """Mark a resolved ``value`` of a calculation of ``node_type``."""
    exponents = node_type[0] if node_type is not None else ()
    if exponents == (("length", 1),):
        return Px(value)
    if exponents == (("angle", 1),):
        return Deg(value)
    return float(value)


# A type is (exponents, hint): exponents is a sorted tuple of (dimension,
# power) pairs with power != 0, and hint is the percent hint or None. The
# dimensions are "length", "percent" and "angle" (see the module docstring).
_NUMBER_TYPE = ((), None)
_LENGTH_TYPE = ((("length", 1),), None)
_PERCENTAGE_LEAF_TYPE = ((("length", 1),), "length")
_PLAIN_PERCENTAGE_TYPE = ((("percent", 1),), "percent")
_ANGLE_TYPE = ((("angle", 1),), None)
_ANGLE_PERCENTAGE_LEAF_TYPE = ((("angle", 1),), "angle")
_TIME_TYPE = ((("time", 1),), None)
_FLEX_TYPE = ((("flex", 1),), None)

# Canonical angle unit for a simplified or computed angle calculation.
ANGLE_FACTORS = {
    "deg": 1.0,
    "grad": 0.9,
    "rad": 180.0 / math.pi,
    "turn": 360.0,
}

# Canonical time unit (seconds).
TIME_FACTORS = {
    "s": 1.0,
    "ms": 0.001,
}

# Conversion factors from the absolute length units to the canonical unit
# for <length> (px). ``properties`` reuses this table when it computes
# lengths, so the two modules can never disagree on a factor.
ABSOLUTE_LENGTH_FACTORS = {
    "px": 1.0,
    "in": 96.0,
    "cm": 96.0 / 2.54,
    "mm": 96.0 / 25.4,
    "q": 96.0 / 101.6,
    "pt": 96.0 / 72.0,
    "pc": 16.0,
}

# Percentage leaf type per context: None means a percentage is a type
# failure there (a <length> or <number> context).
_PERCENTAGE_LEAF = {
    NUMBER: None,
    LENGTH: None,
    LENGTH_PERCENTAGE: _PERCENTAGE_LEAF_TYPE,
    NUMBER_OR_LENGTH_PERCENTAGE: _PERCENTAGE_LEAF_TYPE,
    PERCENTAGE: _PLAIN_PERCENTAGE_TYPE,
    NUMBER_OR_PERCENTAGE: _PLAIN_PERCENTAGE_TYPE,
    ANGLE: None,
    ANGLE_PERCENTAGE: _ANGLE_PERCENTAGE_LEAF_TYPE,
    TIME: None,
    FLEX: None,
    LENGTH_PERCENTAGE_OR_FLEX: _PERCENTAGE_LEAF_TYPE,
}


def _accepts(context, node_type):
    exponents = node_type[0]
    if context == NUMBER:
        return exponents == ()
    if context == NUMBER_OR_LENGTH_PERCENTAGE:
        return exponents in ((), (("length", 1),))
    if context == PERCENTAGE:
        return exponents == (("percent", 1),)
    if context == NUMBER_OR_PERCENTAGE:
        return exponents in ((), (("percent", 1),))
    if context == ANGLE:
        return exponents == (("angle", 1),)
    if context == ANGLE_PERCENTAGE:
        return exponents == (("angle", 1),)
    if context == TIME:
        return exponents == (("time", 1),)
    if context == FLEX:
        return exponents == (("flex", 1),) and node_type[1] is None
    if context == LENGTH_PERCENTAGE_OR_FLEX:
        return exponents == (("length", 1),) or (
            exponents == (("flex", 1),) and node_type[1] is None
        )
    return exponents == (("length", 1),)


def _ascii_lower(value: str) -> str:
    return value.lower() if value.isascii() else value


def _merge_exponents(left, right, sign):
    """Componentwise add ``right`` (times ``sign``) into ``left`` exponents."""
    powers = dict(left)
    for dimension, power in right:
        total = powers.get(dimension, 0) + sign * power
        if total == 0:
            powers.pop(dimension, None)
        else:
            powers[dimension] = total
    return tuple(sorted(powers.items()))


def _add_types(left, right):
    """Add two types; a sum's terms must share one type."""
    if left[0] != right[0]:
        return None
    if left[1] is not None and right[1] is not None and left[1] != right[1]:
        return None
    return (left[0], left[1] if left[1] is not None else right[1])


def _multiply_types(left, right):
    if left[1] is not None and right[1] is not None and left[1] != right[1]:
        return None
    exponents = _merge_exponents(left[0], right[0], 1)
    return (exponents, left[1] if left[1] is not None else right[1])


def _invert_type(node_type):
    return (_merge_exponents((), node_type[0], -1), node_type[1])


def _type_of(node, percentage=_PERCENTAGE_LEAF_TYPE):
    """The result type of a calculation tree node, as ``(exponents, hint)``.

    A parse already computed this bottom up; this recomputes it for a tree
    that the parser accepted, so it never returns ``None`` for valid input.
    By default a percentage leaf is typed against the length resolution,
    exactly as the ``NUMBER_OR_LENGTH_PERCENTAGE`` context types it; a plain
    percentage context passes ``_PLAIN_PERCENTAGE_TYPE``.
    """
    if isinstance(node, float):
        if isinstance(node, Px):
            return _LENGTH_TYPE
        if isinstance(node, Deg):
            return _ANGLE_TYPE
        return _NUMBER_TYPE
    if isinstance(node, values.Percentage):
        return percentage
    if isinstance(node, values.Length):
        return _LENGTH_TYPE
    if isinstance(node, values.Angle):
        return _ANGLE_TYPE
    if isinstance(node, values.Time):
        return _TIME_TYPE
    if isinstance(node, values.Flex):
        return _FLEX_TYPE
    kind, payload = node
    if kind == "channel":
        return _NUMBER_TYPE
    if kind not in ("sum", "min", "max", "clamp", "product", "negate", "invert"):
        types = [_type_of(child, percentage) for child in payload]
        if any(node_type is None for node_type in types):
            return None
        return _function_type(kind, types)
    if kind in ("sum", "min", "max", "clamp"):
        total = None
        for child in payload:
            child_type = _type_of(child, percentage)
            total = child_type if total is None else _add_types(total, child_type)
            if total is None:
                return None
        return total
    if kind == "product":
        total = _NUMBER_TYPE
        for child in payload:
            total = _multiply_types(total, _type_of(child, percentage))
            if total is None:
                return None
        return total
    if kind == "negate":
        return _type_of(payload, percentage)
    # invert
    child_type = _type_of(payload, percentage)
    return None if child_type is None else _invert_type(child_type)


def number_category(expression):
    """Whether the calculation's result type is the number category.

    ``line-height`` accepts ``<number>`` and ``<length-percentage>`` without
    mixing them, and a number-typed calculation (``calc(2)``, but also
    ``calc(1px / 1px)``) computes to a multiplier rather than pixels.
    """
    node_type = _type_of(expression)
    return node_type is not None and node_type[0] == ()


def result_category(calc):
    """The value category of a parsed calculation: ``"number"``,
    ``"percentage"``, ``"length"``, ``"angle"`` or ``None``.

    Step 9c's color channels accept ``<number>`` or ``<percentage>`` but never
    a sum of the two, so the caller needs the category to convert a
    percentage against the channel's reference range.
    """
    node_type = _type_of(calc.expression, _PLAIN_PERCENTAGE_TYPE)
    if node_type is None:
        return None
    exponents = node_type[0]
    if exponents == ():
        return "number"
    if exponents == (("length", 1),):
        return "length"
    if exponents == (("percent", 1),):
        return "percentage"
    if exponents == (("angle", 1),):
        return "angle"
    if exponents == (("time", 1),):
        return "time"
    return None


def numeric_value(calc, channels=None):
    """Evaluate a number-, percentage-, angle- or time-typed calculation now.

    Used where no basis exists: a color channel's percentage has a fixed
    reference range, an angle resolves to degrees and a time to seconds (a
    percentage leaf reads as its numeric value, i.e. against a basis of
    100). The property's range is applied, and a top-level NaN becomes
    zero.
    """
    tree = _resolve_tree(calc.expression, None, None, channels)
    return _finalize(_evaluate(tree, 100.0), calc.minimum, calc.maximum)


def _has_relative_length(node):
    if isinstance(node, values.Length):
        return node.unit not in ABSOLUTE_LENGTH_FACTORS
    if not isinstance(node, tuple):
        return False
    kind, payload = node
    if kind == "channel":
        return False
    if kind in _UNARY_OPERATORS:
        return _has_relative_length(payload)
    return any(_has_relative_length(child) for child in payload)


def is_constant(calc):
    """Whether a parsed ``Calc`` needs no element to be evaluated."""
    return not _has_relative_length(calc.expression)


class _ChannelRef:
    """A channel keyword of a relative color, standing where a value does."""

    __slots__ = ("name",)
    type = "channel"

    def __init__(self, name):
        self.name = name


def bind_channels(item, names, depth=0):
    """``item`` with every identifier in ``names`` turned into a channel
    keyword (a ``<number>``), ready for :func:`parse`."""
    if depth > MAX_CALC_DEPTH:
        return item
    if isinstance(item, _tokens.IdentToken):
        name = _ascii_lower(item.value)
        return _ChannelRef(name) if name in names else item
    if isinstance(item, _parser.Function):
        arguments = [bind_channels(entry, names, depth + 1) for entry in item.arguments]
        return _parser.Function(
            item.name, arguments, item.closed, item.name_source_text
        )
    if isinstance(item, _parser.SimpleBlock):
        content = [bind_channels(entry, names, depth + 1) for entry in item.content]
        return _parser.SimpleBlock(item.type, content, item.closed)
    return item


def parse(item, context, *, minimum=None, maximum=None, constant=False):
    """Parse one math function component value in a property's context.

    ``item`` is a single component value (typically the one item of a
    declaration value). Returns a specified
    :class:`~fastenough.css.values.Calc` carrying the property's
    ``minimum``/``maximum`` range, or ``None`` when the input is not a
    math function of the four (one cut off at the end of input counts as
    closed, as CSS Syntax closes it), has invalid syntax, nests past
    ``MAX_CALC_DEPTH``, or its type does not match ``context``.

    ``constant`` is for values evaluated at parse time (color channels,
    easing functions, ``@font-face`` descriptors): a length whose unit needs
    an element, as in ``calc(1em / 1px)``, is then not accepted.
    """
    if not isinstance(item, _parser.Function):
        return None
    name = _ascii_lower(item.name)
    if name not in MATH_FUNCTIONS:
        return None
    result = _parse_math_function(item, name, context, 1)
    if result is None:
        return None
    node, node_type = result
    if not _accepts(context, node_type):
        return None
    if constant and _has_relative_length(node):
        return None
    return values.Calc(node, minimum=minimum, maximum=maximum)


def _parse_math_function(item, name, context, depth):
    """Parse one math function; returns ``(node, type)`` or ``None``."""
    arguments = item.arguments
    if name == "calc":
        if any(isinstance(entry, _tokens.CommaToken) for entry in arguments):
            return None
        return _parse_sum(arguments, context, depth)
    segments = _split_arguments(arguments)
    kind = name
    if name == "clamp":
        return _parse_clamp(segments, context, depth)
    if name == "round":
        strategy = "nearest"
        first = [item for item in segments[0] if item.type != "whitespace"]
        if len(first) == 1 and isinstance(first[0], _tokens.IdentToken):
            keyword = _ascii_lower(first[0].value)
            if keyword in _ROUND_STRATEGIES:
                strategy = keyword
                segments = segments[1:]
        if len(segments) not in (1, 2):
            return None
        kind = "round-" + strategy
    elif name in _ARITY and len(segments) not in _ARITY[name]:
        return None
    parsed = [_parse_sum(segment, context, depth) for segment in segments]
    if any(entry is None for entry in parsed):
        return None
    children = tuple(node for node, _ in parsed)
    types = [node_type for _, node_type in parsed]
    result_type = _function_type(kind, types)
    if result_type is None:
        return None
    return (kind, children), result_type


def _parse_clamp(segments, context, depth):
    """``clamp(MIN, VAL, MAX)``, where either bound may be ``none``.

    A ``none`` bound leaves a ``min()``, a ``max()`` or the value itself.
    """
    if len(segments) != 3:
        return None
    parsed = []
    for index, segment in enumerate(segments):
        words = [item for item in segment if item.type != "whitespace"]
        if (
            index != 1
            and len(words) == 1
            and isinstance(words[0], _tokens.IdentToken)
            and _ascii_lower(words[0].value) == "none"
        ):
            parsed.append(None)
            continue
        entry = _parse_sum(segment, context, depth)
        if entry is None:
            return None
        parsed.append(entry)
    present = [entry for entry in parsed if entry is not None]
    result_type = _function_type("clamp", [node_type for _, node_type in present])
    if result_type is None:
        return None
    if len(present) == 1:
        return present[0][0], result_type
    children = tuple(node for node, _ in present)
    if parsed[0] is None:
        return ("min", children), result_type
    if parsed[2] is None:
        return ("max", children), result_type
    return ("clamp", children), result_type


def _function_type(kind, types):
    """The result type of a math function over argument types, or ``None``
    when they do not fit (CSS Values 4, "Type Checking")."""
    total = types[0]
    for node_type in types[1:]:
        total = _add_types(total, node_type)
        if total is None:
            return None
    exponents, hint = total
    if kind.startswith("round-"):
        # Only a <number> may omit the step.
        return None if len(types) == 1 and exponents != () else total
    if kind == "sign":
        return ((), hint)
    if kind in _TRIG:
        return ((), hint) if exponents in ((), (("angle", 1),)) else None
    if kind in _ARC:
        return ((("angle", 1),), hint) if exponents == () else None
    if kind == "atan2":
        return ((("angle", 1),), hint)
    if kind in ("pow", "sqrt", "exp", "log"):
        return total if exponents == () else None
    return total


def _split_arguments(arguments):
    """Split function arguments at top-level commas, keeping whitespace."""
    segments = [[]]
    for item in arguments:
        if isinstance(item, _tokens.CommaToken):
            segments.append([])
        else:
            segments[-1].append(item)
    return segments


def _is_sum_operator(item):
    return isinstance(item, _tokens.DelimToken) and item.value in ("+", "-")


def _parse_sum(items, context, depth):
    """Parse a ``<calc-sum>``: products joined by ``+``/``-``, which need
    whitespace on both sides. Returns ``(node, type)`` or ``None``."""
    operators = []  # (index, is_minus)
    for index, item in enumerate(items):
        if _is_sum_operator(item):
            if index == 0 or index + 1 >= len(items):
                return None
            if (
                items[index - 1].type != "whitespace"
                or items[index + 1].type != "whitespace"
            ):
                return None
            operators.append((index, item.value == "-"))

    children = []
    result_type = None
    start = 0
    pending_minus = False
    for operator_index, is_minus in operators:
        parsed = _parse_product(items[start:operator_index], context, depth)
        if parsed is None:
            return None
        node, node_type = parsed
        if pending_minus:
            node = ("negate", node)
        children.append(node)
        result_type = (
            node_type if result_type is None else _add_types(result_type, node_type)
        )
        if result_type is None:
            return None
        start = operator_index + 1
        pending_minus = is_minus
    parsed = _parse_product(items[start:], context, depth)
    if parsed is None:
        return None
    node, node_type = parsed
    if pending_minus:
        node = ("negate", node)
    children.append(node)
    result_type = (
        node_type if result_type is None else _add_types(result_type, node_type)
    )
    if result_type is None:
        return None
    if len(children) == 1:
        return children[0], result_type
    return ("sum", tuple(children)), result_type


def _parse_product(items, context, depth):
    """Parse a ``<calc-product>``: values joined by ``*``/``/`` (no
    whitespace required); ``/`` wraps its right operand in an Invert node."""
    children = []
    types = []
    invert_next = False
    expect_value = True
    for item in items:
        if item.type == "whitespace":
            continue
        if isinstance(item, _tokens.DelimToken) and item.value in ("*", "/"):
            # A leading, doubled or trailing operator.
            if expect_value:
                return None
            invert_next = item.value == "/"
            expect_value = True
            continue
        if not expect_value:
            # Two values without an operator between them.
            return None
        parsed = _parse_value(item, context, depth)
        if parsed is None:
            return None
        node, node_type = parsed
        if invert_next:
            children.append(("invert", node))
            types.append(_invert_type(node_type))
            invert_next = False
        else:
            children.append(node)
            types.append(node_type)
        expect_value = False
    if expect_value:
        # An empty product, or a trailing operator.
        return None
    result_type = types[0]
    for node_type in types[1:]:
        result_type = _multiply_types(result_type, node_type)
        if result_type is None:
            return None
    if len(children) == 1:
        return children[0], result_type
    return ("product", tuple(children)), result_type


def _parse_value(item, context, depth):
    """Parse one ``<calc-value>``; returns ``(node, type)`` or ``None``."""
    if isinstance(item, _ChannelRef):
        return ("channel", item.name), _NUMBER_TYPE
    if isinstance(item, _tokens.NumberToken):
        return float(item.value), _NUMBER_TYPE
    if isinstance(item, _tokens.PercentageToken):
        leaf = _PERCENTAGE_LEAF[context]
        if leaf is None:
            return None
        return values.Percentage(float(item.value)), leaf
    if isinstance(item, _tokens.DimensionToken):
        unit = _ascii_lower(item.unit)
        if unit in values.LENGTH_UNITS:
            return values.Length(float(item.value), unit), _LENGTH_TYPE
        if unit in values.ANGLE_UNITS:
            return values.Angle(float(item.value), unit), _ANGLE_TYPE
        if unit in values.TIME_UNITS:
            return values.Time(float(item.value), unit), _TIME_TYPE
        if unit == "fr":
            return values.Flex(float(item.value)), _FLEX_TYPE
        # Other dimensions (frequency, resolution, ...) are not supported
        # leaves.
        return None
    if isinstance(item, _tokens.IdentToken):
        constant = _CONSTANTS.get(_ascii_lower(item.value))
        if constant is not None:
            return float(constant), _NUMBER_TYPE
        return None
    if isinstance(item, _parser.SimpleBlock):
        if item.type != "()":
            return None
        if depth + 1 > MAX_CALC_DEPTH:
            return None
        return _parse_sum(item.content, context, depth + 1)
    if isinstance(item, _parser.Function):
        name = _ascii_lower(item.name)
        if name not in MATH_FUNCTIONS or depth + 1 > MAX_CALC_DEPTH:
            return None
        return _parse_math_function(item, name, context, depth + 1)
    return None


# -- Computed values --------------------------------------------------------


_MAX_NUMBER = sys.float_info.max


def _clamp_finite(value):
    """Clamp to the finite float range, as ``properties.clamp_number`` does.

    Duplicated here because ``properties`` imports this module, so this
    module must not import it back.
    """
    if value > _MAX_NUMBER:
        return _MAX_NUMBER
    if value < -_MAX_NUMBER:
        return -_MAX_NUMBER
    return float(value)


def _finite(value):
    """Make a scalar that will be stored in a computed value finite."""
    if math.isnan(value):
        return 0.0
    return _clamp_finite(value)


def _reciprocal(value):
    """IEEE ``1 / value``; ``1 / 0`` follows the zero's sign."""
    if value == 0:
        return math.inf if math.copysign(1.0, value) > 0 else -math.inf
    return 1.0 / value


def _css_min(items):
    """IEEE min with the draft's signed-zero rule (0⁻ is less than 0⁺)."""
    if any(math.isnan(item) for item in items):
        return math.nan
    result = min(items)
    if result == 0 and any(
        item == 0 and math.copysign(1.0, item) < 0 for item in items
    ):
        return -0.0
    return result


def _css_max(items):
    if any(math.isnan(item) for item in items):
        return math.nan
    result = max(items)
    if result == 0 and all(
        item == 0 and math.copysign(1.0, item) < 0 for item in items
    ):
        return -0.0
    return result


def _divide(left, right):
    """IEEE ``left / right``."""
    if right != 0:
        return left / right
    if left == 0 or math.isnan(left):
        return math.nan
    return left * _reciprocal(right)


def _round(strategy, value, step):
    """``round()`` (CSS Values 4, "Argument Ranges" of the stepped value
    functions). ``fmod`` keeps the arithmetic exact for any step."""
    step = abs(step)
    if math.isnan(value) or math.isnan(step) or step == 0:
        return math.nan
    if math.isinf(value):
        return math.nan if math.isinf(step) else value
    negative = math.copysign(1.0, value) < 0
    if math.isinf(step):
        if strategy == "up" and value > 0:
            return math.inf
        if strategy == "down" and value < 0:
            return -math.inf
        return -0.0 if negative else 0.0
    remainder = math.fmod(value, step)
    if remainder == 0:
        return value
    toward_zero = value - remainder
    away = toward_zero + math.copysign(step, value)
    lower, upper = (away, toward_zero) if negative else (toward_zero, away)
    # A zero multiple is 0+ below the value and 0- above it.
    if lower == 0:
        lower = 0.0
    if upper == 0:
        upper = -0.0
    if strategy == "nearest":
        return upper if upper - value <= value - lower else lower
    if strategy == "up":
        return upper
    if strategy == "down":
        return lower
    return upper if negative else lower


def _modulus(kind, left, right):
    """``mod()`` takes the divisor's sign, ``rem()`` the dividend's."""
    if math.isnan(left) or math.isnan(right) or right == 0 or math.isinf(left):
        return math.nan
    left_negative = math.copysign(1.0, left) < 0
    right_negative = math.copysign(1.0, right) < 0
    if math.isinf(right):
        return math.nan if kind == "mod" and left_negative != right_negative else left
    result = math.fmod(left, right)
    if kind == "rem":
        return result
    if result == 0:
        return math.copysign(0.0, right)
    if (result < 0) != right_negative:
        result += right
    return result


def _power(base, exponent):
    odd = exponent.is_integer() and int(exponent) % 2 == 1
    try:
        return math.pow(base, exponent)
    except OverflowError:
        return -math.inf if base < 0 and odd else math.inf
    except ValueError:
        if base == 0:
            return math.copysign(math.inf, base) if odd else math.inf
        return math.nan


def _natural_log(value):
    if value == 0:
        return -math.inf
    return math.nan if value < 0 else math.log(value)


def _trig(kind, value, is_angle):
    if math.isinf(value) or math.isnan(value):
        return math.nan
    if is_angle:
        if kind == "tan" and math.fmod(value, 180.0) in (90.0, -90.0):
            # The asymptotes are exact in degrees, so follow the draft.
            return math.inf if math.fmod(value, 360.0) in (90.0, -270.0) else -math.inf
        # Reduce in degrees first, where it is exact.
        value = math.radians(math.fmod(value, 360.0))
    if kind == "sin":
        return math.sin(value)
    return math.cos(value) if kind == "cos" else math.tan(value)


def _apply(kind, args, angle_argument=False):
    """Evaluate one math function over evaluated arguments. Never raises."""
    if kind == "min":
        return _css_min(args)
    if kind == "max":
        return _css_max(args)
    if kind == "clamp":
        return _css_max([args[0], _css_min([args[1], args[2]])])
    if any(math.isnan(arg) for arg in args):
        return math.nan
    first = args[0]
    if kind.startswith("round-"):
        return _round(kind[6:], first, args[1] if len(args) > 1 else 1.0)
    if kind in ("mod", "rem"):
        return _modulus(kind, first, args[1])
    if kind == "abs":
        return abs(first)
    if kind == "sign":
        return float(first) if first == 0 else math.copysign(1.0, first)
    if kind in _TRIG:
        return _trig(kind, first, angle_argument)
    if kind in ("asin", "acos"):
        if not -1.0 <= first <= 1.0:
            return math.nan
        return math.degrees(math.asin(first) if kind == "asin" else math.acos(first))
    if kind == "atan":
        return math.degrees(math.atan(first))
    if kind == "atan2":
        return math.degrees(math.atan2(first, args[1]))
    if kind == "pow":
        return _power(float(first), float(args[1]))
    if kind == "sqrt":
        return math.nan if first < 0 else math.sqrt(first)
    if kind == "exp":
        try:
            return math.exp(first)
        except OverflowError:
            return math.inf
    if kind == "log":
        result = _natural_log(first)
        if len(args) > 1:
            result = _divide(result, _natural_log(args[1]))
        return result
    if kind == "hypot":
        return math.hypot(*args)
    raise TypeError(f"cannot resolve {kind!r}; compute the Calc first")


def _evaluate(node, basis):
    """Evaluate a tree against a percentage basis, keeping IEEE semantics."""
    if isinstance(node, float):
        return node
    if isinstance(node, values.Percentage):
        return node.value * basis / 100.0
    if isinstance(node, values.Angle):
        return values.angle_to_degrees(node)
    if isinstance(node, values.Time):
        return values.time_to_seconds(node)
    if isinstance(node, values.Flex):
        return node.value
    try:
        kind, payload = node
    except (TypeError, ValueError):
        raise TypeError(f"cannot resolve {node!r}; compute the Calc first") from None
    if kind == "sum":
        total = 0.0
        for child in payload:
            total = total + _evaluate(child, basis)
        return total
    if kind == "negate":
        return -_evaluate(payload, basis)
    if kind == "invert":
        return _reciprocal(_evaluate(payload, basis))
    if kind == "product":
        total = None
        for child in payload:
            value = _evaluate(child, basis)
            total = value if total is None else total * value
        return 0.0 if total is None else total
    angle = kind in _TRIG and _is_angle(payload[0])
    return _apply(kind, [_evaluate(child, basis) for child in payload], angle)


def _is_angle(node):
    """Whether a trigonometric argument is an angle; it is a number or an
    angle, so any dimension (a percentage of an angle included) is one."""
    node_type = _type_of(node)
    return node_type is not None and node_type[0] != ()


def _finalize(value, minimum, maximum):
    """The top-level rules: NaN to zero, then the property's range, then
    the finite clamp.

    A top-level ``-0.0`` becomes ``0.0``: the sign of a zero only matters
    inside a calculation, and the cascade's style sharing treats equal
    values of one type as one value, so a kept ``-0.0`` would make
    ``padding-left: 0`` compute to ``-0.0`` or ``0.0`` depending on which
    element was computed first. Adding ``0.0`` turns only ``-0.0`` into
    ``0.0``.
    """
    if math.isnan(value):
        value = 0.0
    if minimum is not None and value < minimum:
        value = minimum
    if maximum is not None and value > maximum:
        value = maximum
    return _clamp_finite(value) + 0.0


def resolve_calc(calc, basis):
    """Resolve a computed ``Calc`` against a percentage basis.

    This is the renderer's API (exposed as ``Calc.resolve``): ``basis`` is
    the percentage basis only layout knows, typically the containing block
    size. The result is a pixel value with the property's range applied.
    """
    value = _evaluate(calc.expression, float(basis))
    return _finalize(value, calc.minimum, calc.maximum)


def _resolve_tree(node, resolve_length, percent_basis, channels=None):
    """Replace length leaves with pixels (through ``resolve_length``) and
    percentages with their computed value when ``percent_basis`` is given."""
    if isinstance(node, float):
        return node
    if isinstance(node, values.Percentage):
        if percent_basis is None:
            return node
        resolved = _clamp_finite(node.value * percent_basis / 100.0)
        # The one angle basis is a full turn (gradient stops).
        return Deg(resolved) if percent_basis == 360.0 else resolved
    if isinstance(node, values.Length):
        if resolve_length is None:
            # Evaluation without an element, such as ``calc(1in / 1px)`` in a
            # color channel: parsing with ``constant=True`` leaves only
            # absolute units.
            return Px(_clamp_finite(node.value * ABSOLUTE_LENGTH_FACTORS[node.unit]))
        return Px(resolve_length(node))
    if isinstance(node, values.Angle):
        return Deg(values.angle_to_degrees(node))
    if isinstance(node, values.Time):
        return values.time_to_seconds(node)
    if isinstance(node, values.Flex):
        return node.value
    kind, payload = node
    if kind == "channel":
        return float(channels[payload])
    if kind in _UNARY_OPERATORS:
        return (
            kind,
            _resolve_tree(payload, resolve_length, percent_basis, channels),
        )
    return (
        kind,
        tuple(
            _resolve_tree(child, resolve_length, percent_basis, channels)
            for child in payload
        ),
    )


def _wrap(kind, value):
    """A simplified child in its node form (percent results carry no node)."""
    return value if kind != "percent" else values.Percentage(value)


def _simplify(node):
    """:func:`_simplify_node`, marking a folded length or angle."""
    kind, value = _simplify_node(node)
    if kind == "number" and isinstance(node, tuple):
        value = _tag(value, _type_of(node))
    return kind, value


def _simplify_node(node):
    """Simplify a resolved tree as far as computed-value time allows.

    Returns ``("number", float)`` (fully resolved; the float may be ``inf``
    or ``nan`` for the top-level rules to censor), ``("percent", float)``
    (only a percentage remains) or ``("tree", node)`` (a value that still
    needs its percentage basis). Deterministic, so equal specified values
    compute to equal results and style sharing keeps working.
    """
    if isinstance(node, float):
        return "number", node
    if isinstance(node, values.Percentage):
        return "percent", node.value
    kind = node[0]
    if kind == "sum":
        number_total = None
        percent_total = None
        trees = []
        for child in node[1]:
            child_kind, value = _simplify(child)
            if child_kind == "number":
                number_total = value if number_total is None else number_total + value
            elif child_kind == "percent":
                percent_total = (
                    value if percent_total is None else percent_total + value
                )
            else:
                trees.append(value)
        parts = []
        if percent_total is not None:
            parts.append(values.Percentage(percent_total))
        if number_total is not None:
            parts.append(number_total)
        parts.extend(trees)
        if len(parts) == 1:
            if isinstance(parts[0], values.Percentage):
                return "percent", parts[0].value
            if isinstance(parts[0], float):
                return "number", parts[0]
            return "tree", parts[0]
        return "tree", ("sum", tuple(parts))
    if kind == "negate":
        child_kind, value = _simplify(node[1])
        if child_kind == "number":
            return "number", -value
        if child_kind == "percent":
            return "percent", -value
        if isinstance(value, tuple) and value[0] == "negate":
            return "tree", value[1]
        return "tree", ("negate", value)
    if kind == "invert":
        child_kind, value = _simplify(node[1])
        if child_kind == "number":
            return "number", _reciprocal(value)
        if child_kind == "percent":
            # An inverted percentage needs its basis; keep the node.
            return "tree", ("invert", values.Percentage(value))
        return "tree", ("invert", value)
    if kind == "product":
        number_total = None
        percents = []
        has_tree = False
        simplified = []
        for child in node[1]:
            child_kind, value = _simplify(child)
            simplified.append(_wrap(child_kind, value))
            if child_kind == "number":
                number_total = value if number_total is None else number_total * value
            elif child_kind == "percent":
                percents.append(value)
            else:
                has_tree = True
        if not percents and not has_tree:
            # Every factor is a (possibly inverted) number: fold them all.
            return "number", 1.0 if number_total is None else number_total
        if len(percents) == 1 and not has_tree:
            # One percentage times numbers folds: it stays basis-linear.
            factor = 1.0 if number_total is None else number_total
            return "percent", percents[0] * factor
        # Two or more percentages, or a sub-tree factor: the product needs
        # its basis; keep it with simplified children.
        return "tree", ("product", tuple(simplified))
    # A math function folds when every argument did. Percentages block it,
    # min() and max() included: a negative basis can flip a comparison (the
    # draft's simplification note).
    numbers = []
    simplified = []
    for child in node[1]:
        child_kind, value = _simplify(child)
        simplified.append(_wrap(child_kind, value))
        if child_kind == "number":
            numbers.append(value)
    if len(numbers) == len(simplified):
        angle = kind in _TRIG and _is_angle(node[1][0])
        return "number", _apply(kind, numbers, angle)
    return "tree", (kind, tuple(simplified))


def _sanitize(node):
    """Clamp every scalar in a tree that will be stored in a computed
    ``Calc``: NaN to zero, infinities to the finite range."""
    if isinstance(node, float):
        return type(node)(_finite(node))
    if isinstance(node, values.Percentage):
        return values.Percentage(_finite(node.value))
    kind, payload = node
    if kind in _UNARY_OPERATORS:
        return (kind, _sanitize(payload))
    return (kind, tuple(_sanitize(child) for child in payload))


def compute(calc, resolve_length, percent_basis):
    """Compute one specified ``Calc`` to its computed value.

    ``resolve_length`` turns a ``values.Length`` into pixels (the caller
    picks the font-size rules), and ``percent_basis`` resolves percentages
    at computed-value time, or is ``None`` to keep them. Returns a ``float``
    when the value resolves fully, a ``values.Percentage`` when only a
    percentage remains, and a ``values.Calc`` (carrying the property's
    range) when percentages are still mixed with lengths.
    """
    tree = _resolve_tree(calc.expression, resolve_length, percent_basis)
    kind, value = _simplify(tree)
    if kind == "number":
        return _finalize(value, calc.minimum, calc.maximum)
    if kind == "percent":
        # A top-level percentage drops the sign of a zero, as _finalize does.
        value = _finite(value) + 0.0
        if (calc.minimum is not None and value < calc.minimum) or (
            calc.maximum is not None and value > calc.maximum
        ):
            # Out of the property's range: only the basis can tell the
            # clamped result, so keep a Calc and let resolve() clamp it
            # (width: calc(-3%) must not compute to a bare -3%).
            return values.Calc(
                values.Percentage(value), minimum=calc.minimum, maximum=calc.maximum
            )
        return values.Percentage(value)
    return values.Calc(_sanitize(value), minimum=calc.minimum, maximum=calc.maximum)


# -- Specified-value simplification ---------------------------------------------


def _specified_leaf(node):
    """Convert an absolute length to the canonical ``px``; other leaves stay.

    Font-relative and viewport units have no conversion information at
    specified-value time, and neither do percentages.
    """
    if isinstance(node, values.Length):
        factor = ABSOLUTE_LENGTH_FACTORS.get(node.unit)
        if factor is not None and node.unit != "px":
            return values.Length(node.value * factor, "px")
    if isinstance(node, values.Angle):
        factor = ANGLE_FACTORS.get(node.unit)
        if factor is not None and node.unit != "deg":
            return values.Angle(node.value * factor, "deg")
    if isinstance(node, values.Time):
        factor = TIME_FACTORS.get(node.unit)
        if factor is not None and node.unit != "s":
            return values.Time(node.value * factor, "s")
    return node


def _leaf_parts(node):
    """``(key, value)`` of a numeric leaf; the key identifies its unit."""
    if isinstance(node, float):
        return ("number",), node
    if isinstance(node, values.Percentage):
        return ("percent",), node.value
    if isinstance(node, values.Angle):
        return ("angle", node.unit), node.value
    if isinstance(node, values.Time):
        return ("time", node.unit), node.value
    if isinstance(node, values.Flex):
        return ("flex", "fr"), node.value
    return ("dim", node.unit), node.value


def _leaf_from(key, value):
    if key == ("number",):
        return value
    if key == ("percent",):
        return values.Percentage(value)
    if key[0] == "angle":
        return values.Angle(value, key[1])
    if key[0] == "time":
        return values.Time(value, key[1])
    if key[0] == "flex":
        return values.Flex(value)
    return values.Length(value, key[1])


def _canonical_key(node):
    """The sort key of a simplified child: numbers, then percentages, then
    dimensions by unit (ASCII case-insensitively, as the draft's "sort a
    calculation's children" requires), then the remaining nodes as written."""
    if isinstance(node, float):
        return (0, "")
    if isinstance(node, values.Percentage):
        return (1, "")
    if isinstance(node, values.Length):
        return (2, node.unit)
    if isinstance(node, values.Angle):
        return (2, node.unit)
    if isinstance(node, values.Time):
        return (2, node.unit)
    if isinstance(node, values.Flex):
        return (2, "fr")
    return (3, "")


def _sort_leaves(children):
    """Sort numeric leaves canonically, keeping the other nodes in order.

    Applying the sort here (the draft sorts when serializing) makes
    simplification a fixed point: serializing a simplified tree and
    simplifying the result gives the same tree again, so round trips
    compare equal.
    """
    return sorted(children, key=_canonical_key)


def _sum(children):
    """Combine same-unit terms of a sum, keeping zero terms (their unit is
    observable) and leaving one child unwrapped."""
    totals = {}
    order = []
    trees = []
    for child in children:
        if isinstance(child, tuple):
            trees.append(child)
            continue
        key, value = _leaf_parts(child)
        if key in totals:
            totals[key] = totals[key] + value
        else:
            totals[key] = value
            order.append(key)
    parts = [_leaf_from(key, totals[key]) for key in order]
    parts.extend(trees)
    if len(parts) == 1:
        return parts[0]
    return ("sum", tuple(_sort_leaves(parts)))


def _negate(node):
    if isinstance(node, float):
        return -node
    if isinstance(node, values.Percentage):
        return values.Percentage(-node.value)
    if isinstance(node, values.Length):
        return values.Length(-node.value, node.unit)
    if isinstance(node, values.Angle):
        return values.Angle(-node.value, node.unit)
    if isinstance(node, values.Time):
        return values.Time(-node.value, node.unit)
    if isinstance(node, values.Flex):
        return values.Flex(-node.value)
    kind = node[0]
    if kind == "negate":
        return node[1]
    if kind == "sum":
        # The draft's Negate rule: negate each grandchild and re-sum.
        return _sum([_negate(child) for child in node[1]])
    return ("negate", node)


def _invert(node):
    if isinstance(node, float):
        return _reciprocal(node)
    if isinstance(node, tuple) and node[0] == "invert":
        return node[1]
    return ("invert", node)


def _scale(node, factor):
    """Multiply one numeric leaf by a number (the distribute rule)."""
    if isinstance(node, float):
        return node * factor
    if isinstance(node, values.Percentage):
        return values.Percentage(node.value * factor)
    if isinstance(node, values.Angle):
        return values.Angle(node.value * factor, node.unit)
    if isinstance(node, values.Time):
        return values.Time(node.value * factor, node.unit)
    if isinstance(node, values.Flex):
        return values.Flex(node.value * factor)
    return values.Length(node.value * factor, node.unit)


def _numeric_product(children):
    """The folded value of a product of numeric leaves and inverted leaves,
    or ``None`` when the unit algebra leaves no resolvable type (``px * px``,
    an inverted percentage alone) or a percentage meets another percentage."""
    total = 1.0
    powers = {}
    for child in children:
        sign = 1
        if isinstance(child, tuple):
            if child[0] != "invert":
                return None
            inner = child[1]
            if isinstance(inner, tuple):
                return None
            key, value = _leaf_parts(inner)
            total = total * _reciprocal(value)
            sign = -1
        else:
            key, value = _leaf_parts(child)
            total = total * value
        if key[0] == "dim":
            name = key[1]
        elif key[0] == "angle":
            name = "angle:" + key[1]
        elif key[0] == "time":
            name = "time:" + key[1]
        elif key[0] == "flex":
            name = "flex:fr"
        elif key[0] == "percent":
            name = "%"
        else:
            continue
        power = powers.get(name, 0) + sign
        if power == 0:
            powers.pop(name, None)
        else:
            powers[name] = power
    if not powers:
        return total
    if len(powers) == 1:
        ((name, power),) = powers.items()
        if power == 1:
            if name == "%":
                return values.Percentage(total)
            if name.startswith("angle:"):
                return values.Angle(total, name[len("angle:") :])
            if name.startswith("time:"):
                return values.Time(total, name[len("time:") :])
            if name == "flex:fr":
                return values.Flex(total)
            return values.Length(total, name)
    return None


def _product(children):
    # Fold the numbers into one, as the draft's Product rule says first.
    numbers = [child for child in children if isinstance(child, float)]
    if len(numbers) > 1:
        total = numbers[0]
        for number in numbers[1:]:
            total = total * number
        children = [total] + [
            child for child in children if not isinstance(child, float)
        ]
        if len(children) == 1:
            return total
    # A lone number times an all-numeric sum distributes over it.
    if len(children) == 2:
        for number, other in (
            (children[0], children[1]),
            (children[1], children[0]),
        ):
            if (
                isinstance(number, float)
                and isinstance(other, tuple)
                and other[0] == "sum"
                and all(not isinstance(grandchild, tuple) for grandchild in other[1])
            ):
                return _sum([_scale(grandchild, number) for grandchild in other[1]])
    folded = _numeric_product(children)
    if folded is not None:
        return folded
    if len(children) == 1:
        return children[0]
    return ("product", tuple(_sort_leaves(children)))


def _min_max(kind, children):
    """Partially fold a ``min()``/``max()``: same-unit numeric children
    combine in place, percentages never (a negative basis flips the order)."""
    groups = {}
    for child in children:
        if isinstance(child, (tuple, values.Percentage)):
            continue
        key, _ = _leaf_parts(child)
        groups.setdefault(key, []).append(child)
    combine = _css_min if kind == "min" else _css_max
    out = []
    for child in children:
        if isinstance(child, (tuple, values.Percentage)):
            out.append(child)
            continue
        members = groups[_leaf_parts(child)[0]]
        if len(members) == 1:
            out.append(child)
            continue
        if child is not members[0]:
            # Folded into the first member of its group.
            continue
        out.append(
            _leaf_from(
                _leaf_parts(child)[0], combine([_leaf_parts(m)[1] for m in members])
            )
        )
    if len(out) == 1:
        return out[0]
    return (kind, tuple(out))


def _clamp_node(children):
    """Fold a ``clamp()`` only when all three bounds are numeric leaves of
    one unit; percentages stay (no basis to order against)."""
    key = None
    bounds = []
    for child in children:
        if isinstance(child, (tuple, values.Percentage)):
            return ("clamp", tuple(children))
        child_key, value = _leaf_parts(child)
        if key is None:
            key = child_key
        elif child_key != key:
            return ("clamp", tuple(children))
        bounds.append(value)
    low, value, high = bounds
    return _leaf_from(key, _css_max([low, _css_min([value, high])]))


def simplify_specified(node):
    """Simplify a calculation tree as far as specified-value time allows.

    Follows the draft's "simplify a calculation tree" with only the
    information a specified value has: absolute lengths convert to the
    canonical ``px``, numbers fold, a lone number distributes over an
    all-numeric sum, same-unit terms combine (a zero term keeps its unit),
    and same-unit ``min()``/``max()`` children fold. Percentages never
    resolve, font-relative and viewport units never convert, and percentages
    block ``min()``/``max()``/``clamp()``. Infinities and NaN follow IEEE,
    as at computed-value time; only a top-level result is censored, and that
    happens when the value resolves, not here.

    Sum and product children are left in the canonical order the draft's
    "sort a calculation's children" defines, so equal specified values
    simplify to equal trees and a serialized tree simplifies to itself.
    """
    if not isinstance(node, tuple):
        return _specified_leaf(node)
    kind, payload = node
    if kind == "channel":
        return node
    if kind == "sum":
        children = []
        for child in payload:
            simplified = simplify_specified(child)
            if isinstance(simplified, tuple) and simplified[0] == "sum":
                children.extend(simplified[1])
            else:
                children.append(simplified)
        return _sum(children)
    if kind == "negate":
        return _negate(simplify_specified(payload))
    if kind == "invert":
        return _invert(simplify_specified(payload))
    if kind == "product":
        children = []
        for child in payload:
            simplified = simplify_specified(child)
            if isinstance(simplified, tuple) and simplified[0] == "product":
                children.extend(simplified[1])
            else:
                children.append(simplified)
        return _product(children)
    children = [simplify_specified(child) for child in payload]
    if kind in ("min", "max"):
        return _min_max(kind, children)
    if kind == "clamp":
        return _clamp_node(children)
    return _fold_function(kind, children)


def _fold_function(kind, children):
    """Evaluate a function whose arguments are all canonical numeric leaves;
    font-relative and viewport units and percentages keep the function."""
    args = []
    units = set()
    for child in children:
        if isinstance(child, tuple):
            break
        if isinstance(child, float):
            args.append(child)
            units.add("")
        elif isinstance(child, values.Length) and child.unit == "px":
            args.append(child.value)
            units.add("px")
        elif isinstance(child, values.Angle) and child.unit == "deg":
            args.append(child.value)
            units.add("deg")
        elif isinstance(child, values.Time) and child.unit == "s":
            args.append(child.value)
            units.add("s")
        else:
            break
    if len(args) != len(children) or len(units) != 1:
        return (kind, tuple(children))
    unit = units.pop()
    value = _apply(kind, args, unit == "deg")
    if kind in _ARC or kind == "atan2":
        return values.Angle(value, "deg")
    if kind == "sign" or kind in _TRIG or not unit:
        return value
    return _leaf_from(_leaf_parts(children[0])[0], value)


def is_flex(calc):
    """Whether a parsed ``Calc`` resolves to ``<flex>``."""
    return _type_of(calc.expression)[0] == (("flex", 1),)
