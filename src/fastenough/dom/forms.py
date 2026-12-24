"""Form control state, resetting and form submission (HTML §4.10, ADR 0043).

The state lives on the elements: a control's value and its dirty flag,
checkedness, and an option's selectedness. Until something sets them, they
follow the attributes. The functions here are what a front end, and later the
DOM bindings, use to read and change that state and to build what a form
sends.

``css`` reads the same state through ``control_value()`` and
``control_checked()``, so ``:checked``, ``:valid`` and the rest follow it.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

from fastenough.css import selectors
from fastenough.utils.encoding import get_encoding
from fastenough.utils.forms import (
    FileEntry,
    encode_multipart,
    encode_text_plain,
    encode_urlencoded,
)
from fastenough.utils.microsyntax import (
    is_valid_floating_point,
    parse_date,
    parse_floating_point,
    parse_local_datetime,
    parse_month,
    parse_non_negative_integer,
    parse_step,
    parse_time,
    parse_week,
    snap_to_step,
)
from fastenough.utils.url import resolve_url

from .namespaces import HTML_NAMESPACE
from .nodes import ControlElement, Document, Element, Node, ParentNode, Text

__all__ = [
    "FormSubmission",
    "checkedness",
    "control_type",
    "default_button",
    "entry_list",
    "form_elements",
    "form_owner",
    "implicit_submission",
    "invalid_controls",
    "is_disabled",
    "is_submit_button",
    "option_label",
    "option_value",
    "options",
    "radio_group",
    "reset",
    "selected_options",
    "selectedness",
    "set_checked",
    "set_selected",
    "set_user_value",
    "set_value",
    "submission",
    "value",
]

_WHITESPACE = " \t\n\f\r"
_INPUT_TYPES = frozenset(
    [
        "hidden",
        "text",
        "search",
        "tel",
        "url",
        "email",
        "password",
        "date",
        "month",
        "week",
        "time",
        "datetime-local",
        "number",
        "range",
        "color",
        "checkbox",
        "radio",
        "file",
        "submit",
        "image",
        "reset",
        "button",
    ]
)
_DEFAULT_MODE = frozenset({"hidden", "submit", "image", "reset", "button"})
_DEFAULT_ON_MODE = frozenset({"checkbox", "radio"})
# The input types whose presence blocks implicit submission.
_BLOCKING = frozenset(
    [
        "text",
        "search",
        "email",
        "url",
        "tel",
        "password",
        "date",
        "month",
        "week",
        "time",
        "datetime-local",
        "number",
    ]
)
_DIRNAME_TYPES = frozenset(
    [
        "hidden",
        "text",
        "search",
        "tel",
        "url",
        "email",
        "password",
        "submit",
        "reset",
        "button",
    ]
)
_CONTROL_NAMES = frozenset({"button", "input", "select", "textarea"})
_DISABLED = selectors.compile(":disabled")
_INVALID = selectors.compile(":invalid")


@dataclass(frozen=True, slots=True)
class FormSubmission:
    """The navigation a submitted form asks for."""

    method: str  # "GET" or "POST"
    url: str
    body: bytes | None
    content_type: str | None


def _is(element: Node | None, name: str) -> bool:
    return (
        isinstance(element, Element)
        and element.local_name == name
        and element.namespace_uri == HTML_NAMESPACE
    )


def _elements(root: Node) -> Iterator[Element]:
    """``root`` and its descendant elements, in tree order."""
    stack = [root]
    while stack:
        node = stack.pop()
        if isinstance(node, Element):
            yield node
        if isinstance(node, ParentNode):
            stack.extend(reversed(node.child_nodes))


def _root(node: Node) -> Node:
    while node.parent is not None:
        node = node.parent
    return node


def control_type(element: Element) -> str:
    """The type state of an ``input`` or ``button``; else the element's name."""
    name = element.local_name
    if name not in ("input", "button"):
        return name
    raw = element.get_attribute("type")
    kind = raw.lower() if raw is not None and raw.isascii() else raw
    if name == "button":
        return kind if kind in ("reset", "button") else "submit"
    return kind if kind in _INPUT_TYPES else "text"


