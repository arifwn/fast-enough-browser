"""The state of a form control, as its attributes describe it (step 6c-2).

This is the one place that reads what a control shows: its kind, the value or
label, whether that is a placeholder, whether it is checked or disabled and
which options are selected. ``ui`` will later replace attribute values with
what the user typed, and this module is where that goes in.
"""

from __future__ import annotations

from typing import Any, NamedTuple

from fastenough import dom
from fastenough.css import selectors
from fastenough.utils.microsyntax import parse_non_negative_integer

__all__ = [
    "BUTTON_TYPES",
    "TEXT_TYPES",
    "Option",
    "control_kind",
    "is_checked",
    "is_disabled",
    "is_list_box",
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
# Left to step 6c-3 (and ``hidden``, which has no box).
_UNSUPPORTED_TYPES = frozenset({"file", "range", "color", "hidden"})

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
    if value in TEXT_TYPES or value in BUTTON_TYPES or value in _UNSUPPORTED_TYPES:
        return value
    if value in ("checkbox", "radio", "image"):
        return value
    return "text"


def control_kind(element: Any) -> str | None:
    """What kind of control ``element`` is, or ``None``.

    One of ``"text"``, ``"password"``, ``"button"`` (an input),
    ``"button-element"``, ``"checkbox"``, ``"radio"``, ``"textarea"``,
    ``"select"``, ``"list"`` (a list box) or ``"image"``.
    """
    name = element.local_name
    if name not in ("input", "button", "textarea", "select"):
        return None
    if getattr(element, "namespace_uri", _HTML) != _HTML:
        return None
    if name == "button":
        return "button-element"
    if name == "textarea":
        return "textarea"
    if name == "select":
        return "list" if is_list_box(element) else "select"
    kind = input_type(element)
    if kind == "password":
        return "password"
    if kind in TEXT_TYPES:
        return "text"
    if kind in BUTTON_TYPES:
        return "button"
    if kind in ("checkbox", "radio", "image"):
        return kind
    return None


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
