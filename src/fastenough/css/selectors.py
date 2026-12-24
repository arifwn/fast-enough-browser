"""CSS selector parsing and matching.

Supported: type and universal selectors, ``#id``, ``.class``, attribute selectors
(``[a]``, ``=``, ``~=``, ``|=``, ``^=``, ``$=``, ``*=``, with the ``i``/``s`` flags),
the descendant, child (``>``), next-sibling (``+``) and subsequent-sibling (``~``)
combinators, selector lists, and the pseudo-classes ``:root``, ``:scope``,
``:empty``, ``:first-child``, ``:last-child``, ``:only-child``,
``:first-of-type``, ``:last-of-type``, ``:only-of-type``, ``:nth-child()``,
``:nth-last-child()``, ``:nth-of-type()``, ``:nth-last-of-type()``,
``:nth-child(An+B of S)`` and ``:nth-last-child(An+B of S)``, ``:not()``,
``:is()``, ``:where()``, ``:has()``, ``:link``,
``:any-link`` (HTML ``a`` and ``area`` elements with an ``href`` attribute),
``:visited`` (never matches, because there is no history), ``:heading`` /
``:heading(...)``, the interaction pseudo-classes ``:hover``, ``:active``,
``:focus``, ``:focus-visible``, ``:focus-within``, ``:target``,
``:popover-open``, ``:modal``, ``:fullscreen``, ``:autofill`` (and its alias
``:-webkit-autofill``), the derived ``:defined``, ``:open``, and the form
pseudo-classes ``:enabled``, ``:disabled``, ``:checked``, ``:default``,
``:required``, ``:optional``, ``:read-write``, ``:read-only`` and
``:placeholder-shown``.

Logical pseudo-classes (``:is()``, ``:where()`` and ``:not()``) may nest, but
only up to :data:`MAX_NESTING_DEPTH` levels, and the ``of S`` list of
``:nth-child()`` and the argument of ``:has()`` count one level like them. A
deeper selector raises ``SelectorError``, so the selector parser's recursion
stays bounded and a hostile stylesheet cannot crash it. This is an
implementation limit, like the ones browsers have; it is far past any
real-world selector.

The argument of ``:is()`` and ``:where()`` is a ``<forgiving-selector-list>``
(Selectors 4 §16.1): each item, the text up to the next top-level ``,`` or the
closing ``)``, is parsed on its own, and one that fails to parse, or that does
not end exactly at that boundary, is dropped. ``:is(.a, :bogus)`` therefore
matches like ``.a``, and a list whose every item was dropped, or that was
written empty, is valid, matches nothing and has zero specificity, with
``:is()`` taking its specificity from its kept items only. ``:not()``, the
``of S`` list, top-level selector lists and ``compile_relative`` lists stay
unforgiving, and nesting-limit violations are never forgiven. :func:`compile`
takes ``strict=True`` to parse the forgiving lists unforgivingly instead; the
``@supports selector()`` condition uses it, because a selector counts as
supported only when every part of it is accepted, even inside a forgiving
list.

The nesting selector ``&`` is a simple selector that may appear anywhere in a
compound (``&.x``, ``.x&``, ``div&``, ``&&``). A type selector still has to
come first, so ``&div`` raises ``SelectorError`` while ``div&`` is valid. An
escaped ``\26`` is an ident and an ``&`` inside an attribute string is not the
nesting selector. With a parent it matches like ``:is()`` over the parent's
selector list and takes that list's largest specificity; without a parent (a
top-level ``&`` or ``compile("&")``) it represents the same element as
``:scope``, as CSS Nesting defines, and keeps zero specificity.
``compile_relative(text, parent)`` parses a
``<relative-selector-list>``: an item that starts with a combinator gets an
implicit ``&`` and that combinator, one that contains ``&`` anywhere is used as
written, and any other item gets an implicit descendant ``&``. The combined
``&`` and logical pseudo-class depth is capped at :data:`MAX_NESTING_DEPTH`.
An item dropped from a forgiving list restores the parser state it may have
changed, so a dropped ``&`` does not decide whether a relative item gets an
implicit one.

Matching is iterative. A complex selector is matched right to left with an
explicit stack and the usual WebKit/Servo failure statuses, so a chain of
descendant combinators cannot backtrack exponentially. ``:is()``, ``:where()``
and ``:not()`` still call back into matching recursively, which the parser's
depth limit keeps bounded.

Inner complex selectors (the ones inside logical pseudo-classes and behind
``&``) are memoized per element when they are expensive: a selector with more
than one compound, or one that itself contains a memoized inner selector. A
small selector such as ``:is(article, aside)`` is not memoized. Only inner
matches go through the memo; a top-level ``matches`` call never stores its own
result, so a cascade pass does not pay memory for entries it cannot reuse (the
resolver already caches each element's matched rules). The memo is a plain
``dict`` owned by one top-level operation: ``Selector.select`` shares one
across its traversal, ``Selector.matches``/``ComplexSelector.matches`` pass
the caller's dict to their inner matches (a fresh one when not given), and
the cascade keeps one for its lifetime (a resolver is already invalid after a
DOM mutation). The same dict also carries entries with a string first item,
which cannot collide with the ``(id, id)`` selector entries: the scoping
root, ``:nth-*`` position tables per parent (keyed by the ``of S`` tuple as
well when there is one), the per-element answers of a ``:has()`` item
(``("has", id(item), i, id(element))``, one per combinator level), and the
per-element ancestor-chain answers of
``_states`` (the disabled-fieldset rule, the nearest select, the
option-disabled boundary and editability), each holding strong references so
no id can be reused while the entry exists. There is no
module-level cache, since embedders mutate the DOM between calls. Without
this memo, nested logical pseudo-classes whose arguments contain combinators
take time exponential in the nesting depth; CSS Nesting makes such selectors
easy to write.

``:scope`` matches the scoping root: the element passed as ``scope=`` to
``matches`` or ``select``, by identity, or with no root the element with no
parent element, as ``:root`` does (Selectors 4: "the root of the tree the
element is in"). When a caller does not opt into multi-scope mode, the root is
stored in the memo dict under the private ``("scope",)`` key by the top-level
call of a selector that can read it (one containing ``:scope`` or a nesting
selector), not threaded through every match, so inner results that depend on
it are memoized normally, while one dict must never serve two different roots: a
call whose ``scope`` differs from the recorded one raises ``ValueError``. A
``StyleResolver`` needs many ``@scope`` roots in one pass, so its resolver memo
carries ``_MULTI_SCOPE_KEY``; in that mode, scoped inner entries
(``_match_inner``, ``:has()`` and ``:nth-* of S`` when scoped) include
``id(scope)`` (keeping a strong reference to ``scope``) in their cache keys,
and switching roots updates ``_SCOPE_KEY`` without ``ValueError``. Unscoped
selectors skip both records, because their result is the same under every root.
``dom`` passes the element
itself for ``Element.query_selector``, ``query_selector_all`` and
``matches``, and no scope for a ``Document`` or ``DocumentFragment``, so
``div.query_selector(":scope > p")`` and ``div.query_selector("& > p")``
both find the div's child paragraphs. A virtual scoping root (a document or
fragment acting as the parent of its top-level elements) is not modeled.

``:empty`` matches an element with no element children and no non-empty
text, read through the optional ``text_content`` protocol property, which
missing means empty. Comments do not count, and a ``template`` with contents
is empty, because its contents are not its children. Selectors 4 also allows
document white space, but no browser ships that, so an element whose only
text is white space is not empty here either.

``:nth-child(An+B of S)`` and ``:nth-last-child(An+B of S)`` match an
element that matches ``S`` and is the An+Bth of its inclusive siblings that
match ``S``. ``S`` is an unforgiving ``<complex-real-selector-list>``, parsed
like the argument of ``:is()`` and counting one nesting level; the
specificity is that of a pseudo-class plus the largest specificity in ``S``,
and the ``of`` keyword is only valid for these two pseudo-classes. Positions
reuse the ``:nth-*`` walk and per-parent tables, keyed by the ``S`` tuple as
well, and the walk counts every sibling stepped over while the position
counts only the ones matching ``S``.

``:has()`` takes a ``<relative-selector-list>`` (Selectors 4 §4.5): each
item is an optional leading ``>``, ``+`` or ``~`` (a missing one means the
descendant combinator) followed by a complex selector, and the list is
unforgiving in both parse modes, so any bad item raises and so does
``:has()`` itself. A ``:has()`` inside a ``:has()`` argument is invalid, a
syntactic check made while parsing, so it holds through every inner
``:is()``/``:where()``/``:not()`` and ``of S`` list; a forgiving ``:is()``
inside ``:has()`` therefore drops an item that contains one, and
``:has(:is(:has(a)))`` is valid and matches nothing, while the same text
raises under ``strict=True``. The anchor is implicit: it is neither ``&``
nor ``:scope``, so those keep their outer meanings inside the argument (an
``&`` there counts as an ``&`` of the enclosing item, and a rule such as
``.p { & :has(.x) {} }`` is used as written), and no ``&`` compound is
prepended. The specificity is that of the most specific item, as for
``:is()``; the anchor adds nothing, and ``:has()`` contributes no
rule-index key because its argument is not the subject.

``:has()`` matches left to right from the anchor, which is exact because
complex-selector matching only asks whether a chain of suitable elements
exists. For an item's compounds ``C_0..C_(n-1)`` with combinators
``c_0..c_(n-1)`` (``c_0`` the leading one), ``P_i(F)`` is "``C_i`` matches
F, and either ``i == n-1`` or ``H_(i+1)(F)``", and ``H_i(E)`` is "an
element related to E by ``c_i`` satisfies ``P_i``": a child for ``>``, a
descendant for a space, the next element sibling for ``+`` and a later
sibling for ``~``. ``E:has(item)`` is ``H_0(E)``, and every ``H_i(E)`` is
memoized under ``("has", id(item), i, id(E))``, every combinator's and not
just the recursive ones, so a repeated lookup is O(1) and one memo dict
costs O(n x elements) per item, instead of the quadratic per-anchor
subtree search that ``div:has(span)`` over a deep chain or the cascade with
a bare ``:has(.x)`` rule would otherwise pay. The fill uses an explicit
stack (dependencies point only at children, next siblings or a higher
index, so they cannot cycle), so 10,000-deep chains and long sibling
lists cannot overflow the Python stack; template contents are not
children, so ``template:has(p)`` is false even when the template's contents
hold a ``p``.

``:heading`` matches HTML ``h1`` to ``h6``. The heading level is the digit of
the element's tag name. The HTML ``headingoffset`` attribute changes the
exposed heading level but is ignored for now.

Pseudo-elements (Selectors 4 §3.6) are parsed and never match an element:
``element.matches("p::before")`` is false and ``querySelectorAll("p::before")``
is empty, because a pseudo-element is not a node. The supported names are
``::before``, ``::after``, ``::marker``, ``::placeholder``,
``::file-selector-button``, ``::backdrop``, ``::first-line`` and
``::first-letter`` (ASCII case-insensitive), plus the legacy one-colon
spellings ``:before``, ``:after``, ``:first-line`` and ``:first-letter``,
which Selectors 4 §3.6.1 requires for its Level 1 and 2 pseudo-elements. A
pseudo-element ends the last compound of a complex selector and counts like
a type selector in specificity (§15); it is stored as the selector's
``pseudo_element`` field, the lowercase name without colons, while
``index_keys``, ``ancestor_keys`` and ``rightmost_keys`` keep describing the
originating element. After it only the user action pseudo-classes may
appear (``::file-selector-button:hover``, §3.6.3); they describe the
pseudo-element's own state, which the ``pseudo_class_state`` hook cannot
report, so they never match for now. An unknown ``::-webkit-`` name is
accepted and matches nothing (§3.9's web-compat quirk, required of every
user agent), and the serializer writes it lowercase, as that section
requires. Pseudo-element matching asks instead whether the compounds fit an
element as the pseudo-element's originating element:
``compile("q::before").matches(q, pseudo_element="before")``. A
pseudo-element is invalid inside ``:is()``, ``:where()``, ``:not()``,
``:has()`` and an ``of S`` list (Selectors 4 §16.3, §4.5), so a forgiving
list drops such an item and ``strict=True`` raises. Sub-pseudo-elements
(``::before::marker``), a compound after one (``p::before span``) and every
other name raise ``SelectorError``, so ``@supports selector(...)`` does not
lie about what is really implemented. The nesting selector cannot
represent a pseudo-element (CSS Nesting §4): ``&`` matches only through the
parent items without one, so ``.a::before { &:hover {} }`` matches nothing,
while a ``NestedDeclarationsRule`` still applies its ancestor's
pseudo-element selector to the pseudo-element, as CSS Nesting requires.

State pseudo-classes (ADR 0014) ask the element's optional
``pseudo_class_state(name)`` hook first: ``True`` or ``False`` decides the
match, and ``None``, or a missing method, means the engine's default applies.
The interaction pseudo-classes are the hook's alone and default to false;
``:focus-within`` is never derived from descendants, because that would be a
subtree walk per element. ``:defined``, ``:open`` and the form pseudo-classes
default to the HTML Standard's rules, derived from attributes and the
ancestor chain by the private ``_states`` module. On a ``dom`` tree every
interaction state is therefore false (there is no focus, hover or popover
model yet) and every derived state comes from attributes. State is read
during matching and is not tracked: results freeze into the inner-selector
memo and the resolver's matched-rules cache, so after a state change an
embedder needs a new ``select``/``matches`` call, or a new ``StyleResolver``,
exactly as after a DOM mutation.

The form pseudo-classes are approximations where a value model is missing,
documented in ``_states``: ``:checked`` reads the ``checked`` and ``selected``
attributes instead of checkedness and selectedness, ``:default`` cannot find
default submit buttons (they need a form owner), and ``:placeholder-shown``
does not model value sanitization.

Anything else (namespaces, other pseudo-classes such as ``:valid``,
``:indeterminate``, ``:state()``, ``:dir()``, ``:lang()`` and the media
states, and every pseudo-element this engine has no model for, such as
``::selection``, ``::part()``, ``::slotted()``, ``::cue`` and the
``::view-transition*`` family) raises
``SelectorError`` instead of silently matching nothing. A pseudo-class that
parsed but was always false where a browser would match it would make
``@supports selector(...)`` lie, so validity and the other missing models stay
unsupported until they are really implemented.

Matching works on any object implementing the element protocol, so this module does
not depend on ``fastenough.dom``:

- ``local_name``: tag name as stored (lowercase for HTML elements),
- ``namespace_uri`` (optional): namespace URI; an element without the property is
  treated as an HTML element, as is one whose namespace is the HTML namespace,
- ``parent_element``: parent element or ``None``,
- ``previous_element_sibling`` / ``next_element_sibling``: element or ``None``,
- ``get_attribute(name)``: attribute value or ``None``,
- ``element_children()``: iterable of child elements (also needed on the root passed
  to ``Selector.select``, which may be a document),
- ``control_value()`` and ``control_checked()`` (optional): a form control's
  live value and checkedness or selectedness, ``None`` to use the attributes;
- ``pseudo_class_state(name)`` (optional): the state hook described above;
  an element without it is a normal element,
- ``text_content`` (optional): concatenated text, used by ``:placeholder-shown``
  on ``textarea`` elements and by ``:empty``; missing means the default (not
  shown for the former, empty for the latter).
- ``child_text_content`` (optional): concatenated direct ``Text`` child data
  only, read by :func:`fastenough.css.document_stylesheets` for ``<style>``
  elements (falling back to ``text_content`` when absent); see that module and
  ADR 0015 for the document root protocol (``element_children()`` and optional
  ``character_set``).

Type selectors and attribute selector names are ASCII case-insensitive against HTML
elements and case-sensitive against foreign (SVG and MathML) elements. Namespace
prefixes such as ``svg|rect`` are not supported.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from ._language import directionality, matches_language

# The namespace checks shared with ``_states`` (which copies the HTML
# namespace URI from Infra instead of importing it from ``dom``: css must
# never import dom, ADR 0003), and the derived-state defaults behind
# :defined, :open and the form pseudo-classes.
from ._states import element_namespace as _element_namespace
from ._states import (
    form_state,
    is_defined,
    is_open,
)
from ._states import (
    is_html as _is_html,
)
from .protocols import SelectableElement, SelectableRoot

# Selectors are ASCII case-insensitive: str.lower() would also fold
# non-ASCII letters, so ":lin\212A" (KELVIN SIGN) would become ":link".
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _ascii_lower(text: str) -> str:
    """``text`` with only the ASCII letters lowercased."""
    return text.translate(_ASCII_LOWER)


__all__ = [
    "ComplexSelector",
    "Namespaces",
    "Selector",
    "SelectorError",
    "compile",
    "compile_relative",
    "split_ascii_whitespace",
]

# Implementation limits on nesting, so hostile input cannot exhaust the
# recursion limit in the parser or in nested pseudo-class matching.
MAX_NESTING_DEPTH = 32

_WHITESPACE = " \t\n\r\f"
_ASCII_WHITESPACE = re.compile(r"[ \t\n\r\f]+")
# The An+B microsyntax, matched case-insensitively at the current position.
# The character after the match must not be a name character (checked by the
# caller), so "2nof" is a dimension token, not "2n" followed by the "of" of
# :nth-child(An+B of S).
_NTH = re.compile(
    r"(?P<odd>odd)|(?P<even>even)|(?P<a>[+-]?\d*)n"
    r"(?:[ \t\n\r\f]*(?P<sign>[+-])[ \t\n\r\f]*(?P<b>\d+))?|(?P<int>[+-]?\d+)",
    re.IGNORECASE,
)
_NTH_FUNCTIONS = frozenset(
    {"nth-child", "nth-last-child", "nth-of-type", "nth-last-of-type"}
)
_LOGICAL_FUNCTIONS = frozenset({"not", "is", "where"})
# The pseudo-elements this engine supports, as the parser stores them:
# lowercase names without colons. The four legacy one-colon spellings
# (Selectors 4 §3.6.1) parse to the same pseudo-elements, and the
# serializer always writes ``::`` plus the name, as CSSOM requires.
_PSEUDO_ELEMENTS = frozenset(
    {
        "before",
        "after",
        "marker",
        "placeholder",
        "file-selector-button",
        "backdrop",
        "first-line",
        "first-letter",
        "selection",
        "target-text",
        "spelling-error",
        "grammar-error",
    }
)
# The highlight pseudo-elements (css-pseudo-4). ``::highlight(name)`` is stored
# with its argument, as the pseudo-element name ``"highlight(name)"``.
_HIGHLIGHT_PSEUDO_ELEMENTS = frozenset(
    {"selection", "target-text", "spelling-error", "grammar-error"}
)
# The pseudo-elements that may follow ``::slotted()`` and ``::part()``.
_AFTER_SLOTTED = frozenset({"before", "after", "marker", "placeholder"})
_AFTER_PART = _PSEUDO_ELEMENTS
# Filters that look at the element's place in the tree; ``::part()`` cannot be
# followed by one of these.
_TREE_FILTERS = frozenset({"nth", "nth-of", "only", "root", "empty", "has", "scope"})
_LEGACY_PSEUDO_ELEMENTS = frozenset({"before", "after", "first-line", "first-letter"})
# The pseudo-classes a pseudo-element may be followed by (Selectors 4
# §3.6.3): the user action ones. They describe the pseudo-element's own
# state, which the ``pseudo_class_state`` hook cannot report (it answers
# for a real element), so they never match for now.
_PSEUDO_ELEMENT_STATES = frozenset(
    {"hover", "active", "focus", "focus-within", "focus-visible"}
)
# The bracket pairs the forgiving-list item scanner tracks. A closer pops only
# a matching opener; an unmatched closer is part of the item.
_BRACKETS = {"(": ")", "[": "]", "{": "}"}
# Pseudo-classes without arguments, expressed as equivalent filters.
# ("state", name) pseudo-classes are decided by the element's optional
# pseudo_class_state hook and default to false (ADR 0014); the rest derive
# from the tree through _states when the hook is absent or returns None.
_SIMPLE_PSEUDO_CLASSES = {
    "root": ("root",),
    "scope": ("scope",),
    "empty": ("empty",),
    "first-child": ("nth", "nth-child", 0, 1),
    "last-child": ("nth", "nth-last-child", 0, 1),
    "first-of-type": ("nth", "nth-of-type", 0, 1),
    "last-of-type": ("nth", "nth-last-of-type", 0, 1),
    "only-child": ("only", "child"),
    "only-of-type": ("only", "type"),
    "link": ("link",),
    "any-link": ("link",),
    "visited": ("visited",),
    "heading": ("heading", None),
    "hover": ("state", "hover"),
    "active": ("state", "active"),
    "focus": ("state", "focus"),
    "focus-visible": ("state", "focus-visible"),
    "focus-within": ("state", "focus-within"),
    "target": ("state", "target"),
    "popover-open": ("state", "popover-open"),
    "modal": ("state", "modal"),
    "fullscreen": ("state", "fullscreen"),
    "autofill": ("state", "autofill"),
    "-webkit-autofill": ("state", "autofill"),
    "defined": ("defined",),
    "open": ("open",),
    "disabled": ("form", "disabled"),
    "enabled": ("form", "enabled"),
    "checked": ("form", "checked"),
    "default": ("form", "default"),
    "required": ("form", "required"),
    "optional": ("form", "optional"),
    "read-write": ("form", "read-write"),
    "read-only": ("form", "read-only"),
    "placeholder-shown": ("form", "placeholder-shown"),
    "indeterminate": ("form", "indeterminate"),
    "valid": ("form", "valid"),
    "invalid": ("form", "invalid"),
    "in-range": ("form", "in-range"),
    "out-of-range": ("form", "out-of-range"),
    "user-valid": ("form", "user-valid"),
    "user-invalid": ("form", "user-invalid"),
    # There are no shadow trees, so no element is a shadow host.
    "host": ("never", "host", None),
    # Media elements never play here; the attribute-derived two are "media".
    "playing": ("state", "playing"),
    "paused": ("media", "paused"),
    "seeking": ("state", "seeking"),
    "buffering": ("state", "buffering"),
    "stalled": ("state", "stalled"),
    "muted": ("media", "muted"),
    "volume-locked": ("state", "volume-locked"),
    "picture-in-picture": ("state", "picture-in-picture"),
    "active-view-transition": ("state", "active-view-transition"),
    "-webkit-any-link": ("link",),
    "-webkit-full-screen": ("state", "fullscreen"),
}

# HTML elements that are hyperlinks when they have an href attribute.
_LINK_ELEMENTS = frozenset({"a", "area"})
_MEDIA_ELEMENTS = frozenset({"audio", "video"})
# HTML heading elements and the heading level each exposes.
_HEADING_LEVELS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_HEADING_INTEGER = re.compile(r"[+-]?[0-9]+")

# The rule-index bucket for a subject compound that can match any element:
# a bare universal, a compound of filters the rules behind ``index_keys``
# cannot narrow (":empty", ":not(a)", ...). ``cascade``'s universal bucket
# is this same tuple, read through ``ComplexSelector.index_keys``.
UNIVERSAL_INDEX_KEY = ("universal",)

# The ancestor keys one selector may require. A cap, not a spec limit:
# dropping keys beyond it only weakens the cascade's ancestor filter,
# never lies to it.
_MAX_ANCESTOR_KEYS = 8
# CSS <integer> values are kept in the 32-bit signed range, as browsers do,
# and the clamp also sidesteps CPython's limit on int-string conversion
# (4,300 digits by default), whose plain ValueError is not a SelectorError.
_INT32_MAX = 2**31 - 1
_INT32_MAX_DIGITS = "2147483647"


def _clamped_int(text: str) -> int:
    """A signed digit string as this engine's integer: clamped to ±(2**31 - 1).

    ``text`` is a regex-validated ``[+-]?digits`` string. The length is
    compared on the zero-stripped digits, so leading zeros never clamp
    (``:nth-child(000...01)`` is 1) and an over-long literal clamps without
    being converted at all.
    """
    negative = text[0] == "-"
    digits = text[1:] if text[0] in "+-" else text
    digits = digits.lstrip("0")
    if not digits:
        return 0
    if len(digits) > 10 or (len(digits) == 10 and digits > _INT32_MAX_DIGITS):
        return -_INT32_MAX if negative else _INT32_MAX
    value = int(digits)
    return -value if negative else value


@dataclass(frozen=True, slots=True)
class Namespaces:
    """The ``@namespace`` declarations one style sheet's selectors are read with."""

    default: str | None = None
    prefixes: tuple[tuple[str, str], ...] = ()


