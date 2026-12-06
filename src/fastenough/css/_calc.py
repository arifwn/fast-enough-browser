"""Math functions: ``calc()``, ``min()``, ``max()`` and ``clamp()``.

Private helpers behind ``css.values`` and ``css.properties``: the parser, the
type checker, the compute-time simplifier and the evaluator for the four math
functions of CSS Values 4 (roadmap step 6a). This module may import the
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
``{length: 1}`` is ``<length>``. Only length units are accepted leaves, so
angle/time expressions such as ``calc(10deg / 10deg)`` are invalid here while
the draft (and browsers) accept them; no property in the table could use their
results anyway.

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

MATH_FUNCTIONS = frozenset({"calc", "min", "max", "clamp"})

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

# A type is (exponents, hint): exponents is a sorted tuple of (dimension,
# power) pairs with power != 0, and hint is the percent hint or None. Only
# "length" exists as a dimension today (see the module docstring).
_NUMBER_TYPE = ((), None)
_LENGTH_TYPE = ((("length", 1),), None)
_PERCENTAGE_LEAF_TYPE = ((("length", 1),), "length")

# Percentage leaf type per context: None means a percentage is a type
# failure there (a <length> or <number> context).
_PERCENTAGE_LEAF = {
    NUMBER: None,
    LENGTH: None,
    LENGTH_PERCENTAGE: _PERCENTAGE_LEAF_TYPE,
    NUMBER_OR_LENGTH_PERCENTAGE: _PERCENTAGE_LEAF_TYPE,
}


def _accepts(context, node_type):
    exponents = node_type[0]
    if context == NUMBER:
        return exponents == ()
    if context == NUMBER_OR_LENGTH_PERCENTAGE:
        return exponents in ((), (("length", 1),))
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


def parse(item, context, *, minimum=None, maximum=None):
    """Parse one math function component value in a property's context.

    ``item`` is a single component value (typically the one item of a
    declaration value). Returns a specified
    :class:`~fastenough.css.values.Calc` carrying the property's
    ``minimum``/``maximum`` range, or ``None`` when the input is not a closed
    math function of the four, has invalid syntax, nests past
    ``MAX_CALC_DEPTH``, or its type does not match ``context``.
    """
    if not isinstance(item, _parser.Function) or not item.closed:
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
    return values.Calc(node, minimum=minimum, maximum=maximum)


def _parse_math_function(item, name, context, depth):
    """Parse one math function; returns ``(node, type)`` or ``None``."""
    arguments = item.arguments
    if name == "calc":
        if any(isinstance(entry, _tokens.CommaToken) for entry in arguments):
            return None
        return _parse_sum(arguments, context, depth)
    segments = _split_arguments(arguments)
    if name == "clamp" and len(segments) != 3:
        # The draft's post-2023 `none` bounds are not implemented; browsers
        # were not confirmed to ship them. Documented in css.md's open
        # questions.
        return None
    children = []
    result_type = None
    for segment in segments:
        parsed = _parse_sum(segment, context, depth)
        if parsed is None:
            return None
        node, node_type = parsed
        children.append(node)
        result_type = (
            node_type if result_type is None else _add_types(result_type, node_type)
        )
        if result_type is None:
            return None
    return (name, tuple(children)), result_type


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
        # Other dimensions (angle, time, ...) are not supported leaves.
        return None
    if isinstance(item, _tokens.IdentToken):
        constant = _CONSTANTS.get(_ascii_lower(item.value))
        if constant is not None:
            return float(constant), _NUMBER_TYPE
        return None
    if isinstance(item, _parser.SimpleBlock):
        if item.type != "()" or not item.closed:
            return None
        if depth + 1 > MAX_CALC_DEPTH:
            return None
        return _parse_sum(item.content, context, depth + 1)
    if isinstance(item, _parser.Function):
        if not item.closed:
            return None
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


def _evaluate(node, basis):
    """Evaluate a tree against a percentage basis, keeping IEEE semantics."""
    if isinstance(node, float):
        return node
    if isinstance(node, values.Percentage):
        return node.value * basis / 100.0
    try:
        kind, payload = node
    except TypeError, ValueError:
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
    if kind == "min":
        return _css_min([_evaluate(child, basis) for child in payload])
    if kind == "max":
        return _css_max([_evaluate(child, basis) for child in payload])
    if kind == "clamp":
        low, value, high = (_evaluate(child, basis) for child in payload)
        return _css_max([low, _css_min([value, high])])
    raise TypeError(f"cannot resolve {node!r}; compute the Calc first")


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


def _resolve_tree(node, resolve_length, percent_basis):
    """Replace length leaves with pixels (through ``resolve_length``) and
    percentages with their computed value when ``percent_basis`` is given."""
    if isinstance(node, float):
        return node
    if isinstance(node, values.Percentage):
        if percent_basis is None:
            return node
        return _clamp_finite(node.value * percent_basis / 100.0)
    if isinstance(node, values.Length):
        if resolve_length is None:
            # A number-only context: type checking kept length leaves out.
            raise AssertionError("length leaf in a number-only calculation")
        return resolve_length(node)
    kind, payload = node
    if kind in ("sum", "product", "min", "max", "clamp"):
        return (
            kind,
            tuple(
                _resolve_tree(child, resolve_length, percent_basis) for child in payload
            ),
        )
    return (kind, _resolve_tree(payload, resolve_length, percent_basis))


def _wrap(kind, value):
    """A simplified child in its node form (percent results carry no node)."""
    return value if kind != "percent" else values.Percentage(value)


def _simplify(node):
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
    if kind in ("min", "max"):
        combine = _css_min if kind == "min" else _css_max
        numbers = []
        simplified = []
        for child in node[1]:
            child_kind, value = _simplify(child)
            simplified.append(_wrap(child_kind, value))
            if child_kind != "number":
                numbers = None
                continue
            if numbers is not None:
                numbers.append(value)
        if numbers is not None and numbers:
            return "number", combine(numbers)
        # Percentages block min/max simplification: a negative basis can
        # flip the comparison (the draft's simplification note).
        return "tree", (kind, tuple(simplified))
    # clamp
    numbers = []
    simplified = []
    for child in node[1]:
        child_kind, value = _simplify(child)
        simplified.append(_wrap(child_kind, value))
        if child_kind != "number":
            numbers = None
            continue
        if numbers is not None:
            numbers.append(value)
    if numbers is not None and len(numbers) == 3:
        return "number", _css_max([numbers[0], _css_min([numbers[1], numbers[2]])])
    return "tree", ("clamp", tuple(simplified))


def _sanitize(node):
    """Clamp every scalar in a tree that will be stored in a computed
    ``Calc``: NaN to zero, infinities to the finite range."""
    if isinstance(node, float):
        return _finite(node)
    if isinstance(node, values.Percentage):
        return values.Percentage(_finite(node.value))
    kind, payload = node
    if kind in ("sum", "product", "min", "max", "clamp"):
        return (kind, tuple(_sanitize(child) for child in payload))
    return (kind, _sanitize(payload))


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
        return values.Percentage(_finite(value) + 0.0)
    return values.Calc(_sanitize(value), minimum=calc.minimum, maximum=calc.maximum)
