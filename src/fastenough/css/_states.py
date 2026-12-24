"""Derived element state for the state pseudo-classes.

Private helpers behind ``css.selectors``: the tree-derived defaults for
``:defined``, ``:open`` and the form pseudo-classes, plus the element
namespace check the selector engine shares with this module. Everything here
reads the element through the same protocol the selector engine uses, plus
the optional ``text_content`` property, so this module never imports ``dom``.

The element's ``pseudo_class_state(name)`` hook (ADR 0014) is asked first by
the selector engine; the helpers here run only when the hook is absent or
returns ``None``.

Where a helper walks the ancestor chain (the disabled-fieldset rule,
``contenteditable`` inheritance, the nearest disabled ``select`` and the
concept-option-disabled boundary), the result is memoized in the selector
cache under a key whose first item is a string, so it cannot collide with the
memo's ``(id, id)`` entries. Each entry holds the element itself, so its id
stays valid while the entry exists, and the walk up stops at the first
memoized ancestor, so a deep subtree is walked once, not once per element.
The first ``legend`` child of a fieldset is memoized the same way, because
every child of a disabled fieldset asks for it.

Live values, checkedness and selectedness come from the optional
``control_value()`` and ``control_checked()`` members when an element has them,
else from the attributes.

Approximations, documented per function: there is no form owner, so default
buttons match only through the hook; a value from an attribute is not
sanitized, so a ``type=number`` input with a non-numeric ``value`` does not
show its placeholder.
"""

from __future__ import annotations

import ipaddress

from fastenough.utils.microsyntax import (
    date_to_ms,
    has_step_mismatch,
    is_valid_floating_point,
    local_datetime_to_ms,
    month_to_number,
    parse_date,
    parse_floating_point,
    parse_local_datetime,
    parse_month,
    parse_non_negative_integer,
    parse_step,
    parse_time,
    parse_week,
    time_to_ms,
    week_to_ms,
)

# The HTML namespace URI from Infra. Copied instead of imported from ``dom``:
# css must never import dom (ADR 0003).
HTML_NAMESPACE = "http://www.w3.org/1999/xhtml"


def element_namespace(element):
    """The element's namespace URI; elements without the property are HTML."""
    try:
        return element.namespace_uri
    except AttributeError:
        return HTML_NAMESPACE


def is_html(element) -> bool:
    """Whether ``element`` is an HTML element; a missing namespace means HTML."""
    return element_namespace(element) == HTML_NAMESPACE


def _ascii_lower(text):
    """Lowercase ASCII code points only, leaving other characters alone."""
    if text.isascii():
        return text.lower()
    return "".join(char.lower() if char.isascii() else char for char in text)


# The ``input`` states each attribute applies to, from the HTML input summary
# table, and the full list of known type states.
_INPUT_TYPES = frozenset(
    {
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
    }
)
_REQUIRED_TYPES = frozenset(
    {
        "text",
        "search",
        "url",
        "tel",
        "email",
        "password",
        "date",
        "month",
        "week",
        "time",
        "datetime-local",
        "number",
        "checkbox",
        "radio",
        "file",
    }
)
_READONLY_TYPES = frozenset(
    {
        "text",
        "search",
        "url",
        "tel",
        "email",
        "password",
        "date",
        "month",
        "week",
        "time",
        "datetime-local",
        "number",
    }
)
_PLACEHOLDER_TYPES = frozenset(
    {"text", "search", "url", "tel", "email", "password", "number"}
)
_CHECKED_TYPES = frozenset({"checkbox", "radio"})
# The elements :enabled and :disabled can match (form-associated custom
# elements are out of scope: there is no registry).
_FORM_CONTROL_NAMES = frozenset(
    {"button", "input", "select", "textarea", "optgroup", "option", "fieldset"}
)
# Hyphen-containing SVG and MathML names that are not valid custom element
# names, from the HTML Standard's list.
_RESERVED_CUSTOM_ELEMENT_NAMES = frozenset(
    {
        "annotation-xml",
        "color-profile",
        "font-face",
        "font-face-src",
        "font-face-uri",
        "font-face-format",
        "font-face-name",
        "missing-glyph",
    }
)


def input_type(element):
    """An ``input`` element's type state; missing or unknown means ``text``."""
    value = element.get_attribute("type")
    if value is not None:
        value = _ascii_lower(value)
        if value in _INPUT_TYPES:
            return value
    return "text"


# Live control state. ``dom``'s controls (or a host's) say what the user
# changed through two optional methods, ``control_value()`` and
# ``control_checked()``; ``None`` means the attributes apply.


def _value_of(element):
    """The control's live value, else its ``value`` attribute."""
    hook = getattr(element, "control_value", None)
    if hook is not None:
        value = hook()
        if value is not None:
            return value
    return element.get_attribute("value")


def _checked_of(element, attribute):
    """Live checkedness or selectedness, else whether ``attribute`` is set."""
    hook = getattr(element, "control_checked", None)
    if hook is not None:
        value = hook()
        if value is not None:
            return value
    return element.get_attribute(attribute) is not None