class SelectorError(ValueError):
    """Raised for a selector that is invalid or uses an unsupported feature."""


class _DepthError(SelectorError):
    """A nesting limit violation, which forgiving lists never forgive.

    :func:`compile` raises this when logical pseudo-classes nest past
    :data:`MAX_NESTING_DEPTH`, so the parser's recursion stays bounded even
    while a forgiving list is dropping invalid items around it.
    """


class _ParseError(SelectorError):
    """A parse error whose message names the position lazily.

    The parser raises these instead of plain :class:`SelectorError`; the
    message, which reprs the whole selector text, is built only when someone
    reports the error. Forgiving lists drop items by catching parse errors,
    and formatting that message for every dropped item would make a long
    list quadratic.
    """

    def __init__(self, message: str, pos: int, text: str):
        super().__init__(message)
        self._parse_message = message
        self._parse_pos = pos
        self._parse_text = text

    def __str__(self):
        return (
            f"{self._parse_message} at position {self._parse_pos} "
            f"in {self._parse_text!r}"
        )


@dataclass(frozen=True, slots=True)
class _Compound:
    type_name: str | None  # None or "*" match any element
    filters: tuple
    type_name_case: str | None = None  # the type name as written, before lowercasing
    # The pseudo-class names as written, one entry per filter, aligned by
    # index: the written spelling for a pseudo-class filter (whose parse may
    # normalize it away, ":first-child" becoming an nth filter and
    # ":-webkit-autofill" a state filter) and None for every other filter.
    # Step 7b's serializer reads this; matching, specificity and the rule
    # indexes never do, so it is free on the cascade's hot path.
    # Kept out of equality and hashing: two compounds that differ only in
    # spelling (":first-child" and ":nth-child(1)") are the same selector.
    filter_sources: tuple[str | None, ...] = field(default=(), compare=False)
    # Whether the Quirks Mode :active / :hover quirk applies to this compound.
    hover_active_quirk: bool = field(default=False, compare=False)
    namespace: str | None = field(default=None, init=False, compare=False)
    match_filters: tuple = field(default=(), init=False, compare=False)

    def __post_init__(self):
        filters = self.filters
        if filters and not isinstance(filters[0], _Nesting) and filters[0][0] == "ns":
            object.__setattr__(self, "namespace", filters[0][1])
            filters = filters[1:]
        object.__setattr__(self, "match_filters", filters)


class _Nesting:
    """The ``&`` nesting selector.

    ``parents`` is the parent rule's tuple of complex selectors, or ``None``
    when there is no parent (a top-level ``&``, which means ``:scope``).
    ``match_parents`` holds the parents ``&`` can actually match: CSS
    Nesting §4 says the nesting selector cannot represent a pseudo-element,
    so an item with one is left out, and a parent list of pseudo-elements
    only makes ``&`` match nothing. ``specificity`` and ``depth`` are
    computed once from the full parent list (the spec's rule is the largest
    specificity among the parent's complex selectors, "identical to the
    behavior of :is()"), and ``scoped`` too, so repr, equality, hashing and
    specificity never walk into the parent. The object compares and hashes
    by identity, which keeps a deeply nested (or shared) parent DAG from
    expanding structurally.
    """

    __slots__ = ("depth", "match_parents", "parents", "scoped", "specificity")

    def __init__(self, parents, match_parents, specificity, depth, scoped):
        self.parents = parents
        self.match_parents = match_parents
        self.specificity = specificity
        self.depth = depth
        self.scoped = scoped

    def __repr__(self):
        return "&"


def _type_names_from_list(selectors_):
    """The type names an ``:is()``/``:where()`` list can only match.

    ``None`` when the list is more than bare type selectors (an item with
    any other filter, a ``*``, or an item with several compounds), because
    such a list no longer constrains the element's type. An empty list has
    no names: it is valid and matches nothing.
    """
    names = set()
    for selector in selectors_:
        if len(selector.compounds) != 1:
            return None
        compound = selector.compounds[0]
        if compound.type_name in (None, "*") or compound.filters:
            return None
        names.add(compound.type_name)
    return names


