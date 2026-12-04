"""CSS selector parsing and matching.

Supported: type and universal selectors, ``#id``, ``.class``, attribute selectors
(``[a]``, ``=``, ``~=``, ``|=``, ``^=``, ``$=``, ``*=``, with the ``i``/``s`` flags),
the descendant, child (``>``), next-sibling (``+``) and subsequent-sibling (``~``)
combinators, selector lists, and the pseudo-classes ``:root``, ``:first-child``,
``:last-child``, ``:only-child``, ``:first-of-type``, ``:last-of-type``,
``:only-of-type``, ``:nth-child()``, ``:nth-last-child()``, ``:nth-of-type()``,
``:nth-last-of-type()``, ``:not()``, ``:is()``, ``:where()``, ``:link``,
``:any-link`` (HTML ``a`` and ``area`` elements with an ``href`` attribute),
``:visited`` (never matches, because there is no history) and ``:heading`` /
``:heading(...)``.

Logical pseudo-classes (``:is()``, ``:where()`` and ``:not()``) may nest, but
only up to :data:`MAX_NESTING_DEPTH` levels. A deeper selector raises
``SelectorError``, so the selector parser's recursion stays bounded and a
hostile stylesheet cannot crash it. This is an implementation limit, like the
ones browsers have; it is far past any real-world selector.

The nesting selector ``&`` is a simple selector that may appear anywhere in a
compound (``&.x``, ``.x&``, ``div&``, ``&&``). A type selector still has to
come first, so ``&div`` raises ``SelectorError`` while ``div&`` is valid. An
escaped ``\26`` is an ident and an ``&`` inside an attribute string is not the
nesting selector. With a parent it matches like ``:is()`` over the parent's
selector list and takes that list's largest specificity; without a parent
(a top-level ``&`` or ``compile("&")``) it matches the root element as
``:scope`` would and has zero specificity, because this engine has no
``:scope`` yet. ``compile_relative(text, parent)`` parses a
``<relative-selector-list>``: an item that starts with a combinator gets an
implicit ``&`` and that combinator, one that contains ``&`` anywhere is used as
written, and any other item gets an implicit descendant ``&``. The combined
``&`` and logical pseudo-class depth is capped at :data:`MAX_NESTING_DEPTH`.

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
DOM mutation). There is no module-level cache, since embedders mutate the DOM
between calls. Without this memo, nested logical pseudo-classes whose
arguments contain combinators take time exponential in the nesting depth; CSS
Nesting makes such selectors easy to write.

``:heading`` matches HTML ``h1`` to ``h6``. The heading level is the digit of
the element's tag name. The HTML ``headingoffset`` attribute changes the
exposed heading level but is ignored for now.

Anything else (pseudo-elements, namespaces, other pseudo-classes) raises
``SelectorError`` instead of silently matching nothing.

Matching works on any object implementing the element protocol, so this module does
not depend on ``fastenough.dom``:

- ``local_name``: tag name as stored (lowercase for HTML elements),
- ``namespace_uri`` (optional): namespace URI; an element without the property is
  treated as an HTML element, as is one whose namespace is the HTML namespace,
- ``parent_element``: parent element or ``None``,
- ``previous_element_sibling`` / ``next_element_sibling``: element or ``None``,
- ``get_attribute(name)``: attribute value or ``None``,
- ``element_children()``: iterable of child elements (also needed on the root passed
  to ``Selector.select``, which may be a document).

Type selectors and attribute selector names are ASCII case-insensitive against HTML
elements and case-sensitive against foreign (SVG and MathML) elements. Namespace
prefixes such as ``svg|rect`` are not supported.
"""

import functools
import re
from dataclasses import dataclass

# The HTML namespace URI from Infra. Copied instead of imported from ``dom``: css
# must never import dom (ADR 0003).
_HTML_NAMESPACE = "http://www.w3.org/1999/xhtml"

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
_NTH = re.compile(
    r"(?P<a>[+-]?\d*)n\s*(?:(?P<sign>[+-])\s*(?P<b>\d+))?|(?P<int>[+-]?\d+)",
)
_NTH_FUNCTIONS = frozenset(
    {"nth-child", "nth-last-child", "nth-of-type", "nth-last-of-type"}
)
_LOGICAL_FUNCTIONS = frozenset({"not", "is", "where"})
# Pseudo-classes without arguments, expressed as equivalent filters.
_SIMPLE_PSEUDO_CLASSES = {
    "root": ("root",),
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
}