def _textarea_value(element):
    hook = getattr(element, "control_value", None)
    if hook is not None:
        value = hook()
        if value is not None:
            return value
    return getattr(element, "text_content", None)


# :defined


def _is_valid_custom_element_name(name):
    """Whether ``name`` is a valid custom element name, as the parser sees it.

    The full spec grammar also allows non-ASCII code points; the HTML parser
    produces tag names that only need the checks here.
    """
    if not name:
        return False
    first = name[0]
    if not (first.isascii() and first.isalpha() and not first.isupper()):
        return False
    if "-" not in name:
        return False
    if any(char.isascii() and char.isupper() for char in name):
        return False
    return name not in _RESERVED_CUSTOM_ELEMENT_NAMES


def is_defined(element):
    """:defined's default: everything but unregistered custom elements.

    There is no custom element registry, so an HTML element whose local name
    is a valid custom element name stays undefined, and so does an element
    with an ``is`` attribute (a customized built-in whose definition is
    unknown). Foreign elements are defined.
    """
    if not is_html(element):
        return True
    if element.get_attribute("is") is not None:
        return False
    return not _is_valid_custom_element_name(element.local_name)


def is_open(element):
    """:open's default: HTML ``details`` and ``dialog`` with an ``open`` attribute.

    Open ``select`` drop-downs and ``input`` pickers are interaction state and
    are answered by the hook alone.
    """
    return (
        is_html(element)
        and element.local_name in ("details", "dialog")
        and element.get_attribute("open") is not None
    )


# :disabled and :enabled


def _first_legend_child(fieldset, cache):
    """The fieldset's first child element that is an HTML ``legend``.

    Memoized under ``("first-legend", id(fieldset))``, because every child
    whose ``D`` is computed asks for the same fieldset's legend, and without
    the memo a flat fieldset with many children rescans them once per child.
    """
    key = ("first-legend", id(fieldset))
    cached = cache.get(key)
    if cached is None:
        legend = None
        for child in fieldset.element_children():
            if child.local_name == "legend" and is_html(child):
                legend = child
                break
        cached = (legend, fieldset)
        cache[key] = cached
    return cached[0]


def _in_disabled_fieldset(child, parent, cache):
    """The parent side of the disabled-fieldset rule for one child.

    True when ``parent`` is an HTML fieldset with a ``disabled`` attribute and
    ``child`` is not its first ``legend`` element child.
    """
    if not (is_html(parent) and parent.local_name == "fieldset"):
        return False
    if parent.get_attribute("disabled") is None:
        return False
    return child is not _first_legend_child(parent, cache)


def fieldset_disabled(element, cache):
    """Whether ``element`` is inside a disabled fieldset's non-legend part.

    This is the ``D`` of the HTML Standard's "actually disabled" rules:
    ``D(C)`` is true when ``C``'s parent is inside a disabled fieldset, or is
    that fieldset itself and ``C`` is not its first ``legend`` element child.
    Memoized per element under ``("fieldset-disabled", id)``, computed without
    recursion: the walk up stops at the first memoized ancestor, a link whose
    clause is true, or the root, and fills the chain downward in one pass.
    """
    key = ("fieldset-disabled", id(element))
    cached = cache.get(key)
    if cached is not None:
        return cached[0]
    chain = [element]
    value = None
    parent = element.parent_element
    while parent is not None:
        if _in_disabled_fieldset(chain[-1], parent, cache):
            value = True
            break
        parent_cached = cache.get(("fieldset-disabled", id(parent)))
        if parent_cached is not None:
            value = parent_cached[0]
            break
        chain.append(parent)
        parent = parent.parent_element
    if value is None:
        value = False  # no parent element: D is false
    # Every clause between chain neighbours was false on the way up (or the
    # value is already True), so D is ``value`` for the whole chain.
    for node in chain:
        cache[("fieldset-disabled", id(node))] = (value, node)
    return value


def _select_is_disabled(select, cache):
    """Whether an HTML ``select`` element is a disabled control."""
    return select.get_attribute("disabled") is not None or fieldset_disabled(
        select, cache
    )


def _nearest_select(element, cache):
    """The nearest HTML ``select`` ancestor, or ``None`` when there is none.

    ``ns(E) = P`` when ``P``, E's parent element, is an HTML select, else
    ``ns(P)``, and ``None`` with no parent element. Memoized under
    ``("nearest-select", id(element))``, computed without recursion: the walk
    up stops at the first memoized ancestor or a select, then fills the chain
    downward in one pass. Without the memo, a deep chain under a select makes
    ``:disabled`` quadratic, because every element walks to the select.
    """
    key = ("nearest-select", id(element))
    cached = cache.get(key)
    if cached is not None:
        return cached[0]
    chain = [element]
    select = None
    node = element
    while True:
        parent = node.parent_element
        if parent is None:
            break
        if is_html(parent) and parent.local_name == "select":
            select = parent
            break
        parent_cached = cache.get(("nearest-select", id(parent)))
        if parent_cached is not None:
            select = parent_cached[0]
            break
        chain.append(parent)
        node = parent
    for node in chain:
        cache[("nearest-select", id(node))] = (select, node)
    return select