@dataclass(frozen=True, slots=True)
class ComplexSelector:
    """Compound selectors joined by combinators, e.g. ``ul > li.done``.

    ``specificity``, ``memoize``, ``depth``, ``keys``, ``index_keys``,
    ``index_attr_case`` and ``ancestor_keys`` are filled in by
    ``__post_init__`` so they are computed once, never walked again on
    every access (``functools`` cached properties do not work on slotted
    dataclasses). ``depth`` is the deepest logical pseudo-class, ``:has()``
    or nesting level in the selector, without counting the selectors an
    ``&`` refers to.

    ``pseudo_element`` is the pseudo-element that ends the selector, if
    any: the lowercase name without colons (``"before"`` for ``::before``
    and its legacy spelling ``:before``). A complex selector holds at most
    one, on its last compound, because a pseudo-element is always the
    subject (Selectors 4 §3.6). ``index_keys``, ``ancestor_keys``,
    ``keys`` and ``memoize`` keep describing the originating element's
    compounds, exactly as without one; matching against a real element
    needs the ``pseudo_element`` keyword of :meth:`matches`.
    """

    compounds: tuple[_Compound, ...]
    combinators: tuple[str, ...]  # combinators[i] sits between compounds[i] and [i+1]
    pseudo_element: str | None = None
    # What ``::part()`` and ``::slotted()`` hold: ``(argument, trailing)``,
    # the part names or the compiled compound, and what follows the
    # pseudo-element. Only the serializer reads it.
    pseudo_argument: tuple | None = None
    specificity: tuple[int, int, int] = (0, 0, 0)
    memoize: bool = False
    depth: int = 0
    keys: tuple[tuple[str, str], ...] = ()
    scoped: bool = False
    # ``index_keys`` are the resolver's rule-index buckets, ``index_attr_case``
    # the attribute spelling behind an ``("attr", name)`` key (see
    # ``_compute_index_keys``), and ``ancestor_keys`` the id, class and type
    # keys the cascade's ancestor filter may require (see
    # ``_compute_ancestor_keys``).
    index_keys: tuple[tuple[str, ...], ...] = ()
    index_attr_case: str | None = None
    ancestor_keys: tuple[tuple[str, str], ...] = ()
    implicit_scope: bool = False

    def __post_init__(self):
        a = b = c = 0
        memoize = len(self.compounds) > 1
        depth = 0
        for compound in self.compounds:
            ca, cb, cc = _compound_specificity(compound)
            a, b, c = a + ca, b + cb, c + cc
            nesting_count = 0
            for item in compound.filters:
                if isinstance(item, _Nesting):
                    nesting_count += 1
                    if item.parents is not None and (
                        len(item.parents) > 1
                        or any(parent.memoize for parent in item.parents)
                    ):
                        memoize = True
                elif (
                    item[0] in (*_LOGICAL_FUNCTIONS, "webkit-any")
                    and any(selector.memoize for selector in item[1])
                ) or item[0] in ("nth-of", "has"):
                    # An of S filter is expensive to evaluate (sibling walks
                    # and position tables, recursively through S), and a
                    # :has() filter runs a memoized relational fill, so a
                    # compound with one is always worth memoizing, even a
                    # single-compound one.
                    memoize = True
            if nesting_count > 1:
                memoize = True
            depth = max(depth, _compound_depth(compound))
        # A pseudo-element counts like a type selector (Selectors 4 §15).
        if self.pseudo_element is not None:
            c += 1
        object.__setattr__(self, "specificity", (a, b, c))
        object.__setattr__(self, "memoize", memoize)
        object.__setattr__(self, "depth", depth)
        object.__setattr__(self, "keys", self._compute_keys())
        keys, attr_case = self._compute_index_keys()
        object.__setattr__(self, "index_keys", keys)
        object.__setattr__(self, "index_attr_case", attr_case)
        object.__setattr__(self, "ancestor_keys", self._compute_ancestor_keys())
        object.__setattr__(
            self, "scoped", any(_compound_scoped(c) for c in self.compounds)
        )

    def _compute_keys(self):
        compound = self.compounds[-1]
        keys = []
        for item in compound.filters:
            if not isinstance(item, _Nesting) and item[0] == "id":
                keys.append(("id", item[1]))
        for item in compound.filters:
            if not isinstance(item, _Nesting) and item[0] == "class":
                keys.append(("class", item[1]))
        if compound.type_name not in (None, "*"):
            keys.append(("type", compound.type_name))
        for item in compound.filters:
            if isinstance(item, _Nesting):
                parents = item.parents
                if parents is not None and len(parents) == 1:
                    keys.extend(parents[0].keys)
                break
        return tuple(keys)

    def _compute_index_keys(self):
        """The rule-index buckets and attr spelling; see ``index_keys``.

        The subject (rightmost) compound decides, by the first rule that
        applies:

        1. ``("id", value)`` for its first id filter;
        2. ``("class", value)`` for its first class filter;
        3. ``("type", name)`` for its own type name, or, without one, one
           key per type name its top-level filters can only match:
           ``:link``/``:visited`` narrow to HTML ``a`` and ``area``,
           ``:heading``/``:heading(levels)`` to the ``h1`` to ``h6`` whose
           level is listed, and an ``:is()``/``:where()`` whose every item
           is one bare type selector to those names. When several of these
           filters appear, the first in source order wins: every source is
           a necessary condition, so any one of them is safe, and an
           intersection is not worth the extra rules. A source whose name
           set is empty (``:heading(7)``, an ``:is()`` whose items were all
           dropped) can never match, and neither can the compound.
        4. ``("attr", name)``, the lowercased name of its first top-level
           attribute filter; the returned spelling is that filter's
           case-preserved name, which a foreign element needs because its
           ``get_attribute`` is case-sensitive.
        5. ``("state",)`` for its first top-level interaction-state filter,
           which only an element with a ``pseudo_class_state`` hook can
           answer; the derived states have hook-free defaults and so never
           produce this key.
        6. ``("universal",)`` for anything else, except that a compound
           whose only key-relevant filter is a nesting selector inherits
           the keys and spelling of its single parent complex selector:
           ``&`` matches the parent's elements, so the parent's buckets
           hold it. No parent, or a list of several parents, is universal.

        Rules 1, 2, 4 and 5 give exactly one key, so a selector never lands
        in two buckets through them; rule 3 may give several, but an
        element has exactly one type, so it still fetches such a selector
        once. An empty result means the compound can never match; the
        resolver indexes it under no bucket at all, so it is never tried.
        A ``:has()`` filter contributes nothing, like today: its argument
        is not the subject.
        """
        compound = self.compounds[-1]
        for item in compound.filters:
            if not isinstance(item, _Nesting) and item[0] == "never":
                return (), None
        for item in compound.filters:
            if not isinstance(item, _Nesting) and item[0] == "id":
                return (("id", item[1]),), None
        for item in compound.filters:
            if not isinstance(item, _Nesting) and item[0] == "class":
                return (("class", item[1]),), None
        if compound.type_name not in (None, "*"):
            return (("type", compound.type_name),), None
        names = None
        for item in compound.filters:
            if isinstance(item, _Nesting):
                continue
            kind = item[0]
            if kind == "media":
                names = _MEDIA_ELEMENTS
                break
            if kind == "form" and item[1] == "indeterminate":
                names = frozenset({"input", "progress"})
                break
            if kind in ("link", "visited"):
                names = _LINK_ELEMENTS
                break
            if kind == "heading":
                levels = item[1]
                names = (
                    frozenset(_HEADING_LEVELS)
                    if levels is None
                    else frozenset(
                        name
                        for name, level in _HEADING_LEVELS.items()
                        if level in levels
                    )
                )
                break
            if kind in ("is", "where"):
                listed = _type_names_from_list(item[1])
                if listed is not None:
                    names = listed
                    break
        if names is not None:
            return tuple(("type", name) for name in sorted(names)), None
        for item in compound.filters:
            if not isinstance(item, _Nesting) and item[0] == "attr":
                return (("attr", item[1]),), item[2]
        for item in compound.filters:
            if not isinstance(item, _Nesting) and item[0] in ("state", "custom-state"):
                return (("state",),), None
        for item in compound.filters:
            if isinstance(item, _Nesting):
                if item.parents is not None and len(item.parents) == 1:
                    parent = item.parents[0]
                    return parent.index_keys, parent.index_attr_case
                break
        return (UNIVERSAL_INDEX_KEY,), None

    def _compute_ancestor_keys(self):
        """The id, class and type keys of the required ancestors.

        Compound ``j`` is an ancestor of the subject exactly when
        ``combinators[j]`` is the child or the descendant combinator: the
        element matching it is a parent or ancestor of the element
        matching compound ``j + 1``, and everything to the right of a
        sibling combinator shares that ancestor chain, so the relation
        carries to the subject however the chain continues. A sibling
        compound never is an ancestor: ``.x ~ .y``'s ``.x`` stands beside
        ``.y``, not above it.

        Each ancestor compound contributes its own plain ``id`` and
        ``class`` filters and its lowercased type name; nothing inside
        ``:is()``, ``:not()``, ``:has()`` or a nesting selector counts,
        because those test other elements than the ancestor itself. The
        keys are deduplicated, ids first, then classes, then types (the
        most selective first, so the cascade's filter rejects on the
        first lookup), and capped at ``_MAX_ANCESTOR_KEYS``: dropping a
        key weakens the filter, it can never make it reject a match.
        """
        ids = []
        classes = []
        types = []
        for index, combinator in enumerate(self.combinators):
            if combinator not in (" ", ">"):
                continue
            compound = self.compounds[index]
            if compound.type_name not in (None, "*"):
                types.append(("type", compound.type_name))
            for item in compound.filters:
                if isinstance(item, _Nesting):
                    continue
                if item[0] == "id":
                    ids.append(("id", item[1]))
                elif item[0] == "class":
                    classes.append(("class", item[1]))
        keys = []
        seen = set()
        for key in (*ids, *classes, *types):
            if key not in seen:
                seen.add(key)
                keys.append(key)
                if len(keys) == _MAX_ANCESTOR_KEYS:
                    break
        return tuple(keys)

    def matches(
        self,
        element: SelectableElement,
        cache: dict[Any, Any] | None = None,
        *,
        scope: SelectableElement | None = None,
        pseudo_element: str | None = None,
        quirks: bool = False,
    ) -> bool:
        """Whether ``element`` matches; ``cache`` is shared across inner matches.

        ``scope`` is the scoping root element for ``:scope`` and a top-level
        ``&``, or ``None`` when there is none (then ``:scope`` matches an
        element with no parent element, as ``:root`` does). A selector that
        can read the root stores it in ``cache`` under a private key rather
        than threading it through every match, so a dict must never serve
        two different roots: a call whose ``scope`` differs from the one a
        passed dict already holds raises ``ValueError``. A selector that
        cannot read the root skips the record, because its result is the
        same under every root. Only inner selectors (behind ``:is()``-like
        pseudo-classes or ``&``) consult ``cache``; this selector's own
        result is never stored, so passing one ``cache`` dict across many
        elements is safe: entries are keyed by selector identity and element
        identity, and hold strong references to both so neither id can be
        reused while the entry exists.

        A selector with a pseudo-element never matches a real element: the
        DOM rule, so ``element.matches("p::before")`` is false and
        ``querySelectorAll("p::before")`` is empty, not an error. Pass the
        pseudo-element's lowercase name without colons as
        ``pseudo_element`` (``"before"``) to test the compounds against the
        originating element instead:
        ``compile("q::before").matches(q, pseudo_element="before")`` is
        true. A name the selector does not hold makes the match false.
        """
        if self.pseudo_element is None:
            if pseudo_element is not None:
                return False
        elif pseudo_element is None:
            # The DOM rule: an element never matches a pseudo-element.
            return False
        elif self.pseudo_element != pseudo_element:
            return False
        if cache is None:
            cache = {_QUIRKS_KEY: True} if quirks else {}
        elif quirks:
            _bind_quirks(cache)
        elif _QUIRKS_KEY in cache:
            raise ValueError(
                "a selector memo cannot be reused with a different quirks mode"
            )
        if self.scoped:
            _bind_scope(cache, scope)
        return _match_from(self, len(self.compounds) - 1, element, cache)

    def rightmost_keys(self) -> tuple[tuple[str, str], ...]:
        """Index keys for the rightmost compound, most selective first.

        The keys are ``("id", value)``, then one ``("class", value)`` per
        class in source order, then ``("type", name)``. The type name is the
        lowercased form the matcher uses for HTML; foreign elements look up
        the same lowercased form and the full match enforces the case rules
        of ADR 0011. A universal or bare pseudo-class compound returns no
        keys. The resolver's rule index uses :attr:`index_keys` instead,
        which narrows further (attribute and state subjects, the type sets
        of ``:link``/``:heading()``/type-only ``:is()``); these keys remain
        because a bare ``&`` extends them with its single parent's keys.

        When the rightmost compound contains a bare ``&`` and the parent list
        has exactly one complex selector, that parent's keys follow the
        compound's own: ``&`` can only match elements in the parent's
        rightmost bucket. A multi-selector parent adds nothing.
        """
        return self.keys


class Selector:
    """A compiled selector list. Create one with ``compile()``."""

    __slots__ = ("scoped", "selectors", "text")

    def __init__(self, text: str, selectors: tuple[ComplexSelector, ...]) -> None:
        self.text: str = text
        self.selectors: tuple[ComplexSelector, ...] = selectors
        self.scoped: bool = any(selector.scoped for selector in selectors)

    def __repr__(self) -> str:
        return f"<Selector {self.text!r}>"

    def matches(
        self,
        element: SelectableElement,
        cache: dict[Any, Any] | None = None,
        *,
        scope: SelectableElement | None = None,
        pseudo_element: str | None = None,
        quirks: bool = False,
    ) -> bool:
        """Return whether ``element`` matches any selector in the list.

        ``cache`` is passed to the inner selectors; one dict may be shared
        across elements of the same tree. Without it, a fresh dict is used.
        ``scope`` is the scoping root for ``:scope`` and a top-level ``&``;
        a selector that can read the root stores it in ``cache``, so the
        same dict cannot be reused with a different root (``ValueError``).
        Only inner selectors (behind ``:is()``-like pseudo-classes or ``&``)
        are memoized; the list's own result is never stored.

        An item with a pseudo-element never matches a real element (the DOM
        rule). With ``pseudo_element`` set to a lowercase name without
        colons, only the items holding that pseudo-element are tested
        against the originating element, as
        :meth:`ComplexSelector.matches` does.
        """
        if cache is None:
            cache = {_QUIRKS_KEY: True} if quirks else {}
        elif quirks:
            _bind_quirks(cache)
        elif _QUIRKS_KEY in cache:
            raise ValueError(
                "a selector memo cannot be reused with a different quirks mode"
            )
        if self.scoped:
            _bind_scope(cache, scope)
        if pseudo_element is None:
            return any(
                selector.pseudo_element is None
                and _match_from(selector, len(selector.compounds) - 1, element, cache)
                for selector in self.selectors
            )
        return any(
            _match_from(selector, len(selector.compounds) - 1, element, cache)
            for selector in self.selectors
            if selector.pseudo_element == pseudo_element
        )

    def select(
        self,
        root: SelectableRoot,
        *,
        scope: SelectableElement | None = None,
        quirks: bool = False,
    ) -> Iterator[SelectableElement]:
        """Yield matching descendants of ``root`` (not ``root`` itself) in document order.

        ``scope`` is the scoping root element for ``:scope`` and a top-level
        ``&``, or ``None`` when there is none: ``document.querySelector`` and
        an element's own queries differ that way. One memo dict serves the
        whole traversal; a selector that can read the root binds it once.

        An item with a pseudo-element is never tested: ``querySelectorAll``
        finds elements, and a pseudo-element is not one.
        """
        cache = {_QUIRKS_KEY: True} if quirks else {}
        if self.scoped:
            _bind_scope(cache, scope)
        stack = list(reversed(list(root.element_children())))
        while stack:
            element = stack.pop()
            if any(
                _match_from(selector, len(selector.compounds) - 1, element, cache)
                for selector in self.selectors
                if selector.pseudo_element is None
            ):
                yield element
            stack.extend(reversed(list(element.element_children())))


