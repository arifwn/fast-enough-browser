"""CSS selector parsing and matching.

Supported: type and universal selectors, ``#id``, ``.class``, attribute selectors
(``[a]``, ``=``, ``~=``, ``|=``, ``^=``, ``$=``, ``*=``, with the ``i``/``s`` flags),
the descendant, child (``>``), next-sibling (``+``) and subsequent-sibling (``~``)
combinators, selector lists, and the pseudo-classes ``:root``, ``:scope``,
``:empty``, ``:first-child``, ``:last-child``, ``:only-child``,
``:first-of-type``, ``:last-of-type``, ``:only-of-type``, ``:nth-child()``,
``:nth-last-child()``, ``:nth-of-type()``, ``:nth-last-of-type()``,
``:nth-child(An+B of S)`` and ``:nth-last-child(An+B of S)``, ``:not()``,
``:is()``, ``:where()``, ``:link``,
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
``:nth-child()`` counts one level like them. A deeper selector raises
``SelectorError``, so the selector parser's recursion stays bounded and a
hostile stylesheet cannot crash it. This is an implementation limit, like the
ones browsers have; it is far past any real-world selector.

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
well when there is one), and the per-element ancestor-chain answers of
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
element is in"). The root is stored in the memo dict under the private
``("scope",)`` key by the top-level call of a selector that can read it (one
containing ``:scope`` or a nesting selector), not threaded through every
match, so inner results that depend on it are memoized normally, but one
dict must never serve two different roots: a call whose ``scope`` differs
from the recorded one raises ``ValueError``. A selector that cannot read the
root skips the record, because its result is the same under every root; the
cascade's selectors are all like that, so its long-lived dict carries no
record. ``dom`` passes the element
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

``:heading`` matches HTML ``h1`` to ``h6``. The heading level is the digit of
the element's tag name. The HTML ``headingoffset`` attribute changes the
exposed heading level but is ignored for now.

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

Anything else (pseudo-elements, namespaces, other pseudo-classes such as
``:valid``, ``:indeterminate``, ``:state()``, ``:dir()``, ``:lang()``,
``:has()`` and the media states) raises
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
- ``pseudo_class_state(name)`` (optional): the state hook described above;
  an element without it is a normal element,
- ``text_content`` (optional): concatenated text, used by ``:placeholder-shown``
  on ``textarea`` elements and by ``:empty``; missing means the default (not
  shown for the former, empty for the latter).

Type selectors and attribute selector names are ASCII case-insensitive against HTML
elements and case-sensitive against foreign (SVG and MathML) elements. Namespace
prefixes such as ``svg|rect`` are not supported.
"""

import functools
import re
from dataclasses import dataclass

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

__all__ = [
    "ComplexSelector",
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
}

# HTML elements that are hyperlinks when they have an href attribute.
_LINK_ELEMENTS = frozenset({"a", "area"})
# HTML heading elements and the heading level each exposes.
_HEADING_LEVELS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_HEADING_INTEGER = re.compile(r"[+-]?[0-9]+")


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


class _Nesting:
    """The ``&`` nesting selector.

    ``parents`` is the parent rule's tuple of complex selectors, or ``None``
    when there is no parent (a top-level ``&``, which means ``:scope``).
    ``specificity``, ``depth`` and ``scoped`` are computed once, from the
    parent list, so repr, equality, hashing and specificity never walk into
    the parent. The object compares and hashes by identity, which keeps a
    deeply nested (or shared) parent DAG from expanding structurally.
    """

    __slots__ = ("depth", "parents", "scoped", "specificity")

    def __init__(self, parents, specificity, depth, scoped):
        self.parents = parents
        self.specificity = specificity
        self.depth = depth
        self.scoped = scoped

    def __repr__(self):
        return "&"