def _nearest_select_is_disabled(element, cache):
    """Whether the nearest ancestor ``select`` is disabled, or there is none."""
    select = _nearest_select(element, cache)
    return select is not None and _select_is_disabled(select, cache)


# The ancestors that stop the concept-option-disabled walk, from the HTML
# Standard's list: select, hr, datalist, option and optgroup ancestors all
# decide (or end) it.
_OPTION_BOUNDARY_NAMES = frozenset({"select", "hr", "datalist", "option", "optgroup"})


def _option_boundary(element, cache):
    """The first boundary ancestor of the concept-option-disabled walk.

    ``nb(E) = P`` when ``P``, E's parent element, is an HTML select, hr,
    datalist, option or optgroup, else ``nb(P)``, and ``None`` with no parent
    element. Memoized under ``("option-boundary", id(element))``, computed
    without recursion like ``_nearest_select``, so a deep chain of options
    stays linear.
    """
    key = ("option-boundary", id(element))
    cached = cache.get(key)
    if cached is not None:
        return cached[0]
    chain = [element]
    boundary = None
    node = element
    while True:
        parent = node.parent_element
        if parent is None:
            break
        if is_html(parent) and parent.local_name in _OPTION_BOUNDARY_NAMES:
            boundary = parent
            break
        parent_cached = cache.get(("option-boundary", id(parent)))
        if parent_cached is not None:
            boundary = parent_cached[0]
            break
        chain.append(parent)
        node = parent
    for node in chain:
        cache[("option-boundary", id(node))] = (boundary, node)
    return boundary


def _option_is_disabled(element, cache):
    """The concept-option-disabled steps: the option's own disability.

    The walk stops at the first ``select``, ``hr``, ``datalist``, ``option``
    or ``optgroup`` ancestor, and an ``optgroup`` boundary decides (a disabled
    ancestor select is a separate clause of "actually disabled", handled by
    the caller).
    """
    if element.get_attribute("disabled") is not None:
        return True
    boundary = _option_boundary(element, cache)
    return (
        boundary is not None
        and boundary.local_name == "optgroup"
        and boundary.get_attribute("disabled") is not None
    )


def is_actually_disabled(element, cache):
    """:disabled's default: the actually disabled elements of the HTML form rules.

    A ``button``, ``input``, ``select`` or ``textarea`` is disabled by its own
    ``disabled`` attribute or by a disabled fieldset ancestor; an ``optgroup``
    by its attribute or its nearest ancestor ``select``; an ``option`` by the
    concept-option-disabled steps or its nearest ancestor ``select``; a
    ``fieldset`` by its attribute or a disabled fieldset ancestor. Form-
    associated custom elements are out of scope.
    """
    if not is_html(element):
        return False
    name = element.local_name
    if name in ("button", "input", "select", "textarea"):
        return element.get_attribute("disabled") is not None or fieldset_disabled(
            element, cache
        )
    if name == "optgroup":
        return element.get_attribute(
            "disabled"
        ) is not None or _nearest_select_is_disabled(element, cache)
    if name == "option":
        return _option_is_disabled(element, cache) or _nearest_select_is_disabled(
            element, cache
        )
    if name == "fieldset":
        return element.get_attribute("disabled") is not None or fieldset_disabled(
            element, cache
        )
    return False


def is_enabled(element, cache):
    """:enabled's default: a listed form control that is not actually disabled."""
    return (
        is_html(element)
        and element.local_name in _FORM_CONTROL_NAMES
        and not is_actually_disabled(element, cache)
    )


# :checked and :default


def is_checked(element):
    """:checked's default: live state, else the attributes.

    A checkbox or radio ``input`` that is checked and an ``option`` that is
    selected match. Without live state (``control_checked``) that is the
    ``checked``/``selected`` attribute; the selectedness rules that pick a
    single select's first option, or the last of several selected ones, apply
    only once a host has set state.
    """
    if not is_html(element):
        return False
    if element.local_name == "input":
        return input_type(element) in _CHECKED_TYPES and _checked_of(element, "checked")
    if element.local_name == "option":
        return _checked_of(element, "selected")
    return False


def is_default(element):
    """:default's default, from attributes.

    An ``input`` to which ``checked`` applies with a ``checked`` attribute, or
    an ``option`` with a ``selected`` attribute. Default submit buttons need a
    form owner, which is a later step, so they match only through the hook.
    """
    if not is_html(element):
        return False
    if element.local_name == "input":
        return (
            input_type(element) in _CHECKED_TYPES
            and element.get_attribute("checked") is not None
        )
    if element.local_name == "option":
        return element.get_attribute("selected") is not None
    return False


# :required and :optional


def is_required(element):
    """:required's default: the attribute, where it applies."""
    if not is_html(element):
        return False
    if element.local_name == "input":
        return (
            input_type(element) in _REQUIRED_TYPES
            and element.get_attribute("required") is not None
        )
    if element.local_name in ("select", "textarea"):
        return element.get_attribute("required") is not None
    return False


def is_optional(element):
    """:optional's default: no ``required`` attribute, where it applies.

    An ``input`` type to which ``required`` does not apply (``type=submit`` for
    example) matches neither :required nor :optional.
    """
    if not is_html(element):
        return False
    if element.local_name == "input":
        return (
            input_type(element) in _REQUIRED_TYPES
            and element.get_attribute("required") is None
        )
    if element.local_name in ("select", "textarea"):
        return element.get_attribute("required") is None
    return False


