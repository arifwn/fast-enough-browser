"""Registered custom properties (CSS Properties and Values API 1).

The syntax strings and descriptors of ``@property``, matching a value against a
syntax, and the computed value of a match. ``stylesheet`` uses it to validate
the rule and ``cascade`` to compute the values. Where Chrome 158 differs from
the draft, Chrome wins and a comment says so.

A computed value is a tuple of component values, like any custom property
value, so ``var()`` substitutes it as it is. Values that are computed are
written as CSS text and parsed again.
"""

from __future__ import annotations

import math
from typing import Any

from . import _calc, parser, properties, tokenizer, values

# What a computed value depends on, besides the value itself and resolver
# constants such as the viewport.
FONT = 1  # the element's font-size
LINE = 2  # the element's line-height
ROOT = 4  # the root's font-size
ROOT_LINE = 8  # the root's line-height
WRITING = 16  # the element's writing mode
SCHEME = 32  # the element's used color scheme
CQ_W = 64  # cqw container width
CQ_H = 128  # cqh container height
CQ_IB = 256  # cqi/cqb/cqmin/cqmax container inline/block sizes

_UNIT_FLAGS = {
    **dict.fromkeys(("em", "ex", "cap", "ch", "ic"), FONT),
    **dict.fromkeys(("rem", "rex", "rcap", "rch", "ric"), ROOT),
    "lh": FONT | LINE,
    "rlh": ROOT_LINE,
    **dict.fromkeys(
        (prefix + unit for prefix in ("", "s", "l", "d") for unit in ("vi", "vb")),
        WRITING,
    ),
    "cqw": CQ_W,
    "cqh": CQ_H,
    **dict.fromkeys(("cqi", "cqb", "cqmin", "cqmax"), CQ_IB | WRITING),
}

# The data type names of the syntax strings (§5.1).
_TYPE_NAMES = frozenset(
    (
        "angle",
        "color",
        "custom-ident",
        "image",
        "integer",
        "length",
        "length-percentage",
        "number",
        "percentage",
        "resolution",
        "string",
        "time",
        "transform-function",
        "transform-list",
        "url",
    )
)
_NOT_CUSTOM_IDENTS = frozenset((*properties.CSS_WIDE_KEYWORDS, "default"))

# The parsed form of the universal syntax definition, ``*``.
UNIVERSAL: tuple = ()


class SyntaxComponent:
    """One ``|`` alternative of a syntax definition.

    ``name`` is a data type name when ``is_type``, and otherwise the literal
    identifier it accepts; ``multiplier`` is ``""``, ``"+"`` or ``"#"``.
    """

    __slots__ = ("is_type", "multiplier", "name")

    def __init__(self, name: str, is_type: bool, multiplier: str) -> None:
        self.name = name
        self.is_type = is_type
        self.multiplier = multiplier


def parse_syntax(text: str) -> tuple | None:
    """The syntax definition of a syntax string, or ``None`` when invalid.

    :data:`UNIVERSAL` for ``*``, otherwise a tuple of
    :class:`SyntaxComponent`.
    """
    text = text.strip(" \t\n\f\r")
    if text == "*":
        return UNIVERSAL
    # The tokenizer would drop a comment, which the syntax has none of.
    if not text or "/" in text:
        return None
    tokens = tokenizer.tokenize(text)
    components = []
    position = 0
    end = len(tokens)

    def delim(index: int, value: str) -> bool:
        if index >= end:
            return False
        token = tokens[index]
        return isinstance(token, tokenizer.DelimToken) and token.value == value

    while True:
        if position < end and isinstance(tokens[position], tokenizer.WhitespaceToken):
            position += 1
        if position >= end:
            return None
        token = tokens[position]
        multiplier = ""
        if delim(position, "<"):
            if not (
                position + 2 < end
                and isinstance(tokens[position + 1], tokenizer.IdentToken)
                and tokens[position + 1].value in _TYPE_NAMES
                and delim(position + 2, ">")
            ):
                return None
            name = tokens[position + 1].value
            is_type = True
            position += 3
        elif isinstance(token, tokenizer.IdentToken):
            name = token.value
            if name.lower() in _NOT_CUSTOM_IDENTS:
                return None
            is_type = False
            position += 1
        else:
            return None
        # "<transform-list>" is already a list and takes no multiplier.
        if not (is_type and name == "transform-list"):
            if delim(position, "+") or delim(position, "#"):
                multiplier = tokens[position].value
                position += 1
        elif delim(position, "+") or delim(position, "#"):
            return None
        if name == "transform-list" and is_type:
            name, multiplier = "transform-function", "+"
        components.append(SyntaxComponent(name, is_type, multiplier))
        if position < end and isinstance(tokens[position], tokenizer.WhitespaceToken):
            position += 1
        if position >= end:
            return tuple(components)
        if not delim(position, "|"):
            return None
        position += 1