@functools.lru_cache(maxsize=512)
def compile(
    text: str, *, strict: bool = False, namespaces: Namespaces | None = None
) -> Selector:
    """Parse a selector list, raising ``SelectorError`` if it is invalid.

    The argument of ``:is()`` and ``:where()`` is a
    ``<forgiving-selector-list>``: an item that fails to parse is dropped and
    the rest still match, and a list whose every item was dropped (or that was
    written empty) is valid and matches nothing. With ``strict=True`` those
    lists are parsed unforgivingly, so any invalid item raises
    ``SelectorError``; ``@supports selector()`` uses that, because a selector
    counts as supported only when every part of it is accepted. ``&`` is
    accepted with the no-parent meaning, like a top-level ``&``: it matches
    the root element as ``:scope`` does and has zero specificity.

    ``namespaces`` holds a style sheet's ``@namespace`` declarations. Without
    it only ``*|`` and ``|`` prefixes are valid and no default applies.
    """
    parser_ = _Parser(text, strict=strict, namespaces=namespaces)
    return Selector(text, tuple(parser_.parse()))


def compile_relative(
    text: str, parent: Selector | None, *, namespaces: Namespaces | None = None
) -> Selector:
    """Parse a ``<relative-selector-list>`` against ``parent``.

    ``parent`` is a compiled :class:`Selector` or ``None``. Each item is
    made absolute: one that starts with a combinator gets an implicit ``&``
    and that combinator in front, one that contains ``&`` (at any depth) is
    used as is, and any other item gets an implicit descendant ``&``.
    ``text`` is kept as written on the result.

    This is not cached: the parent's identity is part of the result. The
    combined logical pseudo-class and ``&`` depth may not exceed
    :data:`MAX_NESTING_DEPTH`, or ``SelectorError`` is raised.
    """
    parser_ = _Parser(text, parent=parent, relative=True, namespaces=namespaces)
    selectors_ = tuple(parser_.parse())
    for selector in selectors_:
        if selector.depth > MAX_NESTING_DEPTH:
            raise SelectorError(
                f"logical pseudo-classes and nesting nest deeper than "
                f"{MAX_NESTING_DEPTH} in {text!r}"
            )
    return Selector(text, selectors_)


_compile_scope_relative_cached = functools.lru_cache(maxsize=4096)(
    lambda text: _compile_scope_relative_uncached(text, None)
)


def _compile_scope_relative(
    text: str, *, namespaces: Namespaces | None = None
) -> Selector:
    """Parse a ``<relative-selector-list>`` for an ``@scope`` block or limit.

    Both ``&`` and ``:scope`` at any depth suppress the implicit descendant
    ``&`` prepend, ``&`` means ``:where(:scope)`` (zero specificity), and
    items that got an implicit ``&`` carry ``implicit_scope=True`` so
    ``serialize_selector`` writes them without ``:scope`` or ``&``.
    """
    if namespaces is None:
        return _compile_scope_relative_cached(text)
    return _compile_scope_relative_uncached(text, namespaces)


def _compile_scope_relative_uncached(
    text: str, namespaces: Namespaces | None
) -> Selector:
    parser_ = _Parser(
        text, parent=None, relative=True, scope_relative=True, namespaces=namespaces
    )
    selectors_ = tuple(parser_.parse())
    for selector in selectors_:
        if selector.depth > MAX_NESTING_DEPTH:
            raise SelectorError(
                f"logical pseudo-classes and nesting nest deeper than "
                f"{MAX_NESTING_DEPTH} in {text!r}"
            )
    return Selector(text, selectors_)


def split_ascii_whitespace(value: str) -> list[str]:
    """Split on ASCII whitespace, as HTML does for class lists."""
    return [token for token in _ASCII_WHITESPACE.split(value) if token]


# Parsing