# :read-write and :read-only


def is_read_write(element, cache):
    """:read-write's default: mutable text controls and editable elements.

    An ``input`` to which ``readonly`` applies, with no ``readonly`` attribute
    and not actually disabled; a ``textarea`` the same; any other HTML element
    that is an editing host or editable. Foreign elements match neither
    :read-write nor :read-only.
    """
    if not is_html(element):
        return False
    name = element.local_name
    if name == "input":
        return (
            input_type(element) in _READONLY_TYPES
            and element.get_attribute("readonly") is None
            and not is_actually_disabled(element, cache)
        )
    if name == "textarea":
        return element.get_attribute("readonly") is None and not is_actually_disabled(
            element, cache
        )
    return is_editable(element, cache)


def is_read_only(element, cache):
    """:read-only's default: every HTML element that is not :read-write."""
    return is_html(element) and not is_read_write(element, cache)


def _contenteditable_state(element):
    """The ``contenteditable`` state: true, false, plaintext-only or inherit.

    The keywords are ASCII case-insensitive; the empty value is the true
    state; a missing or unknown value inherits.
    """
    value = element.get_attribute("contenteditable")
    if value is None:
        return "inherit"
    value = _ascii_lower(value)
    if value == "":
        return "true"
    if value in ("true", "plaintext-only", "false"):
        return value
    return "inherit"


def is_editable(element, cache):
    """Whether the element is an editing host or editable.

    An element with ``contenteditable`` in the true or plaintext-only state is
    an editing host; false is not editable; inherit takes the parent element's
    state, and is false with no parent element. Design mode is out of scope.
    Memoized per element under ``("editable", id)`` like the disabled-fieldset
    rule: every element on the walked chain is in the inherit state, so one
    value fills the whole chain.
    """
    key = ("editable", id(element))
    cached = cache.get(key)
    if cached is not None:
        return cached[0]
    chain = [element]
    while True:
        state = _contenteditable_state(chain[-1])
        if state in ("true", "plaintext-only"):
            value = True
            break
        if state == "false":
            value = False
            break
        parent = chain[-1].parent_element
        if parent is None:
            value = False
            break
        parent_cached = cache.get(("editable", id(parent)))
        if parent_cached is not None:
            value = parent_cached[0]
            break
        chain.append(parent)
    for node in chain:
        cache[("editable", id(node))] = (value, node)
    return value


# :placeholder-shown


def is_placeholder_shown(element):
    """:placeholder-shown's default: a placeholder attribute and no value.

    An ``input`` to which ``placeholder`` applies, with a ``placeholder``
    attribute and a missing or empty ``value`` attribute; a ``textarea`` with a
    ``placeholder`` attribute whose text content is empty, read through the
    optional ``text_content`` property (missing means not shown). Value
    sanitization is not modeled, so a ``type=number`` input whose ``value``
    does not sanitize to the empty string does not show its placeholder.
    """
    if not is_html(element):
        return False
    if element.local_name == "input":
        return (
            input_type(element) in _PLACEHOLDER_TYPES
            and element.get_attribute("placeholder") is not None
            and not (_value_of(element) or "")
        )
    if element.local_name == "textarea":
        if element.get_attribute("placeholder") is None:
            return False
        return _textarea_value(element) == ""
    return False


# :indeterminate


def _root_of(element, cache):
    """The tree root above ``element``, remembered along the walked chain."""
    chain = []
    node = element
    while True:
        entry = cache.get(("root-of", id(node)))
        if entry is not None:
            root = entry[0]
            break
        chain.append(node)
        parent = node.parent_element
        if parent is None:
            root = node
            break
        node = parent
    for node in chain:
        cache[("root-of", id(node))] = (root, node)
    return root


def _collect_radios(root, cache):
    """Decide every radio button under ``root`` at once, in one walk.

    A group is the radio buttons with one non-empty name and one form owner:
    the form the ``form`` attribute names by id, or else the nearest ``form``
    ancestor. A button without a name (or with an empty name) belongs to no
    group for constraint validation, and forms a 1-element group for
    ``:indeterminate``.
    """
    radios = []
    forms = {}
    seen_ids = set()
    stack = [(root, None)]
    while stack:
        element, form = stack.pop()
        if is_html(element):
            identifier = element.get_attribute("id")
            if identifier and identifier not in seen_ids:
                seen_ids.add(identifier)
                if element.local_name == "form":
                    forms[identifier] = element
            if element.local_name == "form":
                form = element
            elif element.local_name == "input" and input_type(element) == "radio":
                radios.append((element, form))
        stack.extend(
            (child, form) for child in reversed(list(element.element_children()))
        )
    keys = []
    checked = set()
    required_groups = set()
    for radio, form in radios:
        reference = radio.get_attribute("form")
        if reference is not None:
            form = forms.get(reference)
        name = radio.get_attribute("name")
        key = (id(form), name) if name else (id(radio), None)
        keys.append((key, bool(name)))
        hook = getattr(radio, "pseudo_class_state", None)
        answer = hook("checked") if hook is not None else None
        if is_checked(radio) if answer is None else answer:
            checked.add(key)
        if name and radio.get_attribute("required") is not None:
            required_groups.add(key)
    for (radio, _), (key, has_name) in zip(radios, keys, strict=True):
        cache[("radio", id(radio))] = (key not in checked, radio)
        cache[("radio-missing", id(radio))] = (
            has_name and key in required_groups and key not in checked,
            radio,
        )