def _is_function(item: Any) -> bool:
    return isinstance(item, parser.Function)


def _match_percentage(item):
    if isinstance(item, tokenizer.PercentageToken):
        return values.Percentage(float(item.value))
    if _is_function(item):
        return _calc.parse(item, _calc.PERCENTAGE)
    return None


def _match_integer(item):
    if isinstance(item, tokenizer.NumberToken):
        return int(item.value) if item.is_integer else None
    if _is_function(item):
        return _calc.parse(item, _calc.NUMBER)
    return None


def _match_angle(item):
    # Chrome takes no unitless zero here.
    if isinstance(item, tokenizer.NumberToken):
        return None
    return values.parse_angle([item])


def _match_custom_ident(item):
    if isinstance(item, tokenizer.IdentToken) and (
        item.value.lower() not in _NOT_CUSTOM_IDENTS
    ):
        return item
    return None


def _match_image(item):
    image = values.parse_image([item])
    # ``none`` is a keyword of some properties, not an ``<image>``.
    return None if isinstance(image, str) else image


def _match_string(item):
    return item if isinstance(item, tokenizer.StringToken) else None


_MATCHERS = {
    "angle": _match_angle,
    "color": lambda item: values.parse_color([item]),
    "custom-ident": _match_custom_ident,
    "image": _match_image,
    "integer": _match_integer,
    "length": lambda item: values.parse_length([item]),
    "length-percentage": lambda item: values.parse_length_percentage([item]),
    "number": lambda item: values.parse_number([item]),
    "percentage": _match_percentage,
    "resolution": values._parse_resolution,
    "string": _match_string,
    "time": lambda item: values.parse_time([item]),
    "transform-function": values.parse_transform_function,
    "url": lambda item: values.parse_url([item]),
}


def _items(tokens, multiplier: str) -> list | None:
    """The component values that each have to match, or ``None``."""
    whitespace = tokenizer.WhitespaceToken
    if multiplier != "#":
        items = [item for item in tokens if not isinstance(item, whitespace)]
        if not items or (not multiplier and len(items) != 1):
            return None
        return items
    items = []
    current = None
    for item in tokens:
        if isinstance(item, whitespace):
            continue
        if isinstance(item, tokenizer.CommaToken):
            if current is None:
                return None
            items.append(current)
            current = None
        elif current is None:
            current = item
        else:
            return None
    if current is None:
        return None
    items.append(current)
    return items


def match(definition: tuple, tokens) -> tuple | None:
    """Match a value against a syntax definition other than ``*``.

    Returns ``(component, items, specified)`` for the first component that
    accepts the value: its component values and their parsed forms.
    """
    for component in definition:
        items = _items(tokens, component.multiplier)
        if items is None:
            continue
        if component.is_type:
            matcher = _MATCHERS[component.name]
            specified = []
            for item in items:
                value = matcher(item)
                if value is None:
                    break
                specified.append(value)
            else:
                return component, items, specified
        else:
            name = component.name
            if all(
                isinstance(item, tokenizer.IdentToken) and item.value == name
                for item in items
            ):
                return component, items, items
    return None


def dependencies(tokens, *, system_colors: bool = False) -> int:
    """The flags of what computing ``tokens`` needs to know.

    With ``system_colors`` a system color keyword counts as depending on the
    color scheme; an ``initial-value`` may still be one.
    """
    flags = 0
    stack = [tokens]
    while stack:
        for item in stack.pop():
            if isinstance(item, tokenizer.DimensionToken):
                flags |= _UNIT_FLAGS.get(item.unit.lower(), 0)
            elif system_colors and isinstance(item, tokenizer.IdentToken):
                if item.value.lower() in values.SYSTEM_COLORS:
                    flags |= SCHEME
            elif _is_function(item):
                if item.name.lower() == "light-dark":
                    flags |= SCHEME
                stack.append(item.arguments)
            elif isinstance(item, parser.SimpleBlock):
                stack.append(item.content)
    return flags