# HTML elements that are hyperlinks when they have an href attribute.
_LINK_ELEMENTS = frozenset({"a", "area"})
# HTML heading elements and the heading level each exposes.
_HEADING_LEVELS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_HEADING_INTEGER = re.compile(r"[+-]?[0-9]+")


class SelectorError(ValueError):
    """Raised for a selector that is invalid or uses an unsupported feature."""


@dataclass(frozen=True, slots=True)
class _Compound:
    type_name: str | None  # None or "*" match any element
    filters: tuple
    type_name_case: str | None = None  # the type name as written, before lowercasing


class _Nesting:
    """The ``&`` nesting selector.

    ``parents`` is the parent rule's tuple of complex selectors, or ``None``
    when there is no parent (a top-level ``&``, which means ``:scope``).
    ``specificity`` and ``depth`` are computed once, from the parent list, so
    repr, equality, hashing and specificity never walk into the parent. The
    object compares and hashes by identity, which keeps a deeply nested (or
    shared) parent DAG from expanding structurally.
    """

    __slots__ = ("depth", "parents", "specificity")

    def __init__(self, parents, specificity, depth):
        self.parents = parents
        self.specificity = specificity
        self.depth = depth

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
                elif item[0] in _LOGICAL_FUNCTIONS and any(
                    selector.memoize for selector in item[1]
                ):
                    memoize = True
            if nesting_count > 1:
                memoize = True
            depth = max(depth, _compound_depth(compound))
        object.__setattr__(self, "specificity", (a, b, c))
        object.__setattr__(self, "memoize", memoize)
        object.__setattr__(self, "depth", depth)
        object.__setattr__(self, "keys", self._compute_keys())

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

    def matches(self, element, cache=None) -> bool:
        """Whether ``element`` matches; ``cache`` is shared across inner matches.

        Only inner selectors (behind ``:is()``-like pseudo-classes or ``&``)
        consult ``cache``; this selector's own result is never stored, so
        passing one ``cache`` dict across many elements is safe: entries are
        keyed by selector identity and element identity, and hold strong
        references to both so neither id can be reused while the entry
        exists.
        """
        if cache is None:
            cache = {}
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

    __slots__ = ("selectors", "text")

    def __init__(self, text: str, selectors: tuple[ComplexSelector, ...]):
        self.text = text
        self.selectors = selectors

    def __repr__(self):
        return f"<Selector {self.text!r}>"

    def matches(self, element, cache=None) -> bool:
        """Return whether ``element`` matches any selector in the list.

        ``cache`` is passed to the inner selectors; one dict may be shared
        across elements of the same tree. Without it, a fresh dict is used.
        Only inner selectors (behind ``:is()``-like pseudo-classes or ``&``)
        are memoized; the list's own result is never stored.
        """
        if cache is None:
            cache = {}
        return any(selector.matches(element, cache) for selector in self.selectors)

    def select(self, root):
        """Yield matching descendants of ``root`` (not ``root`` itself) in document order."""
        cache = {}
        stack = list(reversed(list(root.element_children())))
        while stack:
            element = stack.pop()
            if self.matches(element, cache):
                yield element
            stack.extend(reversed(list(element.element_children())))