def is_indeterminate(element, cache):
    """:indeterminate's default.

    A ``progress`` without ``value``, and a radio button in a group with
    nothing checked. A checkbox's indeterminateness exists only in script, so
    only the hook knows it.
    """
    if element.local_name == "progress":
        return element.get_attribute("value") is None
    if element.local_name != "input" or input_type(element) != "radio":
        return False
    key = ("radio", id(element))
    if key not in cache:
        _collect_radios(_root_of(element, cache), cache)
    return cache[key][0]


# :valid, :invalid, :in-range, :out-of-range, :user-valid, :user-invalid

_ASCII_WHITESPACE = " \t\n\f\r"
# HTML email ABNF (local part and domain labels) as character sets for O(N) checks.
_EMAIL_LOCAL_CHARS = (
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.!#$%&'*+/=?^_`{|}~-"
)
_EMAIL_DOMAIN_ALNUM = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
)
_EMAIL_DOMAIN_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-."
_URL_SCHEME_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+.-"
_SPECIAL_AUTHORITY_SCHEMES = frozenset({"http", "https", "ws", "wss", "ftp"})
_MAX_DATE_MS = 8_640_000_000_000_000
_MAX_MONTH_NUMBER = month_to_number(275760, 9)
_RANGE_INPUT_TYPES = frozenset(
    {"number", "range", "date", "month", "week", "time", "datetime-local"}
)
_BARRED_INPUT_TYPES = frozenset({"hidden", "reset", "button", "image"})
_CONTROL_TAG_NAMES = frozenset({"button", "input", "select", "textarea"})


def _in_datalist(element, cache):
    """Whether ``element`` has an HTML ``datalist`` ancestor (memoized)."""
    key = ("in-datalist", id(element))
    cached = cache.get(key)
    if cached is not None:
        return cached[0]
    chain = [element]
    value = False
    node = element.parent_element
    while node is not None:
        if is_html(node) and node.local_name == "datalist":
            value = True
            break
        node_cached = cache.get(("in-datalist", id(node)))
        if node_cached is not None:
            value = node_cached[0]
            break
        chain.append(node)
        node = node.parent_element
    for item in chain:
        cache[("in-datalist", id(item))] = (value, item)
    return value


def _is_barred(element, cache):
    """Whether an HTML element is barred from constraint validation."""
    if not is_html(element):
        return True
    name = element.local_name
    if name not in _CONTROL_TAG_NAMES:
        return True
    if is_actually_disabled(element, cache) or _in_datalist(element, cache):
        return True
    if name == "button":
        kind = element.get_attribute("type")
        return kind is not None and _ascii_lower(kind) in ("reset", "button")
    if name == "input":
        if input_type(element) in _BARRED_INPUT_TYPES:
            return True
        return element.get_attribute("readonly") is not None
    if name == "textarea":
        return element.get_attribute("readonly") is not None
    return False


def _strip_newlines(value: str) -> str:
    return value.replace("\r", "").replace("\n", "")


def _is_valid_email(addr: str) -> bool:
    local, sep, domain = addr.partition("@")
    if not sep or not local or not domain or "@" in domain:
        return False
    if local.strip(_EMAIL_LOCAL_CHARS) or domain.strip(_EMAIL_DOMAIN_CHARS):
        return False
    for label in domain.split("."):
        if not 1 <= len(label) <= 63:
            return False
        if label[0] not in _EMAIL_DOMAIN_ALNUM or label[-1] not in _EMAIL_DOMAIN_ALNUM:
            return False
    return True