class _Parser:
    def __init__(
        self,
        text: str,
        *,
        parent=None,
        relative: bool = False,
        scope_relative: bool = False,
        strict: bool = False,
        namespaces=None,
    ):
        self.text = text
        self.namespaces = namespaces
        self.prefixes = dict(namespaces.prefixes) if namespaces else {}
        self.default_namespace = namespaces.default if namespaces else None
        # Inside :is(), :where() and :not() the default namespace does not
        # apply to a subject compound without a type selector.
        self.in_logical = False
        self.pos = 0
        self.depth = 0
        self.relative = relative
        self.scope_relative = scope_relative
        self.strict = strict
        if parent is None:
            self.parent_selectors = None
            self.parent_specificity = (0, 0, 0)
            self.parent_depth = 0
            self.parent_scoped = True  # a top-level & means :scope
        else:
            self.parent_selectors = parent.selectors
            self.parent_specificity = max(
                (selector.specificity for selector in parent.selectors),
                default=(0, 0, 0),
            )
            self.parent_depth = max(
                (selector.depth for selector in parent.selectors), default=0
            )
            self.parent_scoped = any(selector.scoped for selector in parent.selectors)
        self.nesting_filter = None
        self.saw_nesting = False
        self.shadow_argument = None
        self.after_selection = False
        # Set while parsing a :has() argument, where a nested :has() is
        # invalid (Selectors 4 §4.5). The flag survives through the arguments
        # of inner :is()/:where()/:not() and ``of S`` lists, and the check is
        # syntactic only: an & inside :has() never expands its parent to look
        # for one.
        self.in_has = False
        # Set while parsing a pseudo-class argument (:is(), :where(), :not(),
        # ``of S`` or :has()), where a pseudo-element is invalid: Selectors 4
        # keeps pseudo-elements out of :is() and :has(), and a ``of S`` item
        # is a complex selector for a real element. A forgiving :is()/:where()
        # list drops an item that raises here; ``strict=True`` re-raises it.
        self.allow_pseudo_element = True

    def parse(self) -> list[ComplexSelector]:
        return self.parse_selector_list(stop="")

    def nesting(self) -> _Nesting:
        """The shared ``&`` filter for this parse, built on first use."""
        if self.nesting_filter is None:
            parents = self.parent_selectors
            # CSS Nesting §4: & cannot represent a pseudo-element, so the
            # items with one are left out of the list & matches through.
            match_parents = (
                None
                if parents is None
                else tuple(
                    parent for parent in parents if parent.pseudo_element is None
                )
            )
            nesting_scoped = (
                True
                if match_parents is None
                else any(parent.scoped for parent in match_parents)
            )
            self.nesting_filter = _Nesting(
                parents,
                match_parents,
                self.parent_specificity,
                self.parent_depth + 1,
                nesting_scoped,
            )
        return self.nesting_filter

    def error(self, message: str):
        raise _ParseError(message, self.pos, self.text)

    def depth_error(self, message: str):
        """Raise the nesting-limit error, which forgiving lists re-raise."""
        raise _DepthError(f"{message} at position {self.pos} in {self.text!r}")

    def peek(self, offset: int = 0) -> str:
        index = self.pos + offset
        return self.text[index] if index < len(self.text) else ""

    def skip_whitespace(self) -> bool:
        start = self.pos
        while self.pos < len(self.text) and self.text[self.pos] in _WHITESPACE:
            self.pos += 1
        return self.pos > start

    def parse_selector_list(self, stop: str) -> list[ComplexSelector]:
        """Parse comma-separated selectors until ``stop`` ("" means end of input)."""
        selectors = []
        while True:
            self.skip_whitespace()
            if self.relative:
                selectors.append(self.parse_relative_complex())
            else:
                selectors.append(self.parse_complex())
            self.skip_whitespace()
            char = self.peek()
            if char == ",":
                self.pos += 1
            elif char == stop:
                return selectors
            elif char == "":
                self.error("unexpected end of selector")
            else:
                self.error(f"unexpected {char!r}")

    def parse_forgiving_list(self) -> list[ComplexSelector]:
        """Parse a ``<forgiving-selector-list>`` up to the closing ``)``.

        Each item, the text up to the next top-level ``,`` or the ``)``, is
        parsed on its own; one that fails to parse, or that parses a valid
        prefix and then does not end exactly at that boundary, is dropped, and
        the remaining items form the list, which may be empty (Selectors 4
        §16.1). ``_DepthError`` is re-raised, never forgiven, so the nesting
        limit keeps bounding the parser. Parser state a failed or dropped
        item may have changed is restored: in particular ``saw_nesting``, so a
        dropped ``&`` does not decide whether a relative item gets an
        implicit one.
        """
        selectors = []
        while True:
            self.skip_whitespace()
            start = self.pos
            saved_nesting = self.saw_nesting
            dropped = False
            try:
                selector = self.parse_complex()
                self.skip_whitespace()
                if self.peek() not in (",", ")"):
                    # A valid prefix followed by junk: the item does not end
                    # at the boundary, so it is dropped like one that failed.
                    dropped = True
            except _DepthError:
                raise
            except SelectorError:
                dropped = True
            if dropped:
                self.pos = start
                self._find_item_end()
                self.saw_nesting = saved_nesting
            else:
                selectors.append(selector)
            self.skip_whitespace()
            char = self.peek()
            if char == ",":
                self.pos += 1
            elif char == ")":
                return selectors
            elif char == "":
                self.error("unexpected end of selector")
            else:
                self.error(f"unexpected {char!r}")

    def _find_item_end(self):
        """Move ``self.pos`` to the top-level ``,`` or ``)`` ending a bad item.

        Scans forward from ``self.pos`` with a stack for ``()``, ``[]`` and
        ``{}`` pairs, skipping strings (a quote up to the matching quote, a
        newline or the end, with ``\\`` escaping the next character) and
        ``\\`` escapes outside them. Only a ``,`` or ``)`` with an empty stack
        ends the item; an unmatched ``]`` or ``}`` is part of it, and a ``)``
        inside an unclosed ``[`` or ``{`` is too, as in CSS tokenization.
        Reaching the end of the text means the list was never closed, so the
        whole selector is invalid and ``SelectorError`` is raised. The scan is
        linear, and nesting levels are capped, so nested forgiving lists
        re-scan an item at most once per level.
        """
        text = self.text
        length = len(text)
        index = self.pos
        stack = []
        while index < length:
            char = text[index]
            if char in ("'", '"'):
                index += 1
                while index < length:
                    inner = text[index]
                    if inner == "\\":
                        index += 2
                    elif inner == char:
                        index += 1
                        break
                    elif inner == "\n":
                        break
                    else:
                        index += 1
                continue
            if char == "\\":
                index += 2
                continue
            if char in _BRACKETS:
                stack.append(char)
            elif stack and char == _BRACKETS[stack[-1]]:
                stack.pop()
            elif not stack and (char == "," or char == ")"):
                self.pos = index
                return
            index += 1
        self.error("expected ')'")

    def parse_relative_complex(self) -> ComplexSelector:
        """Parse one item of a relative selector list and make it absolute."""
        self.saw_nesting = False
        char = self.peek()
        if char and char in ">+~":
            combinator = char
            self.pos += 1
            self.skip_whitespace()
            inner = self.parse_complex()
            compound = _Compound(None, (self.nesting(),))
            return ComplexSelector(
                (compound, *inner.compounds),
                (combinator, *inner.combinators),
                inner.pseudo_element,
                inner.pseudo_argument,
                implicit_scope=self.scope_relative,
            )
        selector = self.parse_complex()
        if self.saw_nesting:
            return selector
        compound = _Compound(None, (self.nesting(),))
        return ComplexSelector(
            (compound, *selector.compounds),
            (" ", *selector.combinators),
            selector.pseudo_element,
            selector.pseudo_argument,
            implicit_scope=self.scope_relative,
        )

    def parse_has_list(self) -> list[tuple[str, ComplexSelector]]:
        """Parse the ``<relative-selector-list>`` argument of ``:has()``.

        The list is unforgiving in both parse modes: any bad item raises, and
        so does a missing one (``:has()``). Each item is an optional leading
        ``>``, ``+`` or ``~`` (a missing one means the descendant combinator)
        followed by a complex selector. This is deliberately not
        :meth:`parse_relative_complex`: the anchor is implicit and no ``&``
        compound is prepended, and ``saw_nesting`` is left alone, so an ``&``
        written inside ``:has()`` counts as an ``&`` in the enclosing item
        and an item that already saw its ``&`` is used as written.
        """
        items = []
        while True:
            self.skip_whitespace()
            combinator = " "
            char = self.peek()
            if char and char in ">+~":
                combinator = char
                self.pos += 1
                self.skip_whitespace()
            items.append((combinator, self.parse_complex()))
            self.skip_whitespace()
            char = self.peek()
            if char == ",":
                self.pos += 1
            elif char == ")":
                return items
            elif char == "":
                self.error("unexpected end of selector")
            else:
                self.error(f"unexpected {char!r}")

    def parse_complex(self) -> ComplexSelector:
        compound, pseudo_element = self.parse_compound()
        compounds = [compound]
        combinators = []
        while True:
            had_whitespace = self.skip_whitespace()
            char = self.peek()
            if char and char in ">+~":
                if pseudo_element is not None:
                    self.error("a pseudo-element must be the subject")
                self.pos += 1
                self.skip_whitespace()
                combinators.append(char)
            elif had_whitespace and char and char not in ",)":
                if pseudo_element is not None:
                    self.error("a pseudo-element must be the subject")
                combinators.append(" ")
            else:
                break
            compound, pseudo_element = self.parse_compound()
            compounds.append(compound)
        if self.in_logical and self.default_namespace is not None:
            compounds[-1] = _without_implied_namespace(compounds[-1])
        argument = None
        if pseudo_element in ("part", "slotted"):
            argument, self.shadow_argument = self.shadow_argument, None
        return ComplexSelector(
            tuple(compounds), tuple(combinators), pseudo_element, argument
        )

    def parse_compound(self) -> tuple[_Compound, str | None]:
        """Parse one compound and the pseudo-element that ends it, if any.

        The pseudo-element, when the input has one, is returned separately
        (the compound keeps describing the originating element): a compound
        selector holds at most one, everything after it must be one of the
        user action pseudo-classes, and only the last compound of a complex
        selector may carry it, which :meth:`parse_complex` enforces.
        """
        type_name = type_name_case = None
        prefix, uri = self.parse_namespace_prefix()
        if self.peek() == "*":
            self.pos += 1
            type_name = "*"
        elif self.at_ident():
            type_name_case = self.parse_ident()
            type_name = _ascii_lower(type_name_case)
        elif prefix is not None:
            self.error("expected a type selector after a namespace prefix")

        filters = []
        sources = []  # the pseudo-class names as written, aligned with filters
        pseudo_element = None
        if prefix is None:
            uri = self.default_namespace
        # ``*|`` says nothing without a default namespace to override.
        if uri is not None or (prefix == "*" and self.default_namespace is not None):
            filters.append(("ns", uri))
            sources.append(prefix)
        while True:
            char = self.peek()
            if pseudo_element is not None:
                # Selectors 4 §3.6.3: after a pseudo-element only the user
                # action pseudo-classes may follow, and they describe the
                # pseudo-element's own state, which the state hook cannot
                # answer for it, so they never match for now. Anything else
                # ends the compound (``parse_complex`` rejects a selector
                # that continues past one) or is invalid right here.
                if char != ":":
                    if not char or char in ",)>+~" or char in _WHITESPACE:
                        break
                    self.error(
                        "only user-action pseudo-classes may follow a pseudo-element"
                    )
                if self.peek(1) == ":":
                    self.error("a compound cannot hold two pseudo-elements")
                self.after_selection = pseudo_element == "selection"
                item, source = self.parse_pseudo()
                self.after_selection = False
                if pseudo_element == "selection" and item == (
                    "state",
                    "window-inactive",
                ):
                    # There is one window and it is the active one.
                    filters.append(("pseudo-state", item[1]))
                    sources.append(source)
                    continue
                if pseudo_element in _HIGHLIGHT_PSEUDO_ELEMENTS or (
                    pseudo_element.startswith("highlight(")
                ):
                    self.error(f"':{source}' cannot follow a highlight")
                if item[0] != "state" or item[1] not in _PSEUDO_ELEMENT_STATES:
                    self.error(f"':{source}' cannot follow a pseudo-element")
                filters.append(("pseudo-state", item[1]))
                sources.append(source)
                continue
            if char == "#":
                self.pos += 1
                filters.append(("id", self.parse_ident()))
                sources.append(None)
            elif char == ".":
                self.pos += 1
                filters.append(("class", self.parse_ident()))
                sources.append(None)
            elif char == "[":
                filters.append(self.parse_attribute())
                sources.append(None)
            elif char == ":":
                if self.peek(1) == ":":
                    name = self.parse_pseudo_element_name()
                    self._check_pseudo_element(name)
                    pseudo_element = name
                    if name in ("part", "slotted"):
                        item, self.shadow_argument = self.parse_shadow_tail(name)
                        filters.append(item)
                        sources.append(None)
                        break
                    continue
                item, source = self.parse_pseudo()
                if item[0] == "::":
                    # The legacy one-colon spelling of the Level 1 and 2
                    # pseudo-elements (Selectors 4 §3.6.1).
                    self._check_pseudo_element(item[1])
                    pseudo_element = item[1]
                    continue
                filters.append(item)
                sources.append(source)
            elif char == "&":
                self.pos += 1
                filters.append(self.nesting())
                sources.append(None)
                self.saw_nesting = True
            else:
                break

        if (
            type_name is None
            and pseudo_element is None
            and all(
                not isinstance(item, _Nesting) and item[0] == "ns" and source is None
                for item, source in zip(filters, sources, strict=True)
            )
        ):
            self.error("expected a selector")
        hover_active_quirk = (
            self.depth == 0
            and pseudo_element is None
            and type_name in (None, "*")
            and bool(filters)
            and any(
                not isinstance(item, _Nesting)
                and item[0] == "state"
                and item[1] in ("hover", "active")
                for item in filters
            )
            and all(
                not isinstance(item, _Nesting)
                and (
                    (item[0] == "state" and item[1] in ("hover", "active"))
                    or (item[0] == "ns" and source is None)
                )
                for item, source in zip(filters, sources, strict=True)
            )
        )
        return (
            _Compound(
                type_name,
                tuple(filters),
                type_name_case,
                tuple(sources),
                hover_active_quirk,
            ),
            pseudo_element,
        )

    def parse_pseudo_element_name(self) -> str:
        """Parse ``::name`` and return the validated, lowercased name.

        The name is ASCII case-insensitive and no whitespace may sit between
        the colons or before the name (Selectors 4 §3.6.1), which
        ``parse_ident`` enforces. An unknown ``::-webkit-`` name is
        accepted, matching nothing: Selectors 4 §3.9 requires that quirk of
        every user agent, and the serializer's lowercase name satisfies its
        serialization rule.
        """
        self.pos += 2  # ::
        name = _ascii_lower(self.parse_ident())
        if self.peek() == "(":
            if name in ("part", "slotted"):
                return name
            if name == "highlight":
                self.pos += 1
                self.skip_whitespace()
                argument = self.parse_ident()
                self.skip_whitespace()
                self.expect_close()
                return f"highlight({argument})"
            self.error(f"unsupported pseudo-element '::{name}()'")
        if name not in _PSEUDO_ELEMENTS and not name.startswith("-webkit-"):
            self.error(f"unsupported pseudo-element '::{name}'")
        return name

    def parse_shadow_tail(self, name: str) -> tuple[tuple, tuple]:
        """The argument of ``::part()`` or ``::slotted()`` and what follows it.

        Returns the never-matching filter the originating compound gets (it
        carries the ``::slotted()`` argument, for its specificity) and the
        ``(argument, trailing)`` pair the serializer reads.
        """
        self.pos += 1  # (
        self.skip_whitespace()
        compound = None
        if name == "slotted":
            compound = self.parse_argument_compound()
            argument = compound
        else:
            names = []
            while self.at_ident():
                names.append(self.parse_ident())
                self.skip_whitespace()
            if not names:
                self.error("'::part()' needs a part name")
            argument = tuple(names)
        self.skip_whitespace()
        self.expect_close()
        trailing = []
        while self.peek() == ":" and self.peek(1) != ":" and name == "part":
            item, source = self.parse_pseudo()
            if item[0] == "::":
                item, source = ("::", item[1]), None
                trailing.append((item, source))
                break
            if item[0] in _TREE_FILTERS:
                self.error(f"':{source}' cannot follow '::part()'")
            trailing.append((item, source))
        if self.peek() == ":" and self.peek(1) == ":":
            self.pos += 2
            other = _ascii_lower(self.parse_ident())
            allowed = _AFTER_PART if name == "part" else _AFTER_SLOTTED
            if other not in allowed:
                self.error(f"'::{other}' cannot follow '::{name}()'")
            trailing.append((("::", other), None))
        char = self.peek()
        if char and char not in ",)>+~" and char not in _WHITESPACE:
            self.error(f"unexpected {char!r} after '::{name}()'")
        return ("never", "pseudo", compound), (argument, tuple(trailing))

    def parse_argument_compound(self) -> ComplexSelector:
        """A ``<compound-selector>`` argument, with no combinators around it."""
        if self.depth >= MAX_NESTING_DEPTH:
            self.depth_error(f"arguments nest deeper than {MAX_NESTING_DEPTH}")
        self.depth += 1
        outer = self.relative, self.allow_pseudo_element, self.in_logical
        self.relative = False
        self.allow_pseudo_element = False
        self.in_logical = True
        try:
            compound, _ = self.parse_compound()
        finally:
            self.relative, self.allow_pseudo_element, self.in_logical = outer
            self.depth -= 1
        if self.default_namespace is not None:
            compound = _without_implied_namespace(compound)
        return ComplexSelector((compound,), ())

    def expect_close(self):
        if self.peek() != ")":
            self.error("expected ')'")
        self.pos += 1

    def parse_namespace_prefix(self) -> tuple[str | None, str | None]:
        """A ``prefix|``, ``*|`` or ``|`` before a type or attribute name.

        Returns ``(None, None)`` when there is none. The URI is ``""`` for no
        namespace and ``None`` for any namespace.
        """
        start = self.pos
        if self.peek() == "*":
            self.pos += 1
            prefix = "*"
        elif self.at_ident():
            prefix = self.parse_ident()
        else:
            prefix = ""
        if self.peek() != "|" or self.peek(1) in ("=", "|"):
            self.pos = start
            return None, None
        self.pos += 1
        if prefix == "*":
            return prefix, None
        if prefix == "":
            return prefix, ""
        uri = self.prefixes.get(prefix)
        if uri is None:
            self.error(f"undeclared namespace prefix {prefix!r}")
        return prefix, uri

    def _check_pseudo_element(self, name: str):
        """Reject a pseudo-element where one is not allowed to appear."""
        if not self.allow_pseudo_element:
            self.error(
                f"the pseudo-element '::{name}' is not valid inside a "
                f"pseudo-class argument"
            )

    def parse_attribute(self) -> tuple:
        self.pos += 1  # [
        self.skip_whitespace()
        prefix, uri = self.parse_namespace_prefix()
        name_case = self.parse_ident()
        name = _ascii_lower(name_case)
        self.skip_whitespace()
        # ``|name`` is the same as ``name``: an attribute in no namespace.
        namespaced = () if prefix is None or uri == "" else (prefix, uri)
        char = self.peek()
        if char == "]":
            self.pos += 1
            if namespaced:
                return ("ns-attr", name, name_case, None, None, False, *namespaced)
            return ("attr", name, name_case, None, None, False)

        if char == "=":
            operator = "="
            self.pos += 1
        elif char and char in "~|^$*" and self.peek(1) == "=":
            operator = char + "="
            self.pos += 2
        else:
            self.error("expected an attribute operator or ']'")

        self.skip_whitespace()
        if self.peek() in ("'", '"'):
            value = self.parse_string()
        else:
            value = self.parse_ident()

        self.skip_whitespace()
        case_insensitive = False
        if self.at_ident():
            flag = _ascii_lower(self.parse_ident())
            if flag not in ("i", "s"):
                self.error(f"unknown attribute selector flag {flag!r}")
            case_insensitive = flag == "i"
            self.skip_whitespace()

        if self.peek() != "]":
            self.error("expected ']'")
        self.pos += 1
        item = (name, name_case, operator, value, case_insensitive)
        if namespaced:
            return ("ns-attr", *item, *namespaced)
        return ("attr", *item)

    def parse_pseudo(self) -> tuple[tuple, str]:
        """Parse one pseudo-class: its filter and the name as written.

        The written name is returned separately (``parse_pseudo``'s second
        item) because the filter often normalizes it away: ":first-child"
        becomes an nth filter and ":-webkit-autofill" a state filter. It is
        kept in ``_Compound.filter_sources`` for serialization; matching,
        specificity and the rule indexes read the filter only.

        A legacy one-colon pseudo-element (``:before``, ``:after``,
        ``:first-line``, ``:first-letter``) is returned as the marker
        ``("::", name)`` for ``parse_compound`` to record, because it is not
        a filter of the compound it appears in.
        """
        self.pos += 1  # :
        written = self.parse_ident()
        name = _ascii_lower(written)

        if self.peek() != "(":
            if name == "window-inactive":
                if not self.after_selection:
                    self.error("':window-inactive' only follows '::selection'")
                return ("state", name), written
            if name in _LEGACY_PSEUDO_ELEMENTS:
                return ("::", name), written
            if name in _SIMPLE_PSEUDO_CLASSES:
                if self.scope_relative and name == "scope":
                    self.saw_nesting = True
                return _SIMPLE_PSEUDO_CLASSES[name], written
            self.error(f"unsupported pseudo-class ':{name}'")

        self.pos += 1  # (
        if name in ("host", "host-context"):
            self.skip_whitespace()
            compound = self.parse_argument_compound()
            self.skip_whitespace()
            self.expect_close()
            return ("never", name, compound), written
        if name == "lang":
            return ("lang", self.parse_language_ranges()), written
        if name in ("dir", "state"):
            self.skip_whitespace()
            argument = self.parse_ident()
            self.skip_whitespace()
            self.expect_close()
            return ("dir" if name == "dir" else "custom-state", argument), written
        if name == "-webkit-any":
            # Unlike :is(), not forgiving, and compound selectors only.
            selectors_ = []
            while True:
                self.skip_whitespace()
                selectors_.append(self.parse_argument_compound())
                self.skip_whitespace()
                if self.peek() != ",":
                    break
                self.pos += 1
            self.expect_close()
            return ("webkit-any", tuple(selectors_)), written
        if name == "heading":
            levels = self.parse_heading_levels()
            self.pos += 1  # )
            return ("heading", levels), written
        if name in _LOGICAL_FUNCTIONS:
            if self.depth >= MAX_NESTING_DEPTH:
                self.depth_error(
                    f"logical pseudo-classes and 'of' lists nest deeper than "
                    f"{MAX_NESTING_DEPTH}"
                )
            self.depth += 1
            outer_relative = self.relative
            outer_pseudo = self.allow_pseudo_element
            outer_logical = self.in_logical
            self.relative = False
            self.in_logical = True
            # Selectors 4 §16.3: a pseudo-element is not valid within
            # :is(), :where() or :not(); a forgiving list drops the item.
            self.allow_pseudo_element = False
            try:
                if name in ("is", "where") and not self.strict:
                    selectors_ = self.parse_forgiving_list()
                else:
                    selectors_ = self.parse_selector_list(stop=")")
            finally:
                self.relative = outer_relative
                self.allow_pseudo_element = outer_pseudo
                self.in_logical = outer_logical
                self.depth -= 1
            self.pos += 1  # )
            return (name, tuple(selectors_)), written
        if name in _NTH_FUNCTIONS:
            return self.parse_nth(name), written
        if name == "has":
            if self.in_has:
                self.error("':has()' is not valid within ':has()'")
            if self.depth >= MAX_NESTING_DEPTH:
                self.depth_error(
                    f"logical pseudo-classes and ':has()' nest deeper than "
                    f"{MAX_NESTING_DEPTH}"
                )
            self.depth += 1
            outer_relative = self.relative
            outer_has = self.in_has
            outer_pseudo = self.allow_pseudo_element
            outer_logical = self.in_logical
            self.relative = False
            self.in_has = True
            # Chrome leaves the default namespace out here as in :is().
            self.in_logical = True
            # Selectors 4 §4.5: pseudo-elements are not valid within :has().
            self.allow_pseudo_element = False
            try:
                items = self.parse_has_list()
            finally:
                self.relative = outer_relative
                self.in_has = outer_has
                self.in_logical = outer_logical
                self.allow_pseudo_element = outer_pseudo
                self.depth -= 1
            self.pos += 1  # )
            return ("has", tuple(items)), written
        self.error(f"unsupported pseudo-class ':{name}()'")

    def parse_language_ranges(self) -> tuple[tuple[str, bool], ...]:
        """``:lang()``'s comma list of idents and strings, to the ``)``.

        Each entry is ``(range, quoted)``; the flag keeps the written form.
        """
        ranges = []
        while True:
            self.skip_whitespace()
            if self.peek() in ("'", '"'):
                ranges.append((self.parse_string(), True))
            else:
                ranges.append((self.parse_ident(), False))
            self.skip_whitespace()
            if self.peek() != ",":
                self.expect_close()
                return tuple(ranges)
            self.pos += 1

    def parse_heading_levels(self) -> frozenset[int]:
        end = self.text.find(")", self.pos)
        if end == -1:
            self.error("expected ')'")
        argument = self.text[self.pos : end]
        self.pos = end
        levels = []
        for part in argument.split(","):
            part = part.strip(_WHITESPACE)
            if _HEADING_INTEGER.fullmatch(part) is None:
                self.error(f"invalid :heading argument {argument!r}")
            levels.append(_clamped_int(part))
        return frozenset(levels)

    def _at_keyword(self, word: str) -> bool:
        """Whether the input at the position is the ident ``word``.

        The characters must equal ``word`` ASCII-case-insensitively, and the
        character after them must not be a name character, so ``ofx`` is not
        the keyword ``of``.
        """
        end = self.pos + len(word)
        if _ascii_lower(self.text[self.pos : end]) != word:
            return False
        return not self.is_name_char(len(word))

    def parse_nth(self, name: str) -> tuple:
        """Parse an ``:nth-*()`` argument: ``An+B``, optionally ``of S``.

        ``An+B`` is matched by a regex anchored at the current position, so
        ``S`` keeps its case, and the character after it must not be a name
        character, so ``2nof`` is invalid. ``nth-child`` and ``nth-last-child``
        then accept optional whitespace and the ident ``of`` (case-insensitive)
        followed by a ``<complex-real-selector-list>`` up to the closing ``)``;
        it is not forgiving and counts one level toward
        :data:`MAX_NESTING_DEPTH`, like the argument of ``:is()``.
        """
        self.skip_whitespace()
        match = _NTH.match(self.text, self.pos)
        if match is None:
            self.error("invalid :nth argument")
        self.pos = match.end()
        if match["odd"] is not None:
            a, b = 2, 1
        elif match["even"] is not None:
            a, b = 2, 0
        elif match["int"] is not None:
            a, b = 0, _clamped_int(match["int"])
        else:
            a = {"": 1, "+": 1, "-": -1}.get(match["a"])
            if a is None:
                a = _clamped_int(match["a"])
            b = _clamped_int(match["b"] or "0")
            if match["sign"] == "-":
                b = -b
        if self.is_name_char():
            self.error("invalid :nth argument")
        self.skip_whitespace()
        if self._at_keyword("of"):
            if name not in ("nth-child", "nth-last-child"):
                self.error(f":{name}() has no 'of S' argument")
            if self.depth >= MAX_NESTING_DEPTH:
                self.depth_error(
                    f"logical pseudo-classes and 'of' lists nest deeper than "
                    f"{MAX_NESTING_DEPTH}"
                )
            self.pos += 2  # of
            self.depth += 1
            outer_relative = self.relative
            outer_pseudo = self.allow_pseudo_element
            self.relative = False
            # An ``of S`` item is a complex selector for a real element, so
            # a pseudo-element is invalid in it, as in :not().
            self.allow_pseudo_element = False
            try:
                selectors_ = self.parse_selector_list(stop=")")
            finally:
                self.relative = outer_relative
                self.allow_pseudo_element = outer_pseudo
                self.depth -= 1
            self.pos += 1  # )
            return ("nth-of", name, a, b, tuple(selectors_))
        char = self.peek()
        if char == ")":
            self.pos += 1
            return ("nth", name, a, b)
        if char == "":
            self.error("expected ')'")
        self.error("invalid :nth argument")

    # Tokens

    def is_escape(self, offset: int = 0) -> bool:
        return self.peek(offset) == "\\" and self.peek(offset + 1) not in ("", "\n")

    def is_name_start(self, offset: int = 0) -> bool:
        char = self.peek(offset)
        if not char:
            return False
        return char == "_" or (char.isascii() and char.isalpha()) or not char.isascii()

    def is_name_char(self, offset: int = 0) -> bool:
        char = self.peek(offset)
        return bool(char) and (
            self.is_name_start(offset) or char.isdigit() or char == "-"
        )

    def at_ident(self) -> bool:
        if self.peek() == "-":
            return self.peek(1) == "-" or self.is_name_start(1) or self.is_escape(1)
        return self.is_name_start() or self.is_escape()

    def parse_ident(self) -> str:
        if not self.at_ident():
            self.error("expected an identifier")
        chars = []
        while True:
            if self.is_name_char():
                chars.append(self.peek())
                self.pos += 1
            elif self.is_escape():
                chars.append(self.consume_escape())
            else:
                return "".join(chars)

    def parse_string(self) -> str:
        quote = self.peek()
        self.pos += 1
        chars = []
        while True:
            char = self.peek()
            if char == "":
                self.error("unterminated string")
            elif char == quote:
                self.pos += 1
                return "".join(chars)
            elif char == "\n":
                self.error("newline in string")
            elif char == "\\":
                if self.peek(1) == "\n":
                    self.pos += 2
                elif self.peek(1) == "":
                    self.pos += 1
                else:
                    chars.append(self.consume_escape())
            else:
                chars.append(char)
                self.pos += 1

    def consume_escape(self) -> str:
        self.pos += 1  # backslash
        hex_digits = ""
        while (
            len(hex_digits) < 6
            and self.peek()
            and self.peek() in "0123456789abcdefABCDEF"
        ):
            hex_digits += self.peek()
            self.pos += 1
        if not hex_digits:
            char = self.peek()
            self.pos += 1
            return char
        if self.peek() and self.peek() in _WHITESPACE:
            self.pos += 1
        code_point = int(hex_digits, 16)
        if code_point == 0 or 0xD800 <= code_point <= 0xDFFF or code_point > 0x10FFFF:
            return "�"
        return chr(code_point)