@dataclass(frozen=True, slots=True)
class ComplexSelector:
    """Compound selectors joined by combinators, e.g. ``ul > li.done``.

    ``specificity``, ``memoize``, ``depth`` and ``keys`` are filled in by
    ``__post_init__`` so they are computed once, never walked again on every
    access (``functools`` cached properties do not work on slotted dataclasses).
    ``depth`` is the deepest logical pseudo-class or nesting level in the
    selector, without counting the selectors an ``&`` refers to.
    """

    compounds: tuple[_Compound, ...]
    combinators: tuple[str, ...]  # combinators[i] sits between compounds[i] and [i+1]
    specificity: tuple[int, int, int] = (0, 0, 0)
    memoize: bool = False
    depth: int = 0
    keys: tuple[tuple[str, str], ...] = ()
    scoped: bool = False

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
                    item[0] in _LOGICAL_FUNCTIONS
                    and any(selector.memoize for selector in item[1])
                ) or item[0] == "nth-of":
                    # An of S filter is expensive to evaluate (sibling walks
                    # and position tables, recursively through S), so a
                    # compound with one is always worth memoizing, even a
                    # single-compound one.
                    memoize = True
            if nesting_count > 1:
                memoize = True
            depth = max(depth, _compound_depth(compound))
        object.__setattr__(self, "specificity", (a, b, c))
        object.__setattr__(self, "memoize", memoize)
        object.__setattr__(self, "depth", depth)
        object.__setattr__(self, "keys", self._compute_keys())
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

    def matches(self, element, cache=None, *, scope=None) -> bool:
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
        """
        if cache is None:
            cache = {}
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
        keys. The cascade indexes a selector under its first key, or in the
        universal bucket when there is none.

        When the rightmost compound contains a bare ``&`` and the parent list
        has exactly one complex selector, that parent's keys follow the
        compound's own: ``&`` can only match elements in the parent's
        rightmost bucket. A multi-selector parent adds nothing.
        """
        return self.keys


class Selector:
    """A compiled selector list. Create one with ``compile()``."""

    __slots__ = ("scoped", "selectors", "text")

    def __init__(self, text: str, selectors: tuple[ComplexSelector, ...]):
        self.text = text
        self.selectors = selectors
        self.scoped = any(selector.scoped for selector in selectors)

    def __repr__(self):
        return f"<Selector {self.text!r}>"

    def matches(self, element, cache=None, *, scope=None) -> bool:
        """Return whether ``element`` matches any selector in the list.

        ``cache`` is passed to the inner selectors; one dict may be shared
        across elements of the same tree. Without it, a fresh dict is used.
        ``scope`` is the scoping root for ``:scope`` and a top-level ``&``;
        a selector that can read the root stores it in ``cache``, so the
        same dict cannot be reused with a different root (``ValueError``).
        Only inner selectors (behind ``:is()``-like pseudo-classes or ``&``)
        are memoized; the list's own result is never stored.
        """
        if cache is None:
            cache = {}
        if self.scoped:
            _bind_scope(cache, scope)
        return any(
            _match_from(selector, len(selector.compounds) - 1, element, cache)
            for selector in self.selectors
        )

    def select(self, root, *, scope=None):
        """Yield matching descendants of ``root`` (not ``root`` itself) in document order.

        ``scope`` is the scoping root element for ``:scope`` and a top-level
        ``&``, or ``None`` when there is none: ``document.querySelector`` and
        an element's own queries differ that way. One memo dict serves the
        whole traversal; a selector that can read the root binds it once.
        """
        cache = {}
        if self.scoped:
            _bind_scope(cache, scope)
        stack = list(reversed(list(root.element_children())))
        while stack:
            element = stack.pop()
            if any(
                _match_from(selector, len(selector.compounds) - 1, element, cache)
                for selector in self.selectors
            ):
                yield element
            stack.extend(reversed(list(element.element_children())))