def _is_valid_absolute_url(value: str) -> bool:
    colon = value.find(":")
    if colon <= 0:
        return False
    scheme = value[:colon]
    first = scheme[0]
    if not (first.isascii() and first.isalpha()):
        return False
    if scheme[1:].strip(_URL_SCHEME_CHARS):
        return False
    scheme_lower = _ascii_lower(scheme)
    rest = value[colon + 1 :]
    if scheme_lower in _SPECIAL_AUTHORITY_SCHEMES:
        after = rest.lstrip("/")
        if not after:
            return False
        end = len(after)
        for sep in ("/", "?", "#"):
            idx = after.find(sep)
            if idx != -1 and idx < end:
                end = idx
        authority = after[:end]
        if not authority:
            return False
        _, _, hostport = authority.rpartition("@")
        if not hostport:
            return False
        if hostport[0] == "[":
            close = hostport.find("]")
            if close <= 1:
                return False
            try:
                ipaddress.IPv6Address(hostport[1:close])
            except ValueError:
                return False
            tail = hostport[close + 1 :]
            if tail:
                if tail[0] != ":":
                    return False
                port = tail[1:]
                if port and not _is_valid_port(port):
                    return False
        else:
            if "[" in hostport or "]" in hostport:
                return False
            host, has_colon, port = hostport.partition(":")
            if not host:
                return False
            if has_colon and port and not _is_valid_port(port):
                return False
        return True
    if rest.startswith("//"):
        after = rest[2:]
        end = len(after)
        for sep in ("/", "?", "#"):
            idx = after.find(sep)
            if idx != -1 and idx < end:
                end = idx
        authority = after[:end]
        _, _, hostport = authority.rpartition("@")
        if hostport.startswith("["):
            close = hostport.find("]")
            if close <= 1:
                return False
            try:
                ipaddress.IPv6Address(hostport[1:close])
            except ValueError:
                return False
            tail = hostport[close + 1 :]
            if tail:
                if tail[0] != ":":
                    return False
                port = tail[1:]
                if port and not _is_valid_port(port):
                    return False
        elif "[" in hostport or "]" in hostport:
            return False
        elif ":" in hostport:
            _, _, port = hostport.partition(":")
            if port and not _is_valid_port(port):
                return False
    return True


def _is_valid_port(port: str) -> bool:
    if not (port.isascii() and port.isdigit()):
        return False
    stripped = port.lstrip("0")
    return len(stripped) <= 5 and int(stripped or "0") <= 65535


def _parse_date_ms(raw: str) -> float | None:
    parsed = parse_date(raw)
    if parsed is None:
        return None
    ms = date_to_ms(*parsed)
    return float(ms) if abs(ms) <= _MAX_DATE_MS else None


def _parse_month_num(raw: str) -> float | None:
    parsed = parse_month(raw)
    if parsed is None:
        return None
    num = month_to_number(*parsed)
    return float(num) if num <= _MAX_MONTH_NUMBER else None


def _parse_week_ms(raw: str) -> float | None:
    parsed = parse_week(raw)
    if parsed is None:
        return None
    ms = week_to_ms(*parsed)
    return float(ms) if abs(ms) <= _MAX_DATE_MS else None


def _parse_time_ms(raw: str) -> float | None:
    parsed = parse_time(raw)
    if parsed is None:
        return None
    return time_to_ms(*parsed)


def _parse_local_datetime_ms(raw: str) -> float | None:
    parsed = parse_local_datetime(raw)
    if parsed is None:
        return None
    ms = local_datetime_to_ms(*parsed)
    return float(ms) if abs(ms) <= _MAX_DATE_MS else None


def _parse_number_valid(raw: str) -> float | None:
    if not is_valid_floating_point(raw):
        return None
    return parse_floating_point(raw)


_TEMPORAL_SPEC = {
    "date": (_parse_date_ms, 1.0, 86_400_000.0, 0.0, False),
    "month": (_parse_month_num, 1.0, 1.0, 0.0, False),
    "week": (_parse_week_ms, 1.0, 604_800_000.0, -259_200_000.0, False),
    "time": (_parse_time_ms, 60.0, 1000.0, 0.0, True),
    "datetime-local": (_parse_local_datetime_ms, 60.0, 1000.0, 0.0, False),
}


def _collapse_ascii_whitespace(text: str) -> str:
    out = text
    for ch in "\t\n\f\r":
        out = out.replace(ch, " ")
    return " ".join(part for part in out.split(" ") if part)


def _option_value(option) -> str:
    val = option.get_attribute("value")
    if val is not None:
        return val
    text = getattr(option, "text_content", None) or ""
    return _collapse_ascii_whitespace(text)


def _select_missing(select) -> bool:
    """Whether a ``required`` ``<select>`` suffers from being missing."""
    if select.get_attribute("required") is None:
        return False
    multiple = select.get_attribute("multiple") is not None
    raw_size = select.get_attribute("size")
    size = 0 if raw_size is None else (parse_non_negative_integer(raw_size) or 0)
    display_one = not multiple and size <= 1

    options = []
    for child in select.element_children():
        if not is_html(child):
            continue
        if child.local_name == "option":
            options.append((child, False, False))
        elif child.local_name == "optgroup":
            group_disabled = child.get_attribute("disabled") is not None
            for sub in child.element_children():
                if is_html(sub) and sub.local_name == "option":
                    options.append((sub, True, group_disabled))

    if not options:
        return True

    first_opt, first_in_group, _ = options[0]
    placeholder = (
        first_opt
        if display_one and not first_in_group and _option_value(first_opt) == ""
        else None
    )

    if multiple:
        selected = [opt for opt, _, _ in options if _checked_of(opt, "selected")]
        if not selected:
            return True
        return len(selected) == 1 and selected[0] is placeholder

    chosen = None
    for opt, _, _ in reversed(options):
        if _checked_of(opt, "selected"):
            chosen = opt
            break
    if chosen is None and display_one:
        for opt, _, group_disabled in options:
            if not group_disabled and opt.get_attribute("disabled") is None:
                chosen = opt
                break
    return chosen is None or chosen is placeholder