# Matching


# Failure statuses for the matching loop, following the WebKit/Servo matcher.
# A compound that does not match is a sibling restart; a failure may have to
# back off as far as the nearest descendant combinator, and some failures mean
# no element at all can make the selector match.
_RESTART_SIBLING = 1
_RESTART_DESCENDANT = 2
_GLOBAL = 3


def _first_candidate(combinator: str, element):
    """The nearest element the combinator allows to the left, or ``None``."""
    if combinator in (" ", ">"):
        return element.parent_element
    return element.previous_element_sibling


def _next_candidate(combinator: str, candidate):
    """The next element to the left to try after ``candidate`` fails."""
    if combinator in (" ", ">"):
        return candidate.parent_element
    return candidate.previous_element_sibling


def _match_from(selector: ComplexSelector, index: int, element, cache) -> bool:
    """Match a complex selector right to left, without recursion.

    This is the standard WebKit/Servo backtracking algorithm. Each frame on
    the stack records a compound that already matched, the combinator to its
    left and the current candidate element further left. A failed compound
    carries a status that says how far to back off, so chains of descendant
    combinators cannot backtrack exponentially.

    ``cache`` is the inner-selector memo; it is only touched through
    :func:`_match_inner`, by logical pseudo-classes and the nesting selector.
    """
    compounds = selector.compounds
    combinators = selector.combinators
    stack = []
    current = element
    while True:
        if not _match_compound(compounds[index], current, cache):
            status = _RESTART_SIBLING
        elif index == 0:
            return True
        else:
            combinator = combinators[index - 1]
            candidate = _first_candidate(combinator, current)
            if candidate is not None:
                stack.append([index, combinator, candidate])
                index -= 1
                current = candidate
                continue
            status = _GLOBAL if combinator in (" ", ">") else _RESTART_DESCENDANT

        # Propagate the failure to the nearest frame that can retry.
        while True:
            if not stack:
                return False
            frame = stack[-1]
            frame_index, combinator, candidate = frame
            if status == _GLOBAL or combinator == "+":
                stack.pop()
                continue
            if combinator == ">":
                status = _RESTART_DESCENDANT
                stack.pop()
                continue
            if combinator == "~" and status == _RESTART_DESCENDANT:
                stack.pop()
                continue
            candidate = _next_candidate(combinator, candidate)
            if candidate is None:
                status = _GLOBAL if combinator == " " else _RESTART_DESCENDANT
                stack.pop()
                continue
            frame[2] = candidate
            index = frame_index - 1
            current = candidate
            break


def _heading_level(element):
    """The element's exposed heading level, or ``None`` when it has none.

    Only HTML ``h1`` to ``h6`` have a level for now; the ``headingoffset``
    attribute is ignored.
    """
    if not _is_html(element):
        return None
    return _HEADING_LEVELS.get(element.local_name)


def _same_type(first, second) -> bool:
    """Whether two elements have the same expanded name (namespace and local name)."""
    return first.local_name == second.local_name and _element_namespace(
        first
    ) == _element_namespace(second)


def _pseudo_class_state(element, name):
    """The element's answer from the state hook, or ``None`` for "use the default".

    ``pseudo_class_state`` (ADR 0014) is optional: an element without the
    method is a normal element, and a ``None`` return means the engine's
    default applies. State is read during matching and is not tracked, so
    results freeze into the caches like any other match: after a state change,
    start a new ``select``/``matches`` call, or a new ``StyleResolver``.
    """
    hook = getattr(element, "pseudo_class_state", None)
    if hook is None:
        return None
    return hook(name)


# The scoping root a memo dict is bound to. The value is a 1-tuple holding a
# strong reference to the root (or None), like every memo entry, so an absent
# record is distinguishable from a recorded "no scope".
_SCOPE_KEY = ("scope",)
_MULTI_SCOPE_KEY = ("multi-scope",)
_QUIRKS_KEY = ("quirks",)


def _bind_quirks(cache):
    """Record quirks mode on a memo dict, rejecting a non-empty no-quirks dict."""
    if _QUIRKS_KEY in cache:
        return
    if cache:
        raise ValueError(
            "a selector memo cannot be reused with a different quirks mode"
        )
    cache[_QUIRKS_KEY] = True


def _bind_scope(cache, scope):
    """Record the scoping root a memo dict is used with, once per dict.

    The top-level ``matches``/``select`` call of a selector that can read the
    root stores it under ``("scope",)``. Inner results that depend on
    ``:scope`` are memoized in the same dict, so it must never serve two
    different roots: a call whose ``scope`` differs from the recorded one
    raises ``ValueError``. A selector that cannot read the root never touches
    the record, because its result is the same under every root; the
    cascade's selectors without ``@scope`` are all like that, so its
    long-lived dict carries no record and the hot path pays no check.

    When ``_MULTI_SCOPE_KEY`` is set on the resolver's dict (only on pages
    with ``@scope``), ``_bind_scope`` updates ``_SCOPE_KEY`` instead of
    raising, and root-dependent memo entries include ``id(scope)`` in their
    key so entries from different roots never collide.
    """
    if _MULTI_SCOPE_KEY in cache:
        cache[_SCOPE_KEY] = (scope,)
        return
    record = cache.get(_SCOPE_KEY)
    if record is None:
        cache[_SCOPE_KEY] = (scope,)
        return
    if record[0] is not scope:
        raise ValueError("a selector memo cannot be reused with a different scope")


def _match_scope(element, cache) -> bool:
    """:scope's rule: the scoping root, or the tree root without one.

    Selectors 4: with no scoping root, ``:scope`` represents the root of the
    tree the element is in, as ``:root`` does.
    """
    record = cache.get(_SCOPE_KEY)
    if record is not None and record[0] is not None:
        return element is record[0]
    return element.parent_element is None


def _is_empty(element) -> bool:
    """:empty's default: no element children and no non-empty text.

    Comments do not count, and a ``template`` with contents is empty, because
    its contents are not children of the ``template`` element. Selectors 4
    would also allow document white space, but no browser ships that, so an
    element whose only text is white space is not empty here.
    """
    if next(iter(element.element_children()), None) is not None:
        return False
    text = getattr(element, "text_content", None)
    return text is None or text == ""


def _match_compound(compound: _Compound, element, cache) -> bool:
    if (
        compound.hover_active_quirk
        and cache.get(_QUIRKS_KEY)
        and not (
            _is_html(element)
            and element.local_name in _LINK_ELEMENTS
            and element.get_attribute("href") is not None
        )
    ):
        return False
    type_name = compound.type_name
    if type_name is not None and type_name != "*":
        type_name_case = compound.type_name_case
        if type_name_case == type_name:
            # A type name written lowercase needs no namespace check: an
            # HTML element compares its lowercased local name against it
            # and a foreign element its case-kept one, and both spellings
            # are this same text (ADR 0011).
            if element.local_name != type_name:
                return False
        elif _is_html(element):
            if element.local_name != type_name:
                return False
        elif element.local_name != type_name_case:
            return False
    namespace = compound.namespace
    if (
        namespace is not None
        and (getattr(element, "namespace_uri", "http://www.w3.org/1999/xhtml") or "")
        != namespace
    ):
        return False
    for item in compound.match_filters:
        if isinstance(item, _Nesting):
            if not _match_nesting(item, element, cache):
                return False
        elif not _match_filter(item, element, cache):
            return False
    return True


