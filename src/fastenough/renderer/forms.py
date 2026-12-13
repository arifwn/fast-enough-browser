"""The state of a form control, as its attributes describe it (steps 6c-2, 6c-3).

This is the one place that reads what a control shows: its kind, the value or
label, whether that is a placeholder, whether it is checked or disabled and
which options are selected. ``ui`` will later replace attribute values with
what the user typed, and this module is where that goes in.
"""

from __future__ import annotations

import math
from typing import Any, NamedTuple

from fastenough import dom
from fastenough.css import parser, selectors, values
from fastenough.utils.microsyntax import (
    is_valid_floating_point,
    parse_floating_point,
    parse_non_negative_integer,
)

from .display_list import channel_byte

__all__ = [
    "BUTTON_TYPES",
    "TEXT_TYPES",
    "Option",
    "color_value",
    "control_kind",
    "file_labels",
    "is_checked",
    "is_disabled",
    "is_list_box",
    "meter_state",
    "progress_position",
    "range_position",
    "select_options",
    "select_rows",
    "selected_option",
    "shown_value",
    "size_attribute",
    "text_area_value",
]

_HTML = "http://www.w3.org/1999/xhtml"
_ASCII_WHITESPACE = " \t\n\f\r"

# Input types that are one line of text. ``size`` applies to the first group.
_SIZED_TYPES = frozenset({"text", "search", "email", "url", "tel", "password"})
_DATE_TYPES = frozenset({"date", "month", "week", "time", "datetime-local"})
TEXT_TYPES = _SIZED_TYPES | _DATE_TYPES | {"number"}
BUTTON_TYPES = {"submit": "Submit", "reset": "Reset", "button": ""}
# The remaining types; ``hidden`` has no box.
_OTHER_TYPES = frozenset(
    {"checkbox", "radio", "image", "file", "range", "color", "hidden"}
)

# Bounds for hostile ``size``, ``cols`` and ``rows`` values.
_MAX_CHARS = 1000

_CHECKED = selectors.compile(":checked")
_DISABLED = selectors.compile(":disabled")


class Option(NamedTuple):
    """One row of a ``<select>``: an option or an ``optgroup`` label."""

    label: str
    is_group: bool
    in_group: bool
    selected: bool
    disabled: bool


def input_type(element: Any) -> str:
    """The input's type state; a missing or unknown type is ``"text"``."""
    raw = element.get_attribute("type")
    if raw is None:
        return "text"
    value = raw.lower() if raw.isascii() else raw
    if value in TEXT_TYPES or value in BUTTON_TYPES or value in _OTHER_TYPES:
        return value
    return "text"


def control_kind(element: Any) -> str | None:
    """What kind of control ``element`` is, or ``None``.

    One of ``"text"``, ``"password"``, ``"button"`` (an input),
    ``"button-element"``, ``"checkbox"``, ``"radio"``, ``"textarea"``,
    ``"select"``, ``"list"`` (a list box), ``"image"``, ``"file"``,
    ``"range"``, ``"color"``, ``"progress"`` or ``"meter"``.
    """
    name = element.local_name
    if name not in ("input", "button", "textarea", "select", "progress", "meter"):
        return None
    if getattr(element, "namespace_uri", _HTML) != _HTML:
        return None
    if name == "button":
        return "button-element"
    if name in ("textarea", "progress", "meter"):
        return name
    if name == "select":
        return "list" if is_list_box(element) else "select"
    kind = input_type(element)
    if kind == "password":
        return "password"
    if kind in TEXT_TYPES:
        return "text"
    if kind in BUTTON_TYPES:
        return "button"
    return None if kind == "hidden" else kind


def is_checked(element: Any) -> bool:
    """``:checked``, so a ``pseudo_class_state`` hook counts (ADR 0014)."""
    return _CHECKED.matches(element)


def is_disabled(element: Any) -> bool:
    """``:disabled``, including what a ``<fieldset>`` or a hook disables."""
    return _DISABLED.matches(element)


def _strip_newlines(value: str) -> str:
    return value.replace("\r", "").replace("\n", "")