def _mentions_currentcolor(item) -> bool:
    stack = [[item]]
    while stack:
        for current in stack.pop():
            if isinstance(current, tokenizer.IdentToken):
                if current.value.lower() == "currentcolor":
                    return True
            elif _is_function(current):
                stack.append(current.arguments)
    return False


def _computed_text(name: str, item, value, context) -> str | None:
    """The computed text of one matched item, or ``None`` to keep the item."""
    # Imported late: ``serialize`` imports ``stylesheet``, which imports us.
    from . import serialize

    number = serialize.serialize_number
    if name in ("length", "length-percentage"):
        computed = properties._compute_length_percentage(value, context)
        if isinstance(computed, float | int):
            return number(computed) + "px"
        return serialize.serialize_computed("width", computed)
    if name in ("number", "integer", "percentage", "angle", "time"):
        if isinstance(value, values.Calc):
            computed = _calc.compute(value, properties._length_resolver(context), None)
        elif isinstance(value, values.Angle):
            computed = values.angle_to_degrees(value)
        elif isinstance(value, values.Time):
            computed = values.time_to_seconds(value)
        elif isinstance(value, values.Percentage):
            computed = value.value
        else:
            computed = value
        if isinstance(computed, values.Percentage):
            computed = computed.value
        if name == "integer":
            return str(math.floor(computed + 0.5))
        return number(computed) + _SUFFIXES[name]
    if name == "resolution":
        dots, unit, _ = value
        return number(dots * values._RESOLUTION_UNITS[unit]) + "dppx"
    if name == "color":
        # currentcolor stays for where the value is used, as in Chrome.
        if value == "currentcolor":
            return None
        if isinstance(value, values.DEFERRED_COLOR_TYPES) and _mentions_currentcolor(
            item
        ):
            return serialize.serialize_computed("color", value)
        return serialize.serialize_computed(
            "color", properties._compute_color(value, context)
        )
    if name == "transform-function":
        function = properties._compute_transform_function(value, context)
        return serialize.serialize_computed("transform", (function,))
    # Strings, identifiers, URLs and images compute as specified, as in Chrome
    # for images. Chrome also makes a <url> absolute; we have no base URL here.
    return None


_SUFFIXES = {"number": "", "percentage": "%", "angle": "deg", "time": "s"}
_COMMA = tuple(parser.parse_component_value_list(", "))
_SPACE = tuple(parser.parse_component_value_list(" "))


def compute(matched: tuple, context) -> tuple:
    """The computed value of a :func:`match` result."""
    component, items, specified = matched
    name = component.name
    separator = _COMMA if component.multiplier == "#" else _SPACE
    result: list = []
    for item, value in zip(items, specified, strict=True):
        if result:
            result.extend(separator)
        text = _computed_text(name, item, value, context) if component.is_type else None
        if text is None:
            result.append(item)
        else:
            result.extend(parser.parse_component_value_list(text))
    return tuple(result)


class Descriptors:
    """The valid descriptors of one ``@property`` rule."""

    __slots__ = ("definition", "inherits", "initial_value", "syntax")

    def __init__(
        self,
        syntax: str,
        definition: tuple,
        inherits: bool,
        initial_value: tuple | None,
    ) -> None:
        self.syntax = syntax
        self.definition = definition
        self.inherits = inherits
        self.initial_value = initial_value


_STRAY = (
    tokenizer.CloseParenToken,
    tokenizer.CloseSquareToken,
    tokenizer.CloseCurlyToken,
    tokenizer.BadStringToken,
    tokenizer.BadURLToken,
)


def _is_declaration_value(tokens) -> bool:
    return not any(
        isinstance(item, _STRAY)
        or (isinstance(item, tokenizer.DelimToken) and item.value == "!")
        for item in tokens
    )