def _match_inner(selector: ComplexSelector, element, cache) -> bool:
    """Match a complex selector used as an inner selector, through the memo.

    ``cache`` is the inner-selector memo: its key is ``(id(selector),
    id(element))`` and its entry holds ``(result, selector, element)`` with
    strong references, so neither id can be reused while the entry exists.
    The lookup and store live here and nowhere else: ``matches`` never
    memoizes its own result, so the cascade can pass its long-lived dict
    without one entry per rule selector and candidate element (the resolver
    already caches each element's matched rules).
    """
    if not selector.memoize:
        return _match_from(selector, len(selector.compounds) - 1, element, cache)
    if selector.scoped and _MULTI_SCOPE_KEY in cache:
        scope = cache[_SCOPE_KEY][0]
        key = (id(selector), id(element), id(scope))
        entry = cache.get(key)
        if entry is not None:
            return entry[0]
        result = _match_from(selector, len(selector.compounds) - 1, element, cache)
        cache[key] = (result, selector, element, scope)
        return result
    key = (id(selector), id(element))
    entry = cache.get(key)
    if entry is not None:
        return entry[0]
    result = _match_from(selector, len(selector.compounds) - 1, element, cache)
    cache[key] = (result, selector, element)
    return result


def _match_nesting(nesting: _Nesting, element, cache) -> bool:
    """Match ``&``: the parent's selector list, or ``:scope`` without a parent.

    Only the parent items without a pseudo-element are tried, because the
    nesting selector cannot represent one (CSS Nesting §4); a parent list of
    pseudo-elements alone therefore matches nothing.
    """
    parents = nesting.match_parents
    if parents is None:
        # CSS Nesting: with no parent, & represents the same element as :scope.
        return _match_scope(element, cache)
    return any(_match_inner(selector, element, cache) for selector in parents)


def _match_has(items, element, cache) -> bool:
    """:has(): whether any relative item holds anchored at ``element``."""
    return any(_match_has_item(item, element, cache) for item in items)


def _scope_anchor(selector: ComplexSelector) -> _Compound | None:
    """The first compound without its ``:scope``, for an anchored argument.

    A ``:has()`` argument is anchored when its first compound requires the
    element to be the scoping root (``:scope``, or a ``&`` with no parent)
    and nothing else in the argument reads the root: ``:scope > X``,
    ``:scope X``, ``:scope + X``, ``:scope.a X ~ Y``. Returns that compound
    with the ``:scope`` removed, or ``None`` for any other argument.
    """
    first = selector.compounds[0]
    filters = []
    sources = []
    direct = False
    for item, source in zip(
        first.filters,
        first.filter_sources or (None,) * len(first.filters),
        strict=True,
    ):
        if (
            item.match_parents is None and item.scoped
            if isinstance(item, _Nesting)
            else item[0] == "scope"
        ):
            direct = True
        elif _filter_scoped(item):
            return None
        else:
            filters.append(item)
            sources.append(source)
    if not direct or any(_compound_scoped(c) for c in selector.compounds[1:]):
        return None
    return _Compound(
        first.type_name,
        tuple(filters),
        first.type_name_case,
        tuple(sources),
        first.hover_active_quirk,
    )


def _cached_scope_anchor(selector, cache):
    key = ("has-anchor", id(selector))
    entry = cache.get(key)
    if entry is None:
        entry = cache[key] = (_scope_anchor(selector), selector)
    return entry[0]


def _match_has_from_root(item, root, cache) -> bool:
    """Everything an anchored ``:has()`` item asks of the scoping root.

    ``root`` must match the first compound and have the rest of the argument
    below or after it. None of that reads the scoping root, so it is computed
    and memoized once per element however many roots and anchors ask.
    """
    selector = item[1]
    anchor = _cached_scope_anchor(selector, cache)
    return _match_compound(anchor, root, cache) and (
        len(selector.compounds) == 1 or _fill_has(item, 1, root, cache, None, None)
    )


def _depth_link(element, cache):
    """``(depth, parent link, jump link, element)``, memoized per element.

    Skew-binary jump pointers: the ancestor at any depth is found in
    O(log depth) steps, so asking whether one element is inside another does
    not walk the whole chain between them.
    """
    chain = []
    node = element
    link = None
    while node is not None:
        link = cache.get(("has-depth", id(node)))
        if link is not None:
            break
        chain.append(node)
        node = node.parent_element
    for node in reversed(chain):
        if link is None:
            link = (0, None, None, node)
        else:
            jump = link[2]
            if (
                jump is not None
                and jump[2] is not None
                and link[0] - jump[0] == jump[0] - jump[2][0]
            ):
                link = (link[0] + 1, link, jump[2], node)
            else:
                link = (link[0] + 1, link, link, node)
        cache[("has-depth", id(node))] = link
    return link


def _is_related(element, combinator, other, cache) -> bool:
    """Whether ``other`` is related to ``element`` by ``combinator``."""
    if combinator == ">":
        return other.parent_element is element
    if combinator == "+":
        return element.next_element_sibling is other
    if combinator == " ":
        depth = _depth_link(element, cache)[0]
        link = _depth_link(other, cache)
        if link[0] <= depth:
            return False
        while link[0] > depth:
            jump = link[2]
            link = jump if jump[0] >= depth else link[1]
        return link[3] is element
    parent = element.parent_element
    if other.parent_element is not parent or other is element:
        return False
    if parent is None:
        # The top level of a fragment: there is no position table.
        sibling = element.next_element_sibling
        while sibling is not None and sibling is not other:
            sibling = sibling.next_element_sibling
        return sibling is other
    return _nth_position(other, "nth-child", 1, 0, cache) > _nth_position(
        element, "nth-child", 1, 0, cache
    )


def _match_has_item(item, element, cache) -> bool:
    """Whether one :has() relative item holds anchored at ``element``.

    An item is ``(leading combinator, selector)``, the selector holding the
    rest: compounds ``C_0..C_(n-1)``, and for ``i >= 1`` the combinator
    ``c_i`` between ``C_(i-1)`` and ``C_i`` (``c_0`` is the leading one).
    Define, for every element:

    * ``P_i(F)``: ``C_i`` matches F, and either ``i == n-1`` or ``H_(i+1)(F)``;
    * ``H_i(E)``: an element related to E by ``c_i`` satisfies ``P_i``, that
      is ``any(P_i(C) for C in E's element children)`` for ``>``, the same
      with ``or H_i(C)`` for a descendant, ``P_i(N)`` for ``+`` and
      ``P_i(N) or H_i(N)`` for ``~``, N being the next element sibling.

    ``E:has(item)`` is ``H_0(E)``. Matching a complex selector only asks
    whether a chain of suitable elements exists, so this left-to-right
    order is exact, and no anchor parameter is needed anywhere: the anchor
    is not ``&`` and not ``:scope``, so those keep their outer meanings
    inside the item, and a ``template``'s contents are not its children.

    ``H_i(E)`` is stored under ``("has", id(item), i, id(E))``, every
    combinator's and not just the recursive ones, with strong references in
    the entry like every non-selector memo entry. A repeated lookup is then
    O(1), and one memo dict costs O(n x elements) per item: each
    ``(i, element)`` pair is computed once, and one computation looks at
    that element's children or its next sibling only. Trying every element
    of the anchor's subtree per anchor instead, right to left, would be
    quadratic whenever every element is a candidate.

    The fill never recurses: ``H_i`` for a descendant or ``~`` depends on
    the same ``H_i`` further down or to the right, and every ``P_i`` on
    ``H_(i+1)``, so a recursive fill would overflow the stack on a deep
    chain or a long sibling list. Frames are ``[index, element, terms]``
    lists; one with ``terms`` set has been expanded, and its compound
    matches are kept in ``terms`` rather than run again at compute time.
    Dependencies point only at children, next siblings or a higher index,
    so they cannot cycle. (The 5b/5c ``_states`` fills use the same
    pattern, in the other direction.)

    An argument that reads the scoping root would need ``H_i`` per root, which
    is quadratic when every element is one. When the only reader is a
    ``:scope`` in the first compound (:func:`_scope_anchor`), the root is the
    only element that compound can be, so ``H_0(E)`` is "the root is related
    to E by ``c_0``, and ``P_0`` holds there without the ``:scope``": nothing
    in ``P_0`` depends on the root, and no entry is keyed by it.
    """
    selector = item[1]
    if selector.scoped:
        record = cache.get(_SCOPE_KEY)
        if (
            record is not None
            and record[0] is not None
            and _cached_scope_anchor(selector, cache) is not None
        ):
            root = record[0]
            return _is_related(element, item[0], root, cache) and _match_has_from_root(
                item, root, cache
            )
    if selector.scoped and _MULTI_SCOPE_KEY in cache:
        scope = cache[_SCOPE_KEY][0]
        return _fill_has(item, 0, element, cache, id(scope), scope)
    return _fill_has(item, 0, element, cache, None, None)


def _fill_has(item, start, element, cache, scope_id, scope) -> bool:
    """``H_start(element)`` of :func:`_match_has_item`'s definitions."""
    selector = item[1]
    compounds = selector.compounds
    last = len(compounds) - 1
    item_id = id(item)
    anchor_key = (
        ("has", item_id, start, id(element))
        if scope_id is None
        else ("has", item_id, start, id(element), scope_id)
    )
    entry = cache.get(anchor_key)
    if entry is not None:
        return entry[0]
    stack = [[start, element, None]]
    while stack:
        frame = stack.pop()
        index, anchor, terms = frame
        key = (
            ("has", item_id, index, id(anchor))
            if scope_id is None
            else ("has", item_id, index, id(anchor), scope_id)
        )
        if cache.get(key) is not None:
            continue  # a duplicate frame: another copy already computed it
        combinator = item[0] if index == 0 else selector.combinators[index - 1]
        if terms is None:
            compound = compounds[index]
            if combinator in (" ", ">"):
                targets = list(anchor.element_children())
            else:
                sibling = anchor.next_element_sibling
                targets = [sibling] if sibling is not None else []
            terms = [
                (target, _match_compound(compound, target, cache)) for target in targets
            ]
            frame[2] = terms
            missing = []
            if combinator in (" ", "~"):
                # The term is P_i(T) or H_i(T), so H_i(T) is needed for every
                # target, even one whose compound did not match.
                for target, matched in terms:
                    tkey = (
                        ("has", item_id, index, id(target))
                        if scope_id is None
                        else ("has", item_id, index, id(target), scope_id)
                    )
                    if tkey not in cache:
                        missing.append([index, target, None])
                    if matched and index < last:
                        nkey = (
                            ("has", item_id, index + 1, id(target))
                            if scope_id is None
                            else ("has", item_id, index + 1, id(target), scope_id)
                        )
                        if nkey not in cache:
                            missing.append([index + 1, target, None])
            else:
                for target, matched in terms:
                    if matched and index < last:
                        nkey = (
                            ("has", item_id, index + 1, id(target))
                            if scope_id is None
                            else ("has", item_id, index + 1, id(target), scope_id)
                        )
                        if nkey not in cache:
                            missing.append([index + 1, target, None])
            if missing:
                stack.append(frame)
                stack.extend(missing)
                continue
        # Every dependency is in the memo: compute the frame.
        value = False
        for target, matched in terms:
            if matched and (
                index == last
                or cache[
                    ("has", item_id, index + 1, id(target))
                    if scope_id is None
                    else ("has", item_id, index + 1, id(target), scope_id)
                ][0]
            ):
                value = True
                break
            if (
                combinator in (" ", "~")
                and cache[
                    ("has", item_id, index, id(target))
                    if scope_id is None
                    else ("has", item_id, index, id(target), scope_id)
                ][0]
            ):
                value = True
                break
        cache[key] = (
            (value, anchor, item) if scope_id is None else (value, anchor, item, scope)
        )
    return cache[anchor_key][0]


def _match_filter(item: tuple, element, cache) -> bool:
    match item:
        case ("id", value):
            # An exact match is a quirks-mode match too, so the mode is
            # read only after it fails: no-quirks matching pays nothing.
            actual = element.get_attribute("id")
            if actual == value:
                return True
            return (
                actual is not None
                and _QUIRKS_KEY in cache
                and _ascii_lower(actual) == _ascii_lower(value)
            )
        case ("class", value):
            actual = element.get_attribute("class")
            if not actual:
                return False
            if value in split_ascii_whitespace(actual):
                return True
            return _QUIRKS_KEY in cache and _ascii_lower(
                value
            ) in split_ascii_whitespace(_ascii_lower(actual))
        case ("attr", name, name_case, operator, value, case_insensitive):
            # HTML attribute names are lowercase, foreign ones keep their case.
            actual = element.get_attribute(name if _is_html(element) else name_case)
            return _match_attribute(actual, operator, value, case_insensitive)
        case ("nth", kind, a, b):
            position = _nth_position(element, kind, a, b, cache)
            return position is not None and _nth_matches(a, b, position)
        case ("only", "child"):
            return (
                element.previous_element_sibling is None
                and element.next_element_sibling is None
            )
        case ("only", "type"):
            return (
                _nth_position(element, "nth-of-type", 0, 1, cache) == 1
                and _nth_position(element, "nth-last-of-type", 0, 1, cache) == 1
            )
        case ("root",):
            return element.parent_element is None
        case ("link",):
            return (
                _is_html(element)
                and element.local_name in _LINK_ELEMENTS
                and element.get_attribute("href") is not None
            )
        case ("visited",):
            # There is no browsing history in the engine yet.
            return False
        case ("state", name):
            # Interaction state is the host's to answer; the default is false.
            answer = _pseudo_class_state(element, name)
            return answer is not None and bool(answer)
        case ("pseudo-state", name):
            # A user action pseudo-class after a pseudo-element describes the
            # pseudo-element's own state (Selectors 4 §3.6.3), which the
            # ``pseudo_class_state`` hook cannot report: it answers for real
            # elements. There is no model for it yet, so it never matches;
            # the pseudo-element and its state are both real to a future
            # renderer that asks for them.
            return False
        case ("defined",):
            answer = _pseudo_class_state(element, "defined")
            if answer is not None:
                return bool(answer)
            return is_defined(element)
        case ("open",):
            answer = _pseudo_class_state(element, "open")
            if answer is not None:
                return bool(answer)
            return is_open(element)
        case ("form", name):
            answer = _pseudo_class_state(element, name)
            if answer is not None:
                return bool(answer)
            return form_state(name, element, cache)
        case ("heading", levels):
            level = _heading_level(element)
            return level is not None and (levels is None or level in levels)
        case ("not", selectors):
            return not any(
                _match_inner(selector, element, cache) for selector in selectors
            )
        case ("is" | "where", selectors):
            return any(_match_inner(selector, element, cache) for selector in selectors)
        case ("ns", uri):
            return uri is None or (_element_namespace(element) or "") == uri
        case ("ns-attr", name, name_case, operator, value, insensitive, _, uri):
            local = name if _is_html(element) else name_case
            return any(
                _match_attribute(actual, operator, value, insensitive)
                for actual in _namespaced_attributes(element, uri, local)
            )
        case ("never", _, _):
            return False
        case ("webkit-any", selectors):
            return any(_match_inner(selector, element, cache) for selector in selectors)
        case ("media", name):
            answer = _pseudo_class_state(element, name)
            if answer is not None:
                return bool(answer)
            return (
                _is_html(element)
                and element.local_name in _MEDIA_ELEMENTS
                and (name == "paused" or element.get_attribute("muted") is not None)
            )
        case ("custom-state", name):
            return bool(_pseudo_class_state(element, f"state({name})"))
        case ("lang", ranges):
            return matches_language(element, ranges, cache)
        case ("dir", direction):
            direction = _ascii_lower(direction)
            if direction not in ("ltr", "rtl"):
                return False
            return directionality(element, cache) == direction
        # The 5c and 5d filters sit at the end, so the hot filters above keep
        # their position in the case chain.
        case ("nth-of", kind, a, b, selectors_):
            if not _match_of_list(selectors_, element, cache):
                return False
            position = _nth_of_position(element, kind, a, b, selectors_, cache)
            return position is not None and _nth_matches(a, b, position)
        case ("scope",):
            return _match_scope(element, cache)
        case ("empty",):
            return _is_empty(element)
        case ("has", items):
            return _match_has(items, element, cache)
    raise AssertionError(f"unknown selector filter {item!r}")