@functools.lru_cache(maxsize=512)
def compile(text: str, *, strict: bool = False) -> Selector:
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
    """
    return Selector(text, tuple(_Parser(text, strict=strict).parse()))


def compile_relative(text: str, parent) -> Selector:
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
    parser_ = _Parser(text, parent=parent, relative=True)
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
        self, text: str, *, parent=None, relative: bool = False, strict: bool = False
    ):
        self.text = text
        self.pos = 0
        self.depth = 0
        self.relative = relative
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

    def parse(self) -> list[ComplexSelector]:
        return self.parse_selector_list(stop="")

    def nesting(self) -> _Nesting:
        """The shared ``&`` filter for this parse, built on first use."""
        if self.nesting_filter is None:
            self.nesting_filter = _Nesting(
                self.parent_selectors,
                self.parent_specificity,
                self.parent_depth + 1,
                self.parent_scoped,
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
        parsed on its own; one that fails to parse, or that does not end
        exactly at that boundary, is dropped, and the remaining items form the
        list, which may be empty (Selectors 4 §16.1). ``_DepthError`` is
        re-raised, never forgiven, so the nesting limit keeps bounding the
        parser. Parser state a failed item may have changed is restored: in
        particular ``saw_nesting``, so a dropped ``&`` does not decide whether
        a relative item gets an implicit one.
        """
        selectors = []
        while True:
            self.skip_whitespace()
            start = self.pos
            saved_nesting = self.saw_nesting
            try:
                selectors.append(self.parse_complex())
            except _DepthError:
                raise
            except SelectorError:
                self.pos = start
                self._find_item_end()
                self.saw_nesting = saved_nesting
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
            )
        selector = self.parse_complex()
        if self.saw_nesting:
            return selector
        compound = _Compound(None, (self.nesting(),))
        return ComplexSelector(
            (compound, *selector.compounds),
            (" ", *selector.combinators),
        )

    def parse_complex(self) -> ComplexSelector:
        compounds = [self.parse_compound()]
        combinators = []
        while True:
            had_whitespace = self.skip_whitespace()
            char = self.peek()
            if char and char in ">+~":
                self.pos += 1
                self.skip_whitespace()
                combinators.append(char)
            elif had_whitespace and char and char not in ",)":
                combinators.append(" ")
            else:
                break
            compounds.append(self.parse_compound())
        return ComplexSelector(tuple(compounds), tuple(combinators))

    def parse_compound(self) -> _Compound:
        type_name = type_name_case = None
        if self.peek() == "*":
            self.pos += 1
            type_name = "*"
        elif self.at_ident():
            type_name_case = self.parse_ident()
            type_name = type_name_case.lower()

        filters = []
        while True:
            char = self.peek()
            if char == "#":
                self.pos += 1
                filters.append(("id", self.parse_ident()))
            elif char == ".":
                self.pos += 1
                filters.append(("class", self.parse_ident()))
            elif char == "[":
                filters.append(self.parse_attribute())
            elif char == ":":
                filters.append(self.parse_pseudo())
            elif char == "&":
                self.pos += 1
                filters.append(self.nesting())
                self.saw_nesting = True
            elif char == "|":
                self.error("namespaces are not supported")
            else:
                break

        if type_name is None and not filters:
            self.error("expected a selector")
        return _Compound(type_name, tuple(filters), type_name_case)

    def parse_attribute(self) -> tuple:
        self.pos += 1  # [
        self.skip_whitespace()
        name_case = self.parse_ident()
        name = name_case.lower()
        self.skip_whitespace()
        char = self.peek()
        if char == "]":
            self.pos += 1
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
            flag = self.parse_ident().lower()
            if flag not in ("i", "s"):
                self.error(f"unknown attribute selector flag {flag!r}")
            case_insensitive = flag == "i"
            self.skip_whitespace()

        if self.peek() != "]":
            self.error("expected ']'")
        self.pos += 1
        return ("attr", name, name_case, operator, value, case_insensitive)

    def parse_pseudo(self) -> tuple:
        self.pos += 1  # :
        if self.peek() == ":":
            self.error("pseudo-elements are not supported")
        name = self.parse_ident().lower()

        if self.peek() != "(":
            if name in _SIMPLE_PSEUDO_CLASSES:
                return _SIMPLE_PSEUDO_CLASSES[name]
            self.error(f"unsupported pseudo-class ':{name}'")

        self.pos += 1  # (
        if name == "heading":
            levels = self.parse_heading_levels()
            self.pos += 1  # )
            return ("heading", levels)
        if name in _LOGICAL_FUNCTIONS:
            if self.depth >= MAX_NESTING_DEPTH:
                self.depth_error(
                    f"logical pseudo-classes and 'of' lists nest deeper than "
                    f"{MAX_NESTING_DEPTH}"
                )
            self.depth += 1
            outer_relative = self.relative
            self.relative = False
            try:
                if name in ("is", "where") and not self.strict:
                    selectors_ = self.parse_forgiving_list()
                else:
                    selectors_ = self.parse_selector_list(stop=")")
            finally:
                self.relative = outer_relative
                self.depth -= 1
            self.pos += 1  # )
            return (name, tuple(selectors_))
        if name in _NTH_FUNCTIONS:
            return self.parse_nth(name)
        self.error(f"unsupported pseudo-class ':{name}()'")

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
            levels.append(int(part))
        return frozenset(levels)

    def _at_keyword(self, word: str) -> bool:
        """Whether the input at the position is the ident ``word``.

        The characters must equal ``word`` ASCII-case-insensitively, and the
        character after them must not be a name character, so ``ofx`` is not
        the keyword ``of``.
        """
        end = self.pos + len(word)
        if self.text[self.pos : end].lower() != word:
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
            a, b = 0, int(match["int"])
        else:
            a = {"": 1, "+": 1, "-": -1}.get(match["a"])
            if a is None:
                a = int(match["a"])
            b = int(match["b"] or 0)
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
            self.relative = False
            try:
                selectors_ = self.parse_selector_list(stop=")")
            finally:
                self.relative = outer_relative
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