def _evaluate_control(element, cache) -> tuple[bool, bool, bool, bool]:
    """Compute ``(candidate, valid, has_range, out_of_range)`` for one control."""
    if _is_barred(element, cache):
        return (False, False, False, False)
    tag = element.local_name
    if tag == "button":
        return (True, True, False, False)
    if tag == "textarea":
        text = _textarea_value(element) or ""
        missing = element.get_attribute("required") is not None and text == ""
        return (True, not missing, False, False)
    if tag == "select":
        return (True, not _select_missing(element), False, False)

    kind = input_type(element)
    if kind == "submit" or kind == "color":
        return (True, True, False, False)
    if kind == "file":
        return (True, element.get_attribute("required") is None, False, False)
    if kind == "checkbox":
        if element.get_attribute("required") is None:
            return (True, True, False, False)
        hook = getattr(element, "pseudo_class_state", None)
        checked = hook("checked") if hook is not None else None
        if checked is None:
            checked = _checked_of(element, "checked")
        return (True, bool(checked), False, False)
    if kind == "radio":
        key = ("radio-missing", id(element))
        if key not in cache:
            _collect_radios(_root_of(element, cache), cache)
        return (True, not cache[key][0], False, False)
    if kind in ("text", "search", "tel", "password"):
        if element.get_attribute("required") is None:
            return (True, True, False, False)
        val = _strip_newlines(_value_of(element) or "")
        return (True, val != "", False, False)
    if kind == "url":
        val = _strip_newlines(_value_of(element) or "").strip(_ASCII_WHITESPACE)
        if not val:
            return (True, element.get_attribute("required") is None, False, False)
        return (True, _is_valid_absolute_url(val), False, False)
    if kind == "email":
        raw = _value_of(element) or ""
        if element.get_attribute("multiple") is not None:
            parts = [part.strip(_ASCII_WHITESPACE) for part in raw.split(",")]
            val = ",".join(parts)
            if not val:
                return (True, element.get_attribute("required") is None, False, False)
            return (True, all(_is_valid_email(part) for part in parts), False, False)
        val = _strip_newlines(raw).strip(_ASCII_WHITESPACE)
        if not val:
            return (True, element.get_attribute("required") is None, False, False)
        return (True, _is_valid_email(val), False, False)
    if kind == "range":
        # type=range always clamps and snaps to step, so it is always valid
        # and always in-range when not barred.
        return (True, True, True, False)

    # number and the five temporal types
    if kind == "number":
        raw_val = _value_of(element)
        val = None if raw_val is None else _parse_number_valid(raw_val)
        raw_min = element.get_attribute("min")
        raw_max = element.get_attribute("max")
        minimum = None if raw_min is None else parse_floating_point(raw_min)
        maximum = None if raw_max is None else parse_floating_point(raw_max)
        step = parse_step(element.get_attribute("step"), 1.0, 1.0)
        base = minimum if minimum is not None else (val if val is not None else 0.0)
        periodic = False
    else:
        parse_fn, default_step, scale, default_base, periodic = _TEMPORAL_SPEC[kind]
        raw_val = _value_of(element)
        val = None if raw_val is None else parse_fn(raw_val)
        raw_min = element.get_attribute("min")
        raw_max = element.get_attribute("max")
        minimum = None if raw_min is None else parse_fn(raw_min)
        maximum = None if raw_max is None else parse_fn(raw_max)
        step = parse_step(element.get_attribute("step"), default_step, scale)
        base = (
            minimum
            if minimum is not None
            else (val if val is not None else default_base)
        )

    has_range = minimum is not None or maximum is not None
    if val is None:
        missing = element.get_attribute("required") is not None
        # Chrome 158 (Blink) matches :in-range on number and temporal
        # candidates whenever the sanitized value is empty, even without
        # usable min/max or when :invalid due to required/step; valid
        # non-empty values below still require a usable min or max.
        return (True, not missing, True, False)

    reversed_range = (
        periodic and minimum is not None and maximum is not None and maximum < minimum
    )
    if reversed_range:
        out_of_range = maximum < val < minimum
    else:
        out_of_range = (minimum is not None and val < minimum) or (
            maximum is not None and val > maximum
        )
    step_bad = has_step_mismatch(val, base, step)
    return (True, not (out_of_range or step_bad), has_range, out_of_range)


def _control_state(element, cache) -> tuple[bool, bool, bool, bool]:
    key = ("validity", id(element))
    cached = cache.get(key)
    if cached is None:
        state = _evaluate_control(element, cache)
        cache[key] = (state, element)
        return state
    return cached[0]


def _effective_control_validity(element, cache) -> tuple[bool, bool]:
    """``(is_candidate, is_valid)`` honoring any ``pseudo_class_state`` hook."""
    hook = getattr(element, "pseudo_class_state", None)
    if hook is not None:
        inv = hook("invalid")
        val = hook("valid")
        if inv is True:
            return True, False
        if val is True:
            return True, True
        if inv is False and val is False:
            return False, False
        if val is False:
            return (False, False) if _is_barred(element, cache) else (True, False)
        if inv is False:
            return (False, False) if _is_barred(element, cache) else (True, True)
    candidate, valid, _, _ = _control_state(element, cache)
    return candidate, valid