def shown_value(element: Any) -> tuple[str, bool]:
    """``(text, is_placeholder)`` for a text input or an input button.

    A password is returned as one bullet per character, so its value never
    leaves this module.
    """
    kind = input_type(element)
    if kind in BUTTON_TYPES:
        value = element.get_attribute("value")
        if value is None:
            return BUTTON_TYPES[kind], False
        return _strip_newlines(value), False
    value = _strip_newlines(element.get_attribute("value") or "")
    if value:
        if kind == "password":
            return "•" * len(value), False
        return value, False
    if kind in _DATE_TYPES:
        return "", False
    placeholder = element.get_attribute("placeholder")
    if placeholder:
        return _strip_newlines(placeholder), True
    return "", False


def text_area_value(element: Any) -> tuple[str, bool]:
    """``(text, is_placeholder)`` for a ``<textarea>``."""
    value = "".join(
        child.data for child in element.child_nodes if isinstance(child, dom.Text)
    )
    if value:
        return value.replace("\r\n", "\n").replace("\r", "\n"), False
    placeholder = element.get_attribute("placeholder")
    if placeholder:
        return placeholder.replace("\r\n", "\n").replace("\r", "\n"), True
    return "", False


def size_attribute(element: Any, name: str, default: int) -> int:
    """``size``, ``cols`` or ``rows``: an invalid or zero value is ``default``."""
    ignored = name == "size" and element.local_name == "input"
    if ignored and input_type(element) not in _SIZED_TYPES:
        return default
    raw = element.get_attribute(name)
    if raw is None:
        return default
    value = parse_non_negative_integer(raw)
    if not value:
        return default
    return min(value, _MAX_CHARS)


def is_list_box(element: Any) -> bool:
    """Whether a ``<select>`` shows rows instead of the selected option."""
    return element.has_attribute("multiple") or size_attribute(element, "size", 0) > 1


def select_rows(element: Any) -> int:
    """How many rows a list box shows."""
    default = 4 if element.has_attribute("multiple") else 1
    return size_attribute(element, "size", default)


def _collapse(text: str) -> str:
    out = text
    for ch in "\t\n\f\r":
        out = out.replace(ch, " ")
    return " ".join(part for part in out.split(" ") if part)


def _option_label(option: Any) -> str:
    label = option.get_attribute("label")
    if label:
        return label
    parts: list[str] = []
    stack = list(reversed(list(option.child_nodes)))
    while stack:
        node = stack.pop()
        if isinstance(node, dom.Text):
            parts.append(node.data)
        elif getattr(node, "local_name", None) not in (None, "script"):
            stack.extend(reversed(list(node.child_nodes)))
    return _collapse("".join(parts))


def _option(element: Any, in_group: bool, off: bool | None) -> Option:
    if off is None:
        disabled = is_disabled(element)
    else:
        # A disabled select disables every option for ``:disabled``, which
        # must not change the one it shows.
        disabled = off or element.has_attribute("disabled")
    return Option(
        _option_label(element),
        False,
        in_group,
        is_checked(element),
        disabled,
    )


def select_options(element: Any) -> list[Option]:
    """The options and ``optgroup`` labels of a ``<select>``, in order."""
    rows: list[Option] = []
    off = False if is_disabled(element) else None
    for child in element.child_nodes:
        name = getattr(child, "local_name", None)
        if name == "option":
            rows.append(_option(child, False, off))
        elif name == "optgroup":
            label = child.get_attribute("label") or ""
            group_off = child.has_attribute("disabled")
            rows.append(
                Option(
                    label,
                    True,
                    False,
                    False,
                    is_disabled(child) if off is None else group_off,
                )
            )
            for option in child.child_nodes:
                if getattr(option, "local_name", None) == "option":
                    rows.append(
                        _option(option, True, None if off is None else group_off)
                    )
    return rows


def selected_option(options: list[Option]) -> Option | None:
    """The option a closed ``<select>`` shows.

    The last one that is selected, else the first one that is not disabled.
    """
    for option in reversed(options):
        if option.selected and not option.is_group:
            return option
    for option in options:
        if not option.disabled and not option.is_group:
            return option
    return None


def file_labels(element: Any) -> tuple[str, str]:
    """``(button, text)`` of a file input; the ``value`` attribute is ignored."""
    button = "Choose Files" if element.has_attribute("multiple") else "Choose File"
    return button, "No file chosen"


def _number(element: Any, name: str) -> float | None:
    raw = element.get_attribute(name)
    return None if raw is None else parse_floating_point(raw)