def parse_descriptors(content) -> Descriptors | None:
    """The descriptors of an ``@property`` block, or ``None`` if the rule is
    invalid. The last valid declaration of each descriptor wins."""
    syntax = definition = inherits = initial = None
    for declaration in parser.parse_declaration_list(content):
        if not isinstance(declaration, parser.Declaration) or declaration.important:
            continue
        name = declaration.name.lower()
        tokens = [
            item
            for item in declaration.value
            if not isinstance(item, tokenizer.WhitespaceToken)
        ]
        if name == "syntax":
            if len(tokens) == 1 and isinstance(tokens[0], tokenizer.StringToken):
                parsed = parse_syntax(tokens[0].value)
                if parsed is not None:
                    syntax, definition = tokens[0].value, parsed
        elif name == "inherits":
            if len(tokens) == 1 and isinstance(tokens[0], tokenizer.IdentToken):
                word = tokens[0].value.lower()
                if word in ("true", "false"):
                    inherits = word == "true"
        elif name == "initial-value" and _is_declaration_value(declaration.value):
            initial = tuple(declaration.value)
    # Chrome requires both, where the draft has defaults for them.
    if definition is None or inherits is None:
        return None
    if initial is not None:
        if properties._contains_var(initial) or properties._is_css_wide(initial):
            return None
        if definition != UNIVERSAL and (
            dependencies(initial) or match(definition, initial) is None
        ):
            return None
    elif definition != UNIVERSAL:
        return None
    return Descriptors(syntax, definition, inherits, initial)


class Registry:
    """The registrations of one resolver, with what every style shares.

    ``initials`` maps each property that has an initial value to its computed
    form. A style stores a custom property only when its value is not that
    object, so sixty registrations cost an element nothing. A property with
    an initial value is therefore never absent from a style.
    """

    def __init__(
        self,
        rules: dict,
        viewport: tuple[int | float, int | float],
        prefers_dark: bool,
    ) -> None:
        self.rules = rules
        self.initials: dict = {}
        self.initial_sizes: dict = {}
        # Names that do not inherit, and names with a syntax other than "*".
        self.local: set = set()
        self.typed: dict = {}
        # Computed values by what they depend on; see ``value``.
        self._values: dict = {}
        context = properties.ComputeContext(
            computed={},
            parent=None,
            root_font_size=16.0,
            viewport=viewport,
            is_root=False,
            prefers_dark=prefers_dark,
        )
        for name, rule in rules.items():
            definition = rule._definition
            if not rule.inherits:
                self.local.add(name)
            if definition != UNIVERSAL:
                self.typed[name] = definition
            value = rule.initial_value
            if value is None:
                continue
            if definition != UNIVERSAL:
                value = compute(match(definition, value), context)
            self.initials[name] = value
            self.initial_sizes[name] = properties.component_size(value)

    def value(self, key: tuple, flags: int, tokens, context, keep) -> tuple | None:
        """The computed value of ``tokens`` for the typed property ``key[0]``,
        as ``(value, size)``, or ``None`` when it does not match the syntax.

        ``key`` identifies the tokens, and ``keep`` is kept alive with them.
        Elements share the result unless it depends on something of theirs
        that differs, which ``flags`` (see :func:`dependencies`) says.
        """
        cq_key = None
        if flags & (CQ_W | CQ_H | CQ_IB):
            if flags & CQ_W:
                context.cq_axes |= properties._CQ_W
            if flags & CQ_H:
                context.cq_axes |= properties._CQ_H
            if flags & CQ_IB:
                context.cq_axes |= properties._CQ_I | properties._CQ_B
            lookup = context.container_unit_size
            if lookup is None:
                width, height = context.viewport
                vertical = context.vertical
                cq_key = (
                    width if flags & CQ_W else None,
                    height if flags & CQ_H else None,
                    (height if vertical else width) if flags & CQ_IB else None,
                    (width if vertical else height) if flags & CQ_IB else None,
                )
            else:
                cq_key = (
                    lookup("w", False) if flags & CQ_W else None,
                    lookup("h", False) if flags & CQ_H else None,
                    lookup("i", context.vertical) if flags & CQ_IB else None,
                    lookup("b", context.vertical) if flags & CQ_IB else None,
                )
        key = (
            *key,
            context.font_size if flags & FONT else None,
            context.line_height if flags & LINE else None,
            context.root_font_size if flags & ROOT else None,
            context.root_line_height if flags & ROOT_LINE else None,
            context.vertical if flags & WRITING else None,
            context.dark if flags & SCHEME else None,
            cq_key,
        )
        entry = self._values.get(key)
        if entry is None:
            matched = match(self.typed[key[0]], tokens)
            if matched is None:
                entry = (None, keep)
            else:
                value = compute(matched, context)
                entry = ((value, properties.component_size(value)), keep)
            self._values[key] = entry
        return entry[0]