def is_disabled(element: Element) -> bool:
    """Whether the control is actually disabled (``:disabled``)."""
    return _DISABLED.matches(element)


# Form owners


def _ids(root: Node) -> dict[str, Element]:
    found: dict[str, Element] = {}
    for element in _elements(root):
        identifier = element.get_attribute("id")
        if identifier:
            found.setdefault(identifier, element)
    return found


def _owner(element: Element, ids: dict[str, Element] | None) -> Element | None:
    root = None
    if element.has_attribute("form") and element.local_name != "option":
        root = _root(element)
        if isinstance(root, Document):
            if ids is None:
                ids = _ids(root)
            named = ids.get(element.get_attribute("form") or "")
            return named if _is(named, "form") else None
    parent = element.parent
    while parent is not None:
        if _is(parent, "form"):
            return parent  # type: ignore[return-value]
        parent = parent.parent
    if isinstance(element, ControlElement) and element._control is not None:
        form = element._control.parser_form
        if form is not None and _root(form) is _root(element):
            return form
    return None


def form_owner(element: Element) -> Element | None:
    """The control's form: ``form=`` by id, an ancestor, or the parser's."""
    return _owner(element, None)


def form_elements(form: Element) -> list[Element]:
    """The ``button``, ``input``, ``select`` and ``textarea`` of ``form``, in tree order."""
    root = _root(form)
    ids = _ids(root)
    return [
        element
        for element in _elements(root)
        if element.local_name in _CONTROL_NAMES
        and element.namespace_uri == HTML_NAMESPACE
        and _owner(element, ids) is form
    ]


# Values


def _child_text(element: Element) -> str:
    return "".join(
        child.data for child in element.child_nodes if isinstance(child, Text)
    )


def _newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _strip_newlines(text: str) -> str:
    return text.replace("\r", "").replace("\n", "")


def _number_text(number: float) -> str:
    if number == int(number) and abs(number) < 1e21:
        return str(int(number))
    return repr(number)


def _sanitize_range(element: Element, text: str) -> str:
    raw_min = element.get_attribute("min")
    raw_max = element.get_attribute("max")
    low = None if raw_min is None else parse_floating_point(raw_min)
    high = None if raw_max is None else parse_floating_point(raw_max)
    base = low
    low = 0.0 if low is None else low
    high = 100.0 if high is None else high
    if is_valid_floating_point(text):
        number = float(text)
    else:
        number = low if high < low else low / 2.0 + high / 2.0
    if number < low:
        number = low
    elif number > high >= low:
        number = high
    step = parse_step(element.get_attribute("step"), 1.0, 1.0)
    if step is not None:
        if base is None:
            raw = element.get_attribute("value")
            base = None if raw is None else parse_floating_point(raw)
        number = snap_to_step(number, step, base or 0.0, low, high)
    return _number_text(number)


def _shortest_time(hour: int, minute: int, second: float) -> str:
    text = f"{hour:02d}:{minute:02d}"
    if second:
        milliseconds = round(second * 1000)
        text += f":{milliseconds // 1000:02d}"
        if milliseconds % 1000:
            text += f".{milliseconds % 1000:03d}".rstrip("0")
    return text


def _sanitize(element: Element, kind: str, text: str) -> str:
    """The value sanitization algorithm of an input's type."""
    if kind in ("text", "search", "tel", "password"):
        return _strip_newlines(text)
    if kind == "url":
        return _strip_newlines(text).strip(_WHITESPACE)
    if kind == "email":
        if element.has_attribute("multiple"):
            return ",".join(part.strip(_WHITESPACE) for part in text.split(","))
        return _strip_newlines(text).strip(_WHITESPACE)
    if kind == "number":
        return text if is_valid_floating_point(text) else ""
    if kind == "range":
        return _sanitize_range(element, text)
    if kind == "color":
        valid = len(text) == 7 and text[0] == "#"
        valid = valid and all(c in "0123456789abcdefABCDEF" for c in text[1:])
        return text.lower() if valid else "#000000"
    if kind == "date":
        return text if parse_date(text) is not None else ""
    if kind == "month":
        return text if parse_month(text) is not None else ""
    if kind == "week":
        return text if parse_week(text) is not None else ""
    if kind == "time":
        return text if parse_time(text) is not None else ""
    if kind == "datetime-local":
        parsed = parse_local_datetime(text)
        if parsed is None:
            return ""
        year, month, day, hour, minute, second = parsed
        return f"{year:04d}-{month:02d}-{day:02d}T" + _shortest_time(
            hour, minute, second
        )
    return text