def _fraction(value: float, low: float, high: float) -> float:
    """Where ``value`` lies from ``low`` to ``high``, as 0 to 1."""
    if not high > low:
        return 0.0
    span = high - low
    if math.isinf(span):  # -1e308 to 1e308
        span = high / 2.0 - low / 2.0
        part = value / 2.0 - low / 2.0
    else:
        part = value - low
    return max(0.0, min(1.0, part / span))


def _snap_to_step(value: float, element: Any, low: float, high: float) -> float:
    """The nearest number on the step grid within the range (ties go up)."""
    raw = element.get_attribute("step")
    if raw is not None and raw.isascii() and raw.lower() == "any":
        return value
    step = None if raw is None else parse_floating_point(raw)
    if step is None or step <= 0.0:
        step = 1.0
    base = _number(element, "min")
    if base is None:
        base = _number(element, "value")
    if base is None:
        base = 0.0
    steps = (value - base) / step
    if not math.isfinite(steps):
        return value
    # The tolerance makes ``0.35`` on steps of ``0.1`` a tie, as in decimal.
    below = math.floor(steps)
    nearest = below + 1 if steps - below >= 0.5 - 1e-9 else below
    # If the nearest one is outside the range, the other neighbour may fit.
    for count in (nearest, below, below + 1):
        candidate = base + count * step
        if candidate >= low and (high < low or candidate <= high):
            return candidate
    return value


def range_position(element: Any) -> float:
    """Where the thumb of a range input is, from 0 (start) to 1 (end)."""
    low = _number(element, "min")
    low = 0.0 if low is None else low
    high = _number(element, "max")
    high = 100.0 if high is None else high
    raw = element.get_attribute("value")
    if raw is not None and is_valid_floating_point(raw):
        value = float(raw)
    elif high >= low:
        value = low / 2.0 + high / 2.0
    else:
        value = low
    if value < low:
        value = low
    elif value > high >= low:
        value = high
    return _fraction(_snap_to_step(value, element, low, high), low, high)


def color_value(element: Any) -> tuple[int, int, int]:
    """The sRGB colour of a color input; black if the value is not a colour.

    Like Chrome, any CSS color is accepted except ``currentcolor``,
    ``color-mix()``, ``light-dark()`` and one with a comment, and the alpha
    is dropped.
    """
    raw = element.get_attribute("value")
    color = None
    if raw is not None and "/*" not in raw:
        color = values.parse_color(parser.parse_component_value_list(raw))
    if isinstance(color, values.ColorFunction):
        color = values.convert_color(color, "srgb")
    if not isinstance(color, values.Color):
        return (0, 0, 0)
    r, g, b = (
        channel_byte(c) if math.isfinite(c) else 0 for c in (color.r, color.g, color.b)
    )
    return (r, g, b)


def progress_position(element: Any) -> float | None:
    """``value / max`` of a ``<progress>``, or ``None`` if indeterminate."""
    if not element.has_attribute("value"):
        return None
    high = _number(element, "max")
    if high is None or high <= 0.0:
        high = 1.0
    value = _number(element, "value")
    if value is None or value <= 0.0:
        return 0.0
    return min(value, high) / high


def meter_state(element: Any) -> tuple[float, int]:
    """``(position, region)`` of a ``<meter>``.

    The region is 0 for the optimum one, 1 for a suboptimal one and 2 for an
    even less good one.
    """

    def clamped(name: str, default: float, low: float, high: float) -> float:
        value = _number(element, name)
        return max(low, min(high, default if value is None else value))

    minimum = _number(element, "min")
    minimum = 0.0 if minimum is None else minimum
    maximum = _number(element, "max")
    maximum = max(1.0 if maximum is None else maximum, minimum)
    value = clamped("value", 0.0, minimum, maximum)
    low = clamped("low", minimum, minimum, maximum)
    # The high boundary cannot be below the low one.
    high = clamped("high", maximum, low, maximum)
    optimum = clamped("optimum", minimum / 2.0 + maximum / 2.0, minimum, maximum)
    if optimum < low:
        region = 0 if value <= low else 1 if value <= high else 2
    elif optimum > high:
        region = 0 if value >= high else 1 if value >= low else 2
    else:
        region = 0 if low <= value <= high else 1
    return _fraction(value, minimum, maximum), region