def _bind_scope(cache, scope):
    """Record the scoping root a memo dict is used with, once per dict.

    The top-level ``matches``/``select`` call of a selector that can read the
    root stores it under ``("scope",)``. Inner results that depend on
    ``:scope`` are memoized in the same dict, so it must never serve two
    different roots: a call whose ``scope`` differs from the recorded one
    raises ``ValueError``. A selector that cannot read the root never touches
    the record, because its result is the same under every root; the
    cascade's selectors are all like that, so its long-lived dict carries no
    record and the hot path pays no check.
    """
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
    type_name = compound.type_name
    if type_name not in (None, "*"):
        if _is_html(element):
            if element.local_name != type_name:
                return False
        elif element.local_name != compound.type_name_case:
            return False
    for item in compound.filters:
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
    key = (id(selector), id(element))
    entry = cache.get(key)
    if entry is not None:
        return entry[0]
    result = _match_from(selector, len(selector.compounds) - 1, element, cache)
    cache[key] = (result, selector, element)
    return result


def _match_nesting(nesting: _Nesting, element, cache) -> bool:
    """Match ``&``: the parent's selector list, or ``:scope`` without a parent."""
    parents = nesting.parents
    if parents is None:
        # CSS Nesting: with no parent, & represents the same element as :scope.
        return _match_scope(element, cache)
    return any(_match_inner(selector, element, cache) for selector in parents)


def _match_filter(item: tuple, element, cache) -> bool:
    match item:
        case ("id", value):
            return element.get_attribute("id") == value
        case ("class", value):
            return value in split_ascii_whitespace(element.get_attribute("class") or "")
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
        # The 5c filters sit at the end, so the hot filters above keep their
        # position in the case chain.
        case ("nth-of", kind, a, b, selectors_):
            if not _match_of_list(selectors_, element, cache):
                return False
            position = _nth_of_position(element, kind, a, b, selectors_, cache)
            return position is not None and _nth_matches(a, b, position)
        case ("scope",):
            return _match_scope(element, cache)
        case ("empty",):
            return _is_empty(element)
    raise AssertionError(f"unknown selector filter {item!r}")


def _match_attribute(actual, operator, value, case_insensitive) -> bool:
    if actual is None:
        return False
    if operator is None:
        return True
    if case_insensitive:
        actual, value = actual.lower(), value.lower()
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
        table = cache.get(("nth-of", kind, id(selectors_), id(parent)))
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


def _nth_of_table_position(element, kind, selectors_, parent, cache):
    """The element's position from the parent's ``of S`` table in ``cache``."""
    key = ("nth-of", kind, id(selectors_), id(parent))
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
        elif kind != "where":
            b += 1
    return (a, b, c)


def _compound_depth(compound: _Compound) -> int:
    """The deepest logical pseudo-class, ``of S`` or nesting level in a compound."""
    depth = 0
    for item in compound.filters:
        if isinstance(item, _Nesting):
            item_depth = item.depth
        elif item[0] in _LOGICAL_FUNCTIONS:
            item_depth = 1 + max((selector.depth for selector in item[1]), default=0)
        elif item[0] == "nth-of":
            item_depth = 1 + max((selector.depth for selector in item[4]), default=0)
        else:
            continue
        depth = max(depth, item_depth)
    return depth


def _compound_scoped(compound: _Compound) -> bool:
    """Whether one compound's result can depend on the scoping root.

    Only ``:scope`` and a nesting selector can read the root, directly or
    through the selectors inside a logical pseudo-class or an ``of S`` list.
    A selector with no scoped compound matches the same elements under every
    scoping root, so its top-level ``matches`` can skip the memo dict's
    scope record, which keeps the cascade's hot path free of the check.
    """
    for item in compound.filters:
        if isinstance(item, _Nesting):
            if item.scoped:
                return True
        elif (
            item[0] == "scope"
            or (
                item[0] in _LOGICAL_FUNCTIONS
                and any(selector.scoped for selector in item[1])
            )
            or (item[0] == "nth-of" and any(selector.scoped for selector in item[4]))
        ):
            return True
    return False