def value(element: Element) -> str:
    """The control's value, as its ``value`` IDL attribute gives it."""
    name = element.local_name
    live = element.control_value() if isinstance(element, ControlElement) else None
    if name == "textarea":
        return live if live is not None else _newlines(_child_text(element))
    if name == "select":
        chosen = selected_options(element)
        return option_value(chosen[0]) if chosen else ""
    if name == "option":
        return option_value(element)
    if name != "input":
        return element.get_attribute("value") or ""
    kind = control_type(element)
    attribute = element.get_attribute("value")
    if kind in _DEFAULT_MODE:
        return attribute or ""
    if kind in _DEFAULT_ON_MODE:
        return "on" if attribute is None else attribute
    if kind == "file":
        return ""
    return _sanitize(element, kind, (attribute or "") if live is None else live)


def set_value(element: Element, text: str) -> None:
    """Set the value, as assigning the ``value`` IDL attribute does."""
    name = element.local_name
    if name == "select":
        for option in options(element):
            if option_value(option) == text:
                set_selected(option, True)
                return
        for option in options(element):
            set_selected(option, False)
        return
    if not isinstance(element, ControlElement):
        element.set_attribute("value", text)
        return
    if name == "textarea":
        element._require_control().value = _newlines(text)
        return
    kind = control_type(element)
    if name != "input" or kind in _DEFAULT_MODE or kind in _DEFAULT_ON_MODE:
        element.set_attribute("value", text)
    elif kind != "file":
        element._require_control().value = _sanitize(element, kind, text)


def set_user_value(element: ControlElement, text: str) -> None:
    """Keep what the user has typed into a text field, unsanitized.

    A half typed number or date stays on screen; :func:`value`, and so
    submission, sanitizes it.
    """
    element._require_control().value = _newlines(text)


# Checkedness


def radio_group(element: Element) -> list[Element]:
    """The radio buttons of ``element``'s group, itself included."""
    name = element.get_attribute("name")
    if not name:
        return [element]
    root = _root(element)
    ids = _ids(root)
    owner = _owner(element, ids)
    return [
        other
        for other in _elements(root)
        if _is(other, "input")
        and other.get_attribute("name") == name
        and control_type(other) == "radio"
        and _owner(other, ids) is owner
    ]


def checkedness(element: Element) -> bool:
    """Whether a check box or radio button is checked."""
    live = element.control_checked() if isinstance(element, ControlElement) else None
    if live is not None:
        return live
    if not element.has_attribute("checked"):
        return False
    if control_type(element) != "radio":
        return True
    # Of several ``checked`` attributes in a group, the last one wins.
    group = radio_group(element)
    later = group[group.index(element) + 1 :]
    return not any(other.has_attribute("checked") for other in later)


def set_checked(element: ControlElement, checked: bool) -> None:
    """Check or uncheck, unchecking the rest of a radio button's group."""
    state = element._require_control()
    state.checked = bool(checked)
    state.dirty_checked = True
    if checked and control_type(element) == "radio":
        for other in radio_group(element):
            if other is not element:
                other._require_control().checked = False  # type: ignore[attr-defined]


# Options


def options(select: Element) -> list[Element]:
    """The options of a ``<select>``, those in ``optgroup``s included."""
    found = []
    for child in select.children:
        if _is(child, "option"):
            found.append(child)
        elif _is(child, "optgroup"):
            found += [option for option in child.children if _is(option, "option")]
    return found


def option_label(option: Element) -> str:
    """The ``label`` attribute, else the option's collapsed text."""
    return option.get_attribute("label") or _option_text(option)