def _collect_form_validity(root, cache):
    """Compute validity of every ``form`` and ``fieldset`` under ``root`` in O(N)."""
    forms = {}
    seen_ids = set()
    all_forms = []
    all_fieldsets = []
    fieldset_parent_map = {}
    controls = []

    stack = [(root, None, None)]
    while stack:
        element, nearest_form, nearest_fieldset = stack.pop()
        if is_html(element):
            identifier = element.get_attribute("id")
            if identifier and identifier not in seen_ids:
                seen_ids.add(identifier)
                if element.local_name == "form":
                    forms[identifier] = element
            tag = element.local_name
            if tag == "form":
                all_forms.append(element)
                nearest_form = element
            elif tag == "fieldset":
                all_fieldsets.append(element)
                fieldset_parent_map[id(element)] = nearest_fieldset
                nearest_fieldset = element
            elif tag in _CONTROL_TAG_NAMES:
                controls.append((element, nearest_form, nearest_fieldset))
        stack.extend(
            (child, nearest_form, nearest_fieldset)
            for child in reversed(list(element.element_children()))
        )

    form_invalid = {id(f): False for f in all_forms}
    fieldset_invalid = {id(fs): False for fs in all_fieldsets}

    for control, nearest_form, nearest_fieldset in controls:
        candidate, valid = _effective_control_validity(control, cache)
        if not candidate or valid:
            continue
        ref = control.get_attribute("form")
        owner = forms.get(ref) if ref is not None else nearest_form
        if owner is not None and id(owner) in form_invalid:
            form_invalid[id(owner)] = True
        fs = nearest_fieldset
        while fs is not None and not fieldset_invalid[id(fs)]:
            fieldset_invalid[id(fs)] = True
            fs = fieldset_parent_map[id(fs)]

    for f in all_forms:
        cache[("form-invalid", id(f))] = (form_invalid[id(f)], f)
    for fs in all_fieldsets:
        cache[("fieldset-invalid", id(fs))] = (fieldset_invalid[id(fs)], fs)


def is_valid(element, cache) -> bool:
    """:valid's default: valid candidate, or form/fieldset with no invalid controls."""
    tag = element.local_name
    if tag == "form":
        key = ("form-invalid", id(element))
        if key not in cache:
            _collect_form_validity(_root_of(element, cache), cache)
        return not cache[key][0]
    if tag == "fieldset":
        key = ("fieldset-invalid", id(element))
        if key not in cache:
            _collect_form_validity(_root_of(element, cache), cache)
        return not cache[key][0]
    if tag in _CONTROL_TAG_NAMES:
        candidate, valid, _, _ = _control_state(element, cache)
        return candidate and valid
    return False


def is_invalid(element, cache) -> bool:
    """:invalid's default: invalid candidate, or form/fieldset with an invalid control."""
    tag = element.local_name
    if tag == "form":
        key = ("form-invalid", id(element))
        if key not in cache:
            _collect_form_validity(_root_of(element, cache), cache)
        return cache[key][0]
    if tag == "fieldset":
        key = ("fieldset-invalid", id(element))
        if key not in cache:
            _collect_form_validity(_root_of(element, cache), cache)
        return cache[key][0]
    if tag in _CONTROL_TAG_NAMES:
        candidate, valid, _, _ = _control_state(element, cache)
        return candidate and not valid
    return False


def is_in_range(element, cache) -> bool:
    """:in-range's default: candidate within range, or empty number/temporal (Chrome 158)."""
    if element.local_name != "input":
        return False
    if input_type(element) not in _RANGE_INPUT_TYPES:
        return False
    candidate, _, has_range, out_of_range = _control_state(element, cache)
    return candidate and has_range and not out_of_range


def is_out_of_range(element, cache) -> bool:
    """:out-of-range's default: range-limited candidate under- or overflowing."""
    if element.local_name != "input":
        return False
    if input_type(element) not in _RANGE_INPUT_TYPES:
        return False
    candidate, _, has_range, out_of_range = _control_state(element, cache)
    return candidate and has_range and out_of_range


# The dispatch used by the selector engine.


def form_state(name, element, cache):
    """The tree-derived default for one form pseudo-class.

    The caller has already asked the element's hook and got ``None``. Foreign
    elements match none of these, so the answer is false without one.
    """
    if not is_html(element):
        return False
    match name:
        case "disabled":
            return is_actually_disabled(element, cache)
        case "enabled":
            return is_enabled(element, cache)
        case "checked":
            return is_checked(element)
        case "default":
            return is_default(element)
        case "required":
            return is_required(element)
        case "optional":
            return is_optional(element)
        case "read-write":
            return is_read_write(element, cache)
        case "read-only":
            return is_read_only(element, cache)
        case "placeholder-shown":
            return is_placeholder_shown(element)
        case "indeterminate":
            return is_indeterminate(element, cache)
        case "valid":
            return is_valid(element, cache)
        case "invalid":
            return is_invalid(element, cache)
        case "in-range":
            return is_in_range(element, cache)
        case "out-of-range":
            return is_out_of_range(element, cache)
        case "user-valid" | "user-invalid":
            return False
    raise AssertionError(f"unknown form pseudo-class {name!r}")
