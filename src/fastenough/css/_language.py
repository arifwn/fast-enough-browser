"""An element's language and directionality, behind ``:lang()`` and ``:dir()``.

Both are inherited down the tree, so both are remembered per element in the
selector memo dict, under keys that start with a string: a walk goes up only
until it meets a remembered element and then fills the chain, so a deep tree
is walked once and nothing recurses.

``dir="auto"`` reads the text of a subtree. It skips every descendant that has
a direction of its own (a valid ``dir``, or ``bdi``), so the text of two
``auto`` elements never overlaps and all the walks of one tree together visit
each node at most once. The text comes from the optional
``text_and_element_children()`` member (see ``css.protocols``), which gives an
element's text and element children in order. A tree without it is
approximated: an element's own text is read through ``text_content`` only
when it has no element children, so text beside child elements is not seen.
"""

from __future__ import annotations

import unicodedata

from ._states import element_namespace, input_type, is_html

# ``input`` types whose ``dir="auto"`` direction comes from their value.
_VALUE_DIRECTION_TYPES = frozenset(
    {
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
    }
)
# Elements whose text never gives an ancestor its direction.
_SKIPPED_FOR_DIRECTION = frozenset({"bdi", "script", "style", "textarea"})
_DIR_STATES = frozenset({"ltr", "rtl", "auto"})


def _ascii_lower(text):
    return "".join(char.lower() if char.isascii() else char for char in text)


# Language


def _own_language(element):
    """The language the element's own attributes state, or ``None``.

    ``xml:lang`` counts on foreign elements, where the parser puts it in the
    XML namespace; on an HTML element it is an ordinary attribute that HTML
    ignores, as Chrome does.
    """
    if not is_html(element):
        value = element.get_attribute("xml:lang")
        if value is not None:
            return value
    return element.get_attribute("lang")


def _pragma_language(root, cache):
    """The pragma-set default language of the tree under ``root``.

    HTML sets it when a ``meta`` element with ``http-equiv`` in the
    content-language state is inserted, so the last such element wins. A
    value with a comma is ignored.
    """
    key = ("pragma-language", id(root))
    entry = cache.get(key)
    if entry is None:
        language = ""
        stack = [root]
        while stack:
            element = stack.pop()
            if element.local_name == "meta" and is_html(element):
                equiv = element.get_attribute("http-equiv")
                content = element.get_attribute("content")
                if (
                    equiv is not None
                    and _ascii_lower(equiv) == "content-language"
                    and content is not None
                    and "," not in content
                ):
                    words = content.replace("\t", " ").replace("\n", " ")
                    words = words.replace("\r", " ").replace("\f", " ").split(" ")
                    language = next((word for word in words if word), language)
            stack.extend(reversed(list(element.element_children())))
        entry = cache[key] = (language, root)
    return entry[0]


def element_language(element, cache):
    """The element's language tag, ``""`` when it is unknown."""
    chain = []
    node = element
    while True:
        entry = cache.get(("lang", id(node)))
        if entry is not None:
            language = entry[0]
            break
        chain.append(node)
        language = _own_language(node)
        if language is not None:
            break
        parent = node.parent_element
        if parent is None:
            language = _pragma_language(node, cache)
            break
        node = parent
    for node in chain:
        cache[("lang", id(node))] = (language, node)
    return language


def _range_matches(language_range, tag):
    """RFC 4647 §3.3.2 extended filtering; both are already lowercased."""
    if language_range == "" or tag == "":
        return language_range == tag
    wanted = language_range.split("-")
    have = tag.split("-")
    if wanted[0] not in ("*", have[0]):
        return False
    position = 1
    for subtag in wanted[1:]:
        if subtag == "*":
            continue
        while True:
            if position >= len(have):
                return False
            if have[position] == subtag:
                position += 1
                break
            if len(have[position]) == 1:
                return False
            position += 1
    return True


def matches_language(element, ranges, cache):
    """Whether the element's language matches one of ``:lang()``'s ranges."""
    tag = _ascii_lower(element_language(element, cache))
    return any(_range_matches(_ascii_lower(text), tag) for text, _ in ranges)


# Directionality


def _dir_state(element):
    """The ``dir`` attribute's state on an HTML element, or ``None``."""
    value = element.get_attribute("dir")
    if value is None:
        return None
    value = _ascii_lower(value)
    return value if value in _DIR_STATES else None


def _first_strong(text):
    """``"ltr"`` or ``"rtl"`` from the first strong character, or ``None``."""
    for char in text:
        kind = unicodedata.bidirectional(char)
        if kind == "L":
            return "ltr"
        if kind in ("R", "AL"):
            return "rtl"
    return None


def _content(element):
    """The element's text and element children, in order."""
    member = getattr(element, "text_and_element_children", None)
    if member is not None:
        return member()
    children = list(element.element_children())
    if children:
        return children
    text = getattr(element, "text_content", None)
    return [text] if text else []


def _contained_direction(element):
    stack = [iter(_content(element))]
    while stack:
        item = next(stack[-1], None)
        if item is None:
            stack.pop()
        elif isinstance(item, str):
            direction = _first_strong(item)
            if direction is not None:
                return direction
        elif not (
            (is_html(item) and item.local_name in _SKIPPED_FOR_DIRECTION)
            or _dir_state(item) is not None
        ):
            stack.append(iter(_content(item)))
    return None


def _auto_direction(element):
    if element.local_name == "textarea" or (
        element.local_name == "input" and input_type(element) in _VALUE_DIRECTION_TYPES
    ):
        if element.local_name == "input":
            value = element.get_attribute("value") or ""
        else:
            value = getattr(element, "text_content", None) or ""
        return _first_strong(value) or "ltr"
    return _contained_direction(element) or "ltr"


def _own_direction(element):
    """The direction the element does not take from its parent, or ``None``.

    Foreign elements have no ``dir`` attribute and inherit.
    """
    if element_namespace(element) != "http://www.w3.org/1999/xhtml":
        return None
    state = _dir_state(element)
    if state in ("ltr", "rtl"):
        return state
    if state == "auto" or element.local_name == "bdi":
        return _auto_direction(element)
    if element.local_name == "input" and input_type(element) == "tel":
        return "ltr"
    return None


def directionality(element, cache):
    """HTML's directionality of an element: ``"ltr"`` or ``"rtl"``."""
    chain = []
    node = element
    direction = None
    while node is not None:
        entry = cache.get(("dir", id(node)))
        if entry is not None:
            direction = entry[0]
            break
        chain.append(node)
        direction = _own_direction(node)
        if direction is not None:
            break
        node = node.parent_element
    if direction is None:
        direction = "ltr"
    for node in chain:
        cache[("dir", id(node))] = (direction, node)
    return direction