def _option_text(option: Element) -> str:
    parts = []
    stack = list(reversed(option.child_nodes))
    while stack:
        node = stack.pop()
        if isinstance(node, Text):
            parts.append(node.data)
        elif isinstance(node, Element) and node.local_name != "script":
            stack.extend(reversed(node.child_nodes))
    text = "".join(parts)
    for ch in "\t\n\f\r":
        text = text.replace(ch, " ")
    return " ".join(part for part in text.split(" ") if part)


def option_value(option: Element) -> str:
    """The ``value`` attribute, else the option's collapsed text."""
    attribute = option.get_attribute("value")
    return _option_text(option) if attribute is None else attribute


def _raw_selected(option: Element) -> bool:
    live = option.control_checked() if isinstance(option, ControlElement) else None
    return option.has_attribute("selected") if live is None else live


def selected_options(select: Element) -> list[Element]:
    """The selected options, by the selectedness setting algorithm."""
    every = options(select)
    chosen = [option for option in every if _raw_selected(option)]
    if select.has_attribute("multiple"):
        return chosen
    if chosen:
        return chosen[-1:]
    size = parse_non_negative_integer(select.get_attribute("size") or "") or 1
    if size == 1:
        for option in every:
            group = option.parent_element
            if option.has_attribute("disabled"):
                continue
            if _is(group, "optgroup") and group.has_attribute("disabled"):
                continue
            return [option]
    return []


def _select_of(option: Element) -> Element | None:
    parent = option.parent_element
    if _is(parent, "optgroup"):
        parent = parent.parent_element
    return parent if _is(parent, "select") else None


def selectedness(option: Element) -> bool:
    """Whether an ``<option>`` is selected."""
    select = _select_of(option)
    if select is None:
        return _raw_selected(option)
    return option in selected_options(select)


def set_selected(option: ControlElement, selected: bool) -> None:
    """Select or deselect; a single ``<select>`` deselects the others."""
    select = _select_of(option)
    if select is not None and selected and not select.has_attribute("multiple"):
        for other in options(select):
            state = other._require_control()  # type: ignore[attr-defined]
            state.selected = other is option
    state = option._require_control()
    state.selected = bool(selected)
    state.selected_dirty = True


# Reset


def reset(form: Element) -> None:
    """The form reset algorithm: every control goes back to its attributes."""
    for element in form_elements(form):
        targets = options(element) if element.local_name == "select" else [element]
        for target in targets:
            if isinstance(target, ControlElement) and target._control is not None:
                state = target._control
                state.value = None
                state.checked = None
                state.dirty_checked = False
                state.selected = None
                state.selected_dirty = False


# Submission


def is_submit_button(element: Element) -> bool:
    """A ``<button>`` or ``<input>`` that submits its form."""
    return element.local_name in ("button", "input") and control_type(element) in (
        "submit",
        "image",
    )


def default_button(form: Element) -> Element | None:
    """The first submit button of the form, in tree order."""
    for element in form_elements(form):
        if is_submit_button(element):
            return element
    return None


def implicit_submission(field: Element) -> tuple[Element, Element | None] | None:
    """What Enter in ``field`` submits: ``(form, submitter)``, or ``None``."""
    form = form_owner(field)
    if form is None:
        return None
    button = default_button(form)
    if button is not None:
        return None if is_disabled(button) else (form, button)
    blocking = sum(
        element.local_name == "input" and control_type(element) in _BLOCKING
        for element in form_elements(form)
    )
    return None if blocking > 1 else (form, None)


def _in_datalist(element: Element) -> bool:
    parent = element.parent
    while parent is not None:
        if _is(parent, "datalist"):
            return True
        parent = parent.parent
    return False


def _direction(element: Node | None) -> str:
    while isinstance(element, Element):
        attribute = (element.get_attribute("dir") or "").lower()
        if attribute in ("ltr", "rtl"):
            return attribute
        element = element.parent
    return "ltr"