@functools.lru_cache(maxsize=512)
def compile(text: str) -> Selector:
    """Parse a selector list, raising ``SelectorError`` if it is invalid.

    ``&`` is accepted with the no-parent meaning, like a top-level ``&``:
    it matches the root element as ``:scope`` does and has zero specificity.
    """
    return Selector(text, tuple(_Parser(text).parse()))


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
    def __init__(self, text: str, *, parent=None, relative: bool = False):
        self.text = text
        self.pos = 0
        self.depth = 0
        self.relative = relative
        if parent is None:
            self.parent_selectors = None
            self.parent_specificity = (0, 0, 0)
            self.parent_depth = 0
        else:
            self.parent_selectors = parent.selectors
            self.parent_specificity = max(
                (selector.specificity for selector in parent.selectors),
                default=(0, 0, 0),
            )
            self.parent_depth = max(
                (selector.depth for selector in parent.selectors), default=0
            )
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
            )
        return self.nesting_filter

    def error(self, message: str):
        raise SelectorError(f"{message} at position {self.pos} in {self.text!r}")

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
                self.error(
                    f"logical pseudo-classes nest deeper than {MAX_NESTING_DEPTH}"
                )
            self.depth += 1
            outer_relative = self.relative
            self.relative = False
            try:
                selectors_ = self.parse_selector_list(stop=")")
            finally:
                self.relative = outer_relative
                self.depth -= 1
            self.pos += 1  # )
            return (name, tuple(selectors_))
        if name in _NTH_FUNCTIONS:
            a, b = self.parse_nth()
            self.pos += 1  # )
            return ("nth", name, a, b)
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

    def parse_nth(self) -> tuple[int, int]:
        end = self.text.find(")", self.pos)
        if end == -1:
            self.error("expected ')'")
        argument = self.text[self.pos : end].strip(_WHITESPACE).lower()
        self.pos = end

        if argument == "odd":
            return (2, 1)
        if argument == "even":
            return (2, 0)
        match = _NTH.fullmatch(argument)
        if match is None:
            self.error(f"invalid :nth argument {argument!r}")
        if match["int"] is not None:
            return (0, int(match["int"]))
        a = {"": 1, "+": 1, "-": -1}.get(match["a"])
        if a is None:
            a = int(match["a"])
        b = int(match["b"] or 0)
        if match["sign"] == "-":
            b = -b
        return (a, b)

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


def _element_namespace(element):
    """The element's namespace URI; elements without the property are HTML."""
    try:
        return element.namespace_uri
    except AttributeError:
        return _HTML_NAMESPACE


def _is_html(element) -> bool:
    """Whether ``element`` is an HTML element; a missing namespace means HTML."""
    return _element_namespace(element) == _HTML_NAMESPACE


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
        # There is no :scope yet, so a top-level & is the root element.
        return element.parent_element is None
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
            return _nth_matches(a, b, _position(element, kind))
        case ("only", "child"):
            return (
                element.previous_element_sibling is None
                and element.next_element_sibling is None
            )
        case ("only", "type"):
            return (
                _position(element, "nth-of-type") == 1
                and _position(element, "nth-last-of-type") == 1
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
        case ("heading", levels):
            level = _heading_level(element)
            return level is not None and (levels is None or level in levels)
        case ("not", selectors):
            return not any(
                _match_inner(selector, element, cache) for selector in selectors
            )
        case ("is" | "where", selectors):
            return any(_match_inner(selector, element, cache) for selector in selectors)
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


def _position(element, kind: str) -> int:
    """1-based index of element among its siblings, as counted by an :nth-* pseudo-class."""
    from_end = "last" in kind
    of_type = kind.endswith("of-type")
    position = 1
    sibling = (
        element.next_element_sibling if from_end else element.previous_element_sibling
    )
    while sibling is not None:
        if not of_type or _same_type(sibling, element):
            position += 1
        sibling = (
            sibling.next_element_sibling
            if from_end
            else sibling.previous_element_sibling
        )
    return position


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
            sa, sb, sc = max(selector.specificity for selector in item[1])
            a, b, c = a + sa, b + sb, c + sc
        elif kind != "where":
            b += 1
    return (a, b, c)


def _compound_depth(compound: _Compound) -> int:
    """The deepest logical pseudo-class or nesting level in one compound."""
    depth = 0
    for item in compound.filters:
        if isinstance(item, _Nesting):
            item_depth = item.depth
        elif item[0] in _LOGICAL_FUNCTIONS:
            item_depth = 1 + max((selector.depth for selector in item[1]), default=0)
        else:
            continue
        depth = max(depth, item_depth)
    return depth
