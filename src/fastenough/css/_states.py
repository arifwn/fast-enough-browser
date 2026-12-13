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

Approximations, documented per function: there is no value model, so
``:checked`` reads the ``checked``/``selected`` attributes instead of
checkedness and selectedness; there is no form owner, so default buttons match
only through the hook; value sanitization is not modeled, so a ``type=number``
input with a non-numeric ``value`` does not show its placeholder.
"""

from __future__ import annotations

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
    """:checked's default, from attributes: an approximation.

    The spec matches checkedness and selectedness, which need a value model.
    Without one, a checkbox or radio ``input`` with a ``checked`` attribute and
    an ``option`` with a ``selected`` attribute match. The selectedness rules
    that pick a single select's first option, or the last of several selected
    ones, are a later step; a host that models values answers through the hook.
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
            and not (element.get_attribute("value") or "")
        )
    if element.local_name == "textarea":
        if element.get_attribute("placeholder") is None:
            return False
        text = getattr(element, "text_content", None)
        return text == ""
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
    ancestor. A button without a name is a group of its own.
    """
    radios = []
    forms = {}
    stack = [(root, None)]
    while stack:
        element, form = stack.pop()
        if is_html(element):
            if element.local_name == "form":
                form = element
                identifier = element.get_attribute("id")
                if identifier:
                    forms.setdefault(identifier, element)
            elif element.local_name == "input" and input_type(element) == "radio":
                radios.append((element, form))
        stack.extend(
            (child, form) for child in reversed(list(element.element_children()))
        )
    keys = []
    checked = set()
    for radio, form in radios:
        reference = radio.get_attribute("form")
        if reference is not None:
            form = forms.get(reference)
        name = radio.get_attribute("name")
        key = (id(form), name) if name else (id(radio), None)
        keys.append(key)
        hook = getattr(radio, "pseudo_class_state", None)
        answer = hook("checked") if hook is not None else None
        if is_checked(radio) if answer is None else answer:
            checked.add(key)
    for (radio, _), key in zip(radios, keys, strict=True):
        cache[("radio", id(radio))] = (key not in checked, radio)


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
    raise AssertionError(f"unknown form pseudo-class {name!r}")