def entry_list(
    form: Element,
    submitter: Element | None = None,
    *,
    coordinates: tuple[int, int] = (0, 0),
    encoding: str = "UTF-8",
) -> list[tuple[str, str | FileEntry]]:
    """Construct the entry list (``coordinates`` are an image button's)."""
    entries: list[tuple[str, str | FileEntry]] = []
    for field in form_elements(form):
        tag = field.local_name
        kind = control_type(field)
        is_button = tag == "button" or (
            tag == "input" and kind in ("submit", "reset", "button", "image")
        )
        if (is_button and field is not submitter) or _in_datalist(field):
            continue
        if is_disabled(field):
            continue
        if kind in _DEFAULT_ON_MODE and not checkedness(field):
            continue
        name = field.get_attribute("name") or ""
        if tag == "input" and kind == "image":
            prefix = f"{name}." if name else ""
            entries.append((prefix + "x", str(coordinates[0])))
            entries.append((prefix + "y", str(coordinates[1])))
            continue
        if not name:
            continue
        if tag == "select":
            entries += [
                (name, option_value(option))
                for option in selected_options(field)
                if not is_disabled(option)
            ]
        elif kind == "file":
            entries.append((name, FileEntry("", "application/octet-stream", b"")))
        elif kind == "hidden" and name == "_charset_":
            entries.append((name, encoding))
        else:
            entries.append((name, value(field)))
        direction = field.get_attribute("dirname")
        if direction and (tag == "textarea" or kind in _DIRNAME_TYPES):
            entries.append((direction, _direction(field)))
    return entries


def invalid_controls(form: Element) -> list[Element]:
    """The controls of ``form`` that fail constraint validation."""
    ids = _ids(_root(form))
    return [
        element
        for element in _INVALID.select(_root(form))
        if element.local_name in _CONTROL_NAMES and _owner(element, ids) is form
    ]


def _submit_attribute(
    form: Element, submitter: Element | None, name: str
) -> str | None:
    if submitter is not None:
        override = submitter.get_attribute(f"form{name}")
        if override is not None:
            return override
    return form.get_attribute(name)


def _form_encoding(form: Element, document: Document) -> str:
    for label in (form.get_attribute("accept-charset") or "").split():
        found = get_encoding(label)
        if found is not None:
            break
    else:
        found = document.character_set
    return "UTF-8" if found in ("replacement", "UTF-16BE", "UTF-16LE") else found


def submission(
    form: Element,
    submitter: Element | None = None,
    *,
    document_url: str,
    base_url: str | None = None,
    coordinates: tuple[int, int] = (0, 0),
) -> FormSubmission | None:
    """What submitting ``form`` navigates to, or ``None`` if it goes nowhere.

    Nothing is submitted by a form that is not in a document, a ``dialog``
    method, or a ``javascript:`` or ``mailto:`` action. Constraint validation
    is the caller's (:func:`invalid_controls`).
    """
    document = _root(form)
    if not isinstance(document, Document):
        return None
    method = (_submit_attribute(form, submitter, "method") or "").lower()
    if method == "dialog":
        return None
    action = (_submit_attribute(form, submitter, "action") or "").strip(_WHITESPACE)
    url = resolve_url(base_url or document_url, action) if action else document_url
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme in ("javascript", "mailto"):
        return None
    encoding = _form_encoding(form, document)
    entries = entry_list(form, submitter, coordinates=coordinates, encoding=encoding)
    if method != "post":
        query = encode_urlencoded(entries, encoding)
        return FormSubmission(
            "GET", urlunsplit(parts._replace(query=query)), None, None
        )
    if scheme not in ("http", "https"):
        return FormSubmission("GET", url, None, None)
    enctype = (_submit_attribute(form, submitter, "enctype") or "").lower()
    if enctype == "multipart/form-data":
        body, content_type = encode_multipart(entries, encoding)
    elif enctype == "text/plain":
        body, content_type = encode_text_plain(entries, encoding), "text/plain"
    else:
        body = encode_urlencoded(entries, encoding).encode("ascii")
        content_type = "application/x-www-form-urlencoded"
    return FormSubmission("POST", url, body, content_type)