_XML_NAMESPACE_PREFIXES = {
    "http://www.w3.org/1999/xlink": "xlink",
    "http://www.w3.org/XML/1998/namespace": "xml",
    "http://www.w3.org/2000/xmlns/": "xmlns",
}


def _namespaced_attributes(element, uri, name):
    """The values of the attributes called ``name`` in namespace ``uri``.

    ``uri`` ``None`` means any namespace. A tree that says which namespace an
    attribute is in (``attributes`` with ``attribute_namespace_uri``, or
    ``get_attribute_ns``) is asked; otherwise the parser's conventional
    ``xlink:``, ``xml:`` and ``xmlns:`` names on foreign elements stand for
    their namespaces.
    """
    if uri is None:
        value = element.get_attribute(name)
        if value is not None:
            yield value
        attributes = getattr(element, "attributes", None)
        namespace_of = getattr(element, "attribute_namespace_uri", None)
        if attributes is not None and namespace_of is not None:
            for qualified, value in attributes.items():
                if namespace_of(qualified) and qualified.rpartition(":")[2] == name:
                    yield value
            return
        for other in _XML_NAMESPACE_PREFIXES:
            yield from _namespaced_attributes(element, other, name)
        return
    getter = getattr(element, "get_attribute_ns", None)
    if getter is not None:
        value = getter(uri, name)
    else:
        prefix = _XML_NAMESPACE_PREFIXES.get(uri)
        if prefix is None or _is_html(element):
            return
        value = element.get_attribute(f"{prefix}:{name}")
    if value is not None:
        yield value


def _without_implied_namespace(compound: _Compound) -> _Compound:
    """``compound`` without a default namespace nothing was written for."""
    if compound.type_name is not None or not compound.filters:
        return compound
    first = compound.filters[0]
    if isinstance(first, _Nesting) or first[0] != "ns":
        return compound
    if compound.filter_sources[0] is not None:
        return compound
    return _Compound(None, compound.filters[1:], None, compound.filter_sources[1:])


def _match_attribute(actual, operator, value, case_insensitive) -> bool:
    if actual is None:
        return False
    if operator is None:
        return True
    if case_insensitive:
        actual, value = _ascii_lower(actual), _ascii_lower(value)
    match operator:
        case "=":
            return actual == value
        case "~=":
            return (
                bool(value)
                and not _ASCII_WHITESPACE.search(value)
                and value in split_ascii_whitespace(actual)
            )
        case "|=":
            return actual == value or actual.startswith(value + "-")
        case "^=":
            return bool(value) and actual.startswith(value)
        case "$=":
            return bool(value) and actual.endswith(value)
        case "*=":
            return bool(value) and value in actual
    raise AssertionError(f"unknown attribute operator {operator!r}")


# How many sibling steps _nth_position walks directly before it switches to a
# position table. 32 keeps the common cases (first, last, small b) untouched.
_NTH_WALK_LIMIT = 32


def _nth_position(element, kind, a, b, cache):
    """1-based index of ``element`` among its siblings, as an ``:nth-*``
    pseudo-class counts it, or ``None`` when the position cannot match.

    ``a`` and ``b`` are the pseudo-class's An+B values. With ``a <= 0`` only
    positions up to ``b`` can match, so the walk stops as soon as it passes
    ``b`` (``:first-child`` costs one step). Otherwise the walk gives up after
    :data:`_NTH_WALK_LIMIT` siblings and, when the element has a parent
    element, reads a position table from ``cache`` instead of walking the whole
    list: ``:nth-*`` over one list is then linear, not quadratic. A huge ``b``
    with ``a <= 0`` (``-n+1000000``) also reaches the table, because the early
    stop would never trigger. Without a parent element (the root, or children
    of a fragment) the plain walk is kept.
    """
    from_end = "last" in kind
    of_type = kind.endswith("of-type")
    parent = element.parent_element
    position = 1
    sibling = (
        element.next_element_sibling if from_end else element.previous_element_sibling
    )
    steps = 0
    while sibling is not None:
        if not of_type or _same_type(sibling, element):
            position += 1
            if a <= 0 and position > b:
                return None
        steps += 1
        if steps >= _NTH_WALK_LIMIT and parent is not None:
            return _nth_table_position(element, kind, parent, cache)
        sibling = (
            sibling.next_element_sibling
            if from_end
            else sibling.previous_element_sibling
        )
    return position


def _nth_table_position(element, kind, parent, cache):
    """The element's position from the parent's position table in ``cache``."""
    key = ("nth", kind, id(parent))
    table = cache.get(key)
    if table is None:
        table = _build_nth_table(parent, kind)
        cache[key] = table
    return table[0].get(id(element))


def _build_nth_table(parent, kind):
    """Positions of every child element of ``parent``, as ``kind`` counts them.

    The table is built in one pass over ``parent.element_children()`` and is
    reused for all of that parent's children. The entry holds strong
    references to the parent and a tuple of the children, so neither id can be
    reused while the entry is in the cache. The key is a 3-tuple with a
    string first item, so it cannot collide with the memo's ``(id, id)``
    selector entries.
    """
    from_end = "last" in kind
    of_type = kind.endswith("of-type")
    children = list(parent.element_children())
    positions = {}
    if of_type:
        # The -of-type kinds count per expanded name, as _same_type compares.
        totals = {}
        for child in children:
            name = (_element_namespace(child), child.local_name)
            totals[name] = totals.get(name, 0) + 1
        seen = {}
        for child in children:
            name = (_element_namespace(child), child.local_name)
            seen[name] = seen.get(name, 0) + 1
            positions[id(child)] = (
                totals[name] - seen[name] + 1 if from_end else seen[name]
            )
    elif from_end:
        total = len(children)
        for index, child in enumerate(children):
            positions[id(child)] = total - index
    else:
        for index, child in enumerate(children):
            positions[id(child)] = index + 1
    return (positions, parent, tuple(children))


def _match_of_list(selectors_, element, cache) -> bool:
    """Whether ``element`` matches one selector of an ``of S`` list."""
    return any(_match_inner(selector, element, cache) for selector in selectors_)


def _nth_of_position(element, kind, a, b, selectors_, cache):
    """1-based index of ``element`` among the siblings that match ``S``.

    Like :func:`_nth_position`: with ``a <= 0`` the walk stops once the
    position passes ``b``, and otherwise it gives up after
    :data:`_NTH_WALK_LIMIT` siblings and reads a position table keyed by the
    parent and the ``S`` tuple. A table that already exists is read before
    the walk: ``of S`` positions are recomputed at every level of a nested
    ``of S`` and for every element of a long sibling list, and walking 32
    siblings for each would make deep nesting quadratic. The steps count
    every sibling walked, matching or not; the position counts only the
    matching ones. Without a parent element the plain walk is kept.
    """
    parent = element.parent_element
    if parent is not None:
        key = _nth_of_key(kind, selectors_, parent, cache)
        table = cache.get(key)
        if table is not None:
            return table[0].get(id(element))
    from_end = "last" in kind
    position = 1
    sibling = (
        element.next_element_sibling if from_end else element.previous_element_sibling
    )
    steps = 0
    while sibling is not None:
        if _match_of_list(selectors_, sibling, cache):
            position += 1
            if a <= 0 and position > b:
                return None
        steps += 1
        if steps >= _NTH_WALK_LIMIT and parent is not None:
            return _nth_of_table_position(element, kind, selectors_, parent, cache)
        sibling = (
            sibling.next_element_sibling
            if from_end
            else sibling.previous_element_sibling
        )
    return position


def _nth_of_key(kind, selectors_, parent, cache):
    if _MULTI_SCOPE_KEY in cache and any(s.scoped for s in selectors_):
        return ("nth-of", kind, id(selectors_), id(parent), id(cache[_SCOPE_KEY][0]))
    return ("nth-of", kind, id(selectors_), id(parent))


def _nth_of_table_position(element, kind, selectors_, parent, cache):
    """The element's position from the parent's ``of S`` table in ``cache``."""
    key = _nth_of_key(kind, selectors_, parent, cache)
    table = cache.get(key)
    if table is None:
        table = _build_nth_of_table(parent, kind, selectors_, cache)
        cache[key] = table
    return table[0].get(id(element))


def _build_nth_of_table(parent, kind, selectors_, cache):
    """Positions of the children of ``parent`` that match ``S``, as ``kind`` counts them.

    Built in one pass over ``parent.element_children()``, with ``S`` matched
    through the memo, and reused for every child of that parent under the same
    ``S``. The entry holds strong references to the parent, the children
    tuple and the ``S`` tuple, so no id can be reused while it exists.
    """
    from_end = "last" in kind
    children = tuple(parent.element_children())
    positions = {}
    position = 0
    for child in reversed(children) if from_end else children:
        if _match_of_list(selectors_, child, cache):
            position += 1
            positions[id(child)] = position
    if _MULTI_SCOPE_KEY in cache and any(s.scoped for s in selectors_):
        return (positions, parent, children, selectors_, cache[_SCOPE_KEY][0])
    return (positions, parent, children, selectors_)


def _nth_matches(a: int, b: int, position: int) -> bool:
    """Whether position == a*n + b for some integer n >= 0."""
    if a == 0:
        return position == b
    offset = position - b
    return offset % a == 0 and offset // a >= 0


def _compound_specificity(compound: _Compound) -> tuple[int, int, int]:
    a = b = c = 0
    if compound.type_name not in (None, "*"):
        c += 1
    for item in compound.filters:
        if isinstance(item, _Nesting):
            sa, sb, sc = item.specificity
            a, b, c = a + sa, b + sb, c + sc
            continue
        kind = item[0]
        if kind == "id":
            a += 1
        elif kind in ("not", "is"):
            # An empty forgiving list is valid and matches nothing; its
            # specificity is zero, like :where().
            sa, sb, sc = max(
                (selector.specificity for selector in item[1]), default=(0, 0, 0)
            )
            a, b, c = a + sa, b + sb, c + sc
        elif kind == "nth-of":
            sa, sb, sc = max(
                (selector.specificity for selector in item[4]), default=(0, 0, 0)
            )
            a, b, c = a + sa, b + 1 + sb, c + sc
        elif kind == "has":
            # :has() takes the specificity of its most specific argument, as
            # :is() does; the implicit anchor adds nothing.
            sa, sb, sc = max(
                (selector.specificity for _, selector in item[1]), default=(0, 0, 0)
            )
            a, b, c = a + sa, b + sb, c + sc
        elif kind == "never":
            # :host is a pseudo-class; a shadow pseudo-element only adds its
            # argument, the pseudo-element itself being counted already.
            if item[1] != "pseudo":
                b += 1
            if item[2] is not None:
                sa, sb, sc = item[2].specificity
                a, b, c = a + sa, b + sb, c + sc
        elif kind not in ("where", "ns"):
            b += 1
    return (a, b, c)


def _compound_depth(compound: _Compound) -> int:
    """The deepest logical pseudo-class, ``:has()``, ``of S`` or nesting level."""
    depth = 0
    for item in compound.filters:
        if isinstance(item, _Nesting):
            item_depth = item.depth
        elif item[0] in _LOGICAL_FUNCTIONS:
            item_depth = 1 + max((selector.depth for selector in item[1]), default=0)
        elif item[0] == "nth-of":
            item_depth = 1 + max((selector.depth for selector in item[4]), default=0)
        elif item[0] == "has":
            item_depth = 1 + max((selector.depth for _, selector in item[1]), default=0)
        elif item[0] == "webkit-any":
            item_depth = 1 + max(selector.depth for selector in item[1])
        elif item[0] == "never" and item[2] is not None:
            item_depth = 1 + item[2].depth
        else:
            continue
        depth = max(depth, item_depth)
    return depth


def _filter_scoped(item) -> bool:
    """Whether one filter item can depend on the scoping root."""
    if isinstance(item, _Nesting):
        return item.scoped
    return (
        item[0] == "scope"
        or (
            item[0] in _LOGICAL_FUNCTIONS
            and any(selector.scoped for selector in item[1])
        )
        or (item[0] == "nth-of" and any(selector.scoped for selector in item[4]))
        or (item[0] == "has" and any(selector.scoped for _, selector in item[1]))
        or (item[0] == "webkit-any" and any(s.scoped for s in item[1]))
    )


def _compound_scoped(compound: _Compound) -> bool:
    """Whether one compound's result can depend on the scoping root.

    Only ``:scope`` and a nesting selector can read the root, directly or
    through the selectors inside a logical pseudo-class, an ``of S`` list or
    a ``:has()`` argument. A selector with no scoped compound matches the same
    elements under every scoping root, so its top-level ``matches`` can skip
    the memo dict's scope record, which keeps the cascade's hot path free of
    the check.
    """
    return any(_filter_scoped(item) for item in compound.filters)
