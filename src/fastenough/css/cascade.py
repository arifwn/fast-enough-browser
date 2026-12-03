"""The cascade and computed values.

Implements the cascade sorting order of CSS Cascade 5 for this subset:

1. origin and importance, from lowest to highest precedence: user agent
   normal, user normal, author normal, author important, user important, user
   agent important (animations, transitions and cascade layers are ignored);
2. the ``style`` attribute, which is author origin and beats every selector
   in its origin and importance tier;
3. specificity of the most specific matching complex selector;
4. order of appearance: stylesheet order within an origin, the rule's
   document-order number, then declaration order.

:meth:`StyleResolver.cascaded_values` applies the cascade to longhands: the
property table in :mod:`fastenough.css.properties` validates each source
declaration and expands shorthands, so ``margin: 0`` later in the source beats
an earlier ``margin-top: 5px``. The result maps every winning longhand name to
a :class:`~fastenough.css.properties.LonghandDeclaration`, with ``revert`` and
``revert-layer`` already rolled back to the earlier origins.

:meth:`StyleResolver.computed_style` applies defaulting (inheritance,
``inherit``/``initial``/``unset``) and the computed-value rules, and returns a
:class:`ComputedStyle`, a read-only mapping from every supported longhand to
its computed value. Computed lengths are ``float`` pixels; percentages stay
:class:`~fastenough.css.values.Percentage` for the renderer.

Stylesheets are indexed once per resolver. A complex selector is bucketed by
the id, class or type name of its rightmost compound, so an element only tests
selectors that can possibly match it. Matches and computed styles are cached
by element identity in plain dicts: ``dom`` elements are hashable by
identity, and mutating the tree or the stylesheets does not invalidate the
caches yet (create a new resolver after a mutation).

Simplifications documented in :mod:`fastenough.css.properties`: ``revert-layer``
behaves like ``revert`` because there are no cascade layers yet, ``ex`` and
``ch`` are half an em (no font metrics yet), and ``currentcolor`` is resolved
at computed-value time in properties other than ``color``.

``var()`` substitution follows CSS Variables Level 1. A custom property whose
substitution fails, whose value is in a dependency cycle, or whose result
would be longer than :data:`~fastenough.css.properties.MAX_SUBSTITUTION_LENGTH`
is the guaranteed-invalid value, which is represented by leaving it out of the
computed style. A normal property that is invalid at computed-value time
behaves as ``unset``; it does not fall back to an earlier declaration.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from . import parser, properties, selectors
from .media import MediaContext
from .stylesheet import (
    MediaRule,
    Origin,
    StyleRule,
    StyleSheet,
    default_stylesheet,
    normalize_property_name,
)

__all__ = ["ComputedStyle", "MatchedRule", "StyleResolver"]

# Scaled by ten so the inline-style ranks can sit between the rule tiers.
_NORMAL_RANK = {Origin.USER_AGENT: 0, Origin.USER: 10, Origin.AUTHOR: 20}
_IMPORTANT_RANK = {Origin.AUTHOR: 30, Origin.USER: 40, Origin.USER_AGENT: 50}
# Inline style is author origin: above all author rules of the same
# importance, below the next origin tier.
_INLINE_NORMAL = 25
_INLINE_IMPORTANT = 35

_UNIVERSAL = ("universal",)
_DEFAULT_USER_AGENT = object()

_BORDER_WIDTHS = tuple(
    f"border-{side}-width" for side in ("top", "right", "bottom", "left")
)

# The cascade-dependent keywords that roll back to an earlier origin.
_REVERT_KEYWORDS = frozenset({"revert", "revert-layer"})
# Slots in the per-property candidates list, one per origin in author, user,
# user-agent order. An author-origin revert may fall back to user or user
# agent, and a user-origin revert only to the user agent.
_AUTHOR_INDEX, _USER_INDEX, _USER_AGENT_INDEX = 0, 1, 2
_ORIGIN_INDEX = {
    Origin.AUTHOR: _AUTHOR_INDEX,
    Origin.USER: _USER_INDEX,
    Origin.USER_AGENT: _USER_AGENT_INDEX,
}


def _is_revert(value) -> bool:
    return isinstance(value, str) and value in _REVERT_KEYWORDS


def _best_candidate(candidates, indices):
    """The winning ``(index, (key, declaration))`` among ``indices``, or ``None``.

    ``candidates`` holds at most one declaration and its sort key per origin,
    so this compares at most three entries.
    """
    best = None
    best_index = None
    best_key = None
    for index in indices:
        candidate = candidates[index]
        if candidate is None:
            continue
        key, _ = candidate
        if best_key is None or key > best_key:
            best_key = key
            best = candidate
            best_index = index
    if best is None:
        return None, None
    return best_index, best


# Properties whose computed value depends on another property computed first.
_FIRST = ("color", "font-size", "font-weight", "line-height")
_LAST = ("display", *_BORDER_WIDTHS)
_COMPUTE_ORDER = (
    _FIRST
    + tuple(
        name
        for name in properties.LONGHANDS
        if name not in _FIRST and name not in _LAST
    )
    + _LAST
)


class _CustomLookup:
    """Resolve ``var()`` references against one element's custom properties."""

    __slots__ = ("sizes", "values")

    def __init__(self, values, sizes):
        self.values = values
        self.sizes = sizes

    def __call__(self, name):
        value = self.values.get(name)
        if value is None:
            return None
        size = self.sizes.get(name)
        if size is None:
            size = properties.component_size(value)
            self.sizes[name] = size
        return value, size


_EMPTY_LOOKUP = _CustomLookup({}, {})


def _cycle_members(graph):
    """Return every node in a cycle, using iterative Tarjan SCC.

    ``graph`` maps a custom property name to the names it references. An SCC
    with more than one node is a cycle, and a self-loop is a cycle of one.
    """
    index = {}
    low = {}
    on_stack = set()
    pending = []
    members = set()
    counter = 0
    for root in graph:
        if root in index:
            continue
        index[root] = low[root] = counter
        counter += 1
        pending.append(root)
        on_stack.add(root)
        frames = [(root, iter(graph[root]))]
        while frames:
            node, children = frames[-1]
            advanced = False
            for child in children:
                if child not in graph:
                    continue
                if child not in index:
                    index[child] = low[child] = counter
                    counter += 1
                    pending.append(child)
                    on_stack.add(child)
                    frames.append((child, iter(graph[child])))
                    advanced = True
                    break
                if child in on_stack and index[child] < low[node]:
                    low[node] = index[child]
            if advanced:
                continue
            frames.pop()
            if frames:
                parent = frames[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                component = []
                while True:
                    member = pending.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                if len(component) > 1 or node in graph[node]:
                    members.update(component)
    return members


def _dependency_order(graph, cycles):
    """Return non-cycle nodes with their dependencies before them."""
    order = []
    visited = set()
    for root in graph:
        if root in visited or root in cycles:
            continue
        visited.add(root)
        frames = [(root, iter(graph[root]))]
        while frames:
            node, children = frames[-1]
            pushed = False
            for child in children:
                if child in graph and child not in cycles and child not in visited:
                    visited.add(child)
                    frames.append((child, iter(graph[child])))
                    pushed = True
                    break
            if not pushed:
                frames.pop()
                order.append(node)
    return order


def _as_stylesheets(value):
    """Normalize a stylesheet argument: one sheet, an iterable, or ``None``."""
    if value is None:
        return []
    if isinstance(value, StyleSheet):
        return [value]
    return list(value)


@dataclass(frozen=True, slots=True)
class MatchedRule:
    """A style rule that matched an element.

    ``stylesheet`` is the sheet the rule belongs to, ``rule`` the
    :class:`~fastenough.css.stylesheet.StyleRule`, ``index`` its index in that
    sheet, ``source_order`` its document-order number in the whole sheet,
    ``specificity`` the specificity of the most specific complex
    selector in its list that matched, and ``declarations`` the rule's raw
    declarations in source order. ``longhands`` holds the validated, expanded
    longhand declarations the cascade uses. ``origin`` and ``sheet_order``
    are the cascade inputs carried along for diagnostics and sorting. The
    enclosing ``@media`` chain is reached through ``rule.parent_rule``.

    The inline ``style`` attribute is a pseudo-entry: ``inline`` is true,
    ``stylesheet`` and ``rule`` are ``None``, ``index`` is 0, ``specificity``
    is ``(0, 0, 0)`` (it beats selectors by origin rank, not specificity), and
    ``declarations`` are the parsed style attribute. It is always the last
    entry of :meth:`StyleResolver.matched_rules`.
    """

    stylesheet: StyleSheet | None
    rule: StyleRule | None
    index: int
    specificity: tuple[int, int, int]
    declarations: tuple
    origin: Origin
    sheet_order: int
    inline: bool = False
    longhands: tuple = ()
    source_order: int = 0


class ComputedStyle(Mapping):
    """The computed style of one element: a read-only mapping.

    Keys are every supported longhand name plus any custom properties the
    element or an ancestor declares. Values are computed values: keywords as
    lowercase strings, lengths as ``float`` pixels, percentages as
    :class:`~fastenough.css.values.Percentage`, colors as
    :class:`~fastenough.css.values.Color`, and so on. Custom property values
    are component value lists with every ``var()`` substituted; an absent
    custom property is the guaranteed-invalid value.
    """

    __slots__ = ("_has_custom", "_values")

    def __init__(self, values, has_custom=False):
        self._values = values
        self._has_custom = has_custom

    def __getitem__(self, name):
        return self._values[name]

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)

    def __repr__(self):
        return f"ComputedStyle({len(self._values)} properties)"


@dataclass(frozen=True, slots=True)
class _ValidatedDeclaration:
    """Source-level declaration data shared by rules and inline styles."""

    declarations: tuple
    longhands: tuple


def _validate_declarations(declarations):
    longhands = []
    for position, declaration in enumerate(declarations):
        parsed = properties.parse_declaration(declaration.name, declaration.value)
        if parsed is None:
            continue
        for name, value in parsed.items():
            longhands.append(
                properties.LonghandDeclaration(
                    name, value, declaration.important, position
                )
            )
    return _ValidatedDeclaration(tuple(declarations), tuple(longhands))


class StyleResolver:
    """Resolve cascaded and computed values for elements against stylesheets.

    ``user_agent``, ``user`` and ``author`` each take a stylesheet, an
    iterable of stylesheets, or ``None``. The argument a sheet is passed under
    decides its precedence, so pass a sheet with the matching ``Origin``;
    ``StyleSheet.origin`` is metadata for callers and the resolver does not
    re-read it. Omitting ``user_agent`` uses the cached
    :func:`fastenough.css.default_stylesheet`, loaded on first use rather than
    when this module is imported. Pass ``user_agent=()`` for no UA sheet.

    ``viewport`` is the ``(width, height)`` in pixels used for ``vw``/``vh``/
    ``vmin``/``vmax``; it defaults to ``(1280, 720)``. ``media`` is a
    :class:`~fastenough.css.media.MediaContext` for ``@media`` evaluation; it
    defaults to a screen of that size with scripting off. Supplying both is
    allowed when they agree, and raises :class:`ValueError` otherwise, so
    there is one source of truth for the viewport.

    Media queries are evaluated once, while the sheets are indexed. A
    different viewport or media type therefore needs a new resolver; that
    fits the caching model below.

    The resolver caches matches and computed styles per element in plain
    dicts, using the element's identity hash (``dom`` does not override
    ``__eq__``). DOM or stylesheet mutation invalidation is a later concern:
    build a new resolver after changing either.
    """

    def __init__(
        self,
        user_agent=_DEFAULT_USER_AGENT,
        user=(),
        author=(),
        viewport=None,
        media=None,
    ):
        if user_agent is _DEFAULT_USER_AGENT:
            user_agent = default_stylesheet()
        self.stylesheets = {
            Origin.USER_AGENT: _as_stylesheets(user_agent),
            Origin.USER: _as_stylesheets(user),
            Origin.AUTHOR: _as_stylesheets(author),
        }
        if media is None:
            if viewport is None:
                media = MediaContext()
            else:
                width, height = viewport
                media = MediaContext(width=width, height=height)
        elif viewport is not None and tuple(viewport) != (media.width, media.height):
            raise ValueError(
                "viewport and media describe different viewport sizes: "
                f"{tuple(viewport)!r} != {(media.width, media.height)!r}"
            )
        self.media = media
        self.viewport = (media.width, media.height)
        self._index = {}
        self._matched_cache = {}
        self._computed_cache = {}
        self._root_font_size = None
        for origin, sheets in self.stylesheets.items():
            for order, sheet in enumerate(sheets):
                self._index_sheet(sheet, origin, order)

    def _index_sheet(self, sheet, origin, order):
        stack = list(reversed(sheet.rules))
        while stack:
            rule = stack.pop()
            if isinstance(rule, MediaRule):
                if rule.media.matches(self.media):
                    stack.extend(reversed(rule.rules))
                continue
            if not isinstance(rule, StyleRule):
                continue
            for selector in rule.selector.selectors:
                keys = selector.rightmost_keys()
                bucket = keys[0] if keys else _UNIVERSAL
                self._index.setdefault(bucket, []).append(
                    (sheet, origin, order, rule, selector)
                )

    def _candidates(self, element):
        """Yield indexed selectors that can possibly match ``element``."""
        keys = [_UNIVERSAL]
        element_id = element.get_attribute("id")
        if element_id is not None:
            keys.append(("id", element_id))
        class_value = element.get_attribute("class")
        if class_value:
            for value in selectors.split_ascii_whitespace(class_value):
                keys.append(("class", value))
        # Type selectors are bucketed lowercased. Looking up the lowercased
        # local name finds both HTML names and foreign names written in any
        # case; the full match applies ADR 0011's case rules.
        keys.append(("type", element.local_name.lower()))
        for key in keys:
            yield from self._index.get(key, ())

    def _rule_matches(self, element):
        """Return the matching rules as (sheet, origin, order, rule, spec)."""
        matches = {}
        for sheet, origin, order, rule, selector in self._candidates(element):
            if not selector.matches(element):
                continue
            specificity = selector.specificity
            current = matches.get(id(rule))
            if current is None or specificity > current[4]:
                matches[id(rule)] = (sheet, origin, order, rule, specificity)
        return matches.values()

    def _inline_declarations(self, element):
        style = element.get_attribute("style")
        if not style:
            return ()
        declarations = []
        for item in parser.parse_declaration_list(style):
            if isinstance(item, parser.Declaration):
                item.name = normalize_property_name(item.name)
                declarations.append(item)
        return tuple(declarations)

    def _compute_matched_rules(self, element):
        entries = []
        for sheet, origin, order, rule, specificity in self._rule_matches(element):
            important = any(item.important for item in rule.declarations)
            rank = (_IMPORTANT_RANK if important else _NORMAL_RANK)[origin]
            entries.append(
                (
                    rank,
                    specificity,
                    order,
                    rule.source_order,
                    MatchedRule(
                        sheet,
                        rule,
                        rule.index,
                        specificity,
                        tuple(rule.declarations),
                        origin,
                        order,
                        longhands=rule.longhands,
                        source_order=rule.source_order,
                    ),
                )
            )
        entries.sort(key=lambda entry: entry[:4])
        result = [entry[4] for entry in entries]
        inline = self._inline_declarations(element)
        if inline:
            validated = _validate_declarations(inline)
            result.append(
                MatchedRule(
                    None,
                    None,
                    0,
                    (0, 0, 0),
                    validated.declarations,
                    Origin.AUTHOR,
                    0,
                    inline=True,
                    longhands=validated.longhands,
                )
            )
        return tuple(result)

    def matched_rules(self, element):
        """Every rule that matched ``element``, lowest precedence first.

        The inline ``style`` attribute, when present, is the last entry as a
        pseudo-entry with ``inline`` true and no stylesheet or rule (see
        :class:`MatchedRule`). A rule appears once, with the specificity of
        its most specific matching complex selector; importance is per
        declaration and does not split a rule into several entries.

        The result is cached by element identity, as described in the class
        docstring. It is returned as a new list, so callers may sort it.
        """
        cached = self._matched_cache.get(element)
        if cached is None:
            cached = self._compute_matched_rules(element)
            self._matched_cache[element] = cached
        return list(cached)

    def cascaded_values(self, element):
        """Return ``{longhand: winning LonghandDeclaration}`` for ``element``.

        Shorthands are expanded and invalid declarations are dropped before
        the cascade, so the keys are always longhand names. Custom properties
        appear under their own name with raw component values, or with a
        CSS-wide keyword when their whole value was one.

        A winning ``revert`` or ``revert-layer`` is rolled back here: the
        property is re-decided among the declarations of the earlier origins,
        and again if that winner is also a revert keyword. An author-origin
        revert (the inline ``style`` attribute included) rolls back to the
        user level, a user-origin revert to the user-agent level, and a
        user-agent revert stays in the result for defaulting to treat as
        ``unset``. A property that rolls back to nothing is absent.
        """
        per_origin = {}
        for entry in self.matched_rules(element):
            if entry.inline:
                origin = Origin.AUTHOR
            else:
                origin = entry.origin
            origin_index = _ORIGIN_INDEX[origin]
            for declaration in entry.longhands:
                if entry.inline:
                    rank = (
                        _INLINE_IMPORTANT if declaration.important else _INLINE_NORMAL
                    )
                else:
                    rank = (_IMPORTANT_RANK if declaration.important else _NORMAL_RANK)[
                        origin
                    ]
                key = (
                    rank,
                    entry.specificity,
                    entry.sheet_order,
                    entry.source_order,
                    declaration.index,
                )
                candidates = per_origin.get(declaration.name)
                if candidates is None:
                    candidates = [None, None, None]
                    per_origin[declaration.name] = candidates
                current = candidates[origin_index]
                if current is None or key > current[0]:
                    candidates[origin_index] = (key, declaration)

        winners = {}
        for name, candidates in per_origin.items():
            index, candidate = _best_candidate(candidates, (0, 1, 2))
            while candidate is not None:
                if index == _USER_AGENT_INDEX or not _is_revert(candidate[1].value):
                    winners[name] = candidate[1]
                    break
                if index == _AUTHOR_INDEX:
                    allowed = (_USER_INDEX, _USER_AGENT_INDEX)
                else:
                    allowed = (_USER_AGENT_INDEX,)
                index, candidate = _best_candidate(candidates, allowed)
        return winners

    def _initial(self, name, context):
        prop = properties.LONGHANDS[name]
        return prop.compute(prop.initial, context)

    def _defaulted(self, name, context):
        """The value used when a property is ``unset``."""
        prop = properties.LONGHANDS[name]
        if prop.inherited and context.parent is not None:
            return context.parent[name]
        return self._initial(name, context)

    def _substitute_pending(self, pending, lookup, cache):
        """Substitute and parse one pending value, once per element.

        Shorthands share one :class:`PendingSubstitution` between all their
        longhands, and this cache makes the work happen only once. ``None``
        means the value is invalid at computed-value time.
        """
        key = id(pending)
        if key in cache:
            return cache[key]
        result = properties.substitute_vars(pending.value, lookup)
        parsed = None
        if result is not None:
            items, _ = result
            parsed = properties.parse_declaration(pending.property, items)
            if isinstance(parsed, dict):
                for value in parsed.values():
                    if isinstance(value, properties.PendingSubstitution):
                        parsed = None
                        break
        cache[key] = parsed
        return parsed

    def _resolve(self, name, cascaded, context, lookup=None, pending_cache=None):
        prop = properties.LONGHANDS[name]
        declaration = cascaded.get(name)
        if declaration is None:
            if prop.inherited and context.parent is not None:
                return context.parent[name]
            return self._initial(name, context)

        value = declaration.value
        if isinstance(value, properties.PendingSubstitution):
            parsed = (
                None
                if lookup is None
                else self._substitute_pending(value, lookup, pending_cache)
            )
            if parsed is None:
                return self._defaulted(name, context)
            value = parsed.get(name)
            if value is None or isinstance(value, properties.PendingSubstitution):
                return self._defaulted(name, context)

        if isinstance(value, str) and value in properties.CSS_WIDE_KEYWORDS:
            if value == "inherit":
                if context.parent is not None:
                    return context.parent[name]
                return self._initial(name, context)
            if value in ("unset", "revert", "revert-layer"):
                return self._defaulted(name, context)
            return self._initial(name, context)
        return prop.compute(value, context)

    def _custom_properties(self, cascaded, parent):
        """Compute the element's custom properties, ``var()`` included.

        Returns ``(values, sizes)``, where ``sizes`` caches each value's
        component count so a reference can be checked against the
        substitution limit before it is copied. An omitted name is the
        guaranteed-invalid value.
        """
        values = {}
        sizes = {}
        if parent is not None:
            for name in parent:
                if name.startswith("--"):
                    values[name] = parent[name]

        raw = {}
        for name, declaration in cascaded.items():
            if not name.startswith("--"):
                continue
            value = declaration.value
            if isinstance(value, str) and value in properties.CSS_WIDE_KEYWORDS:
                if value == "initial" or parent is None or name not in parent:
                    values.pop(name, None)
                    sizes.pop(name, None)
                # Otherwise the inherited value copied above stays.
                continue
            if properties._contains_var(value):
                # This element's declaration replaces any inherited value, so
                # a self-reference is a cycle rather than the parent's value.
                raw[name] = value
                values.pop(name, None)
                sizes.pop(name, None)
            else:
                values[name] = value
                sizes.pop(name, None)

        if not raw:
            return values, sizes

        graph = {}
        for name, value in raw.items():
            graph[name] = {
                reference
                for reference in properties.var_references(value)
                if reference in raw
            }

        cycles = _cycle_members(graph)
        for name in cycles:
            values.pop(name, None)
            sizes.pop(name, None)

        lookup = _CustomLookup(values, sizes)
        for name in _dependency_order(graph, cycles):
            result = properties.substitute_vars(raw[name], lookup)
            if result is None:
                values.pop(name, None)
                sizes.pop(name, None)
            else:
                value, size = result
                values[name] = value
                sizes[name] = size
        return values, sizes

    def _compute_style(self, element, parent, is_root):
        cascaded = self.cascaded_values(element)
        inherited_custom = parent is not None and parent._has_custom
        if inherited_custom or any(name.startswith("--") for name in cascaded):
            custom, custom_sizes = self._custom_properties(cascaded, parent)
            lookup = _CustomLookup(custom, custom_sizes)
            pending_cache = {}
        else:
            custom = {}
            lookup = _EMPTY_LOOKUP
            pending_cache = {}
        context = properties.ComputeContext(
            computed={},
            parent=parent,
            root_font_size=16.0
            if self._root_font_size is None
            else self._root_font_size,
            viewport=self.viewport,
            is_root=is_root,
        )
        computed = {}
        for name in _COMPUTE_ORDER:
            computed[name] = self._resolve(
                name, cascaded, context, lookup, pending_cache
            )
            context.computed = computed

        ordered = {name: computed[name] for name in properties.LONGHANDS}
        ordered.update(custom)
        return ComputedStyle(ordered, bool(custom))

    def computed_style(self, element):
        """Return the element's :class:`ComputedStyle`.

        The parent's style is needed first, so the resolver walks up to the
        nearest ancestor with a cached style (or the root) and computes the
        chain from there down iteratively. A 100,000-deep tree therefore does
        not hit ``RecursionError``.
        """
        cached = self._computed_cache.get(element)
        if cached is not None:
            return cached

        chain = []
        current = element
        while current is not None and current not in self._computed_cache:
            chain.append(current)
            current = current.parent_element
        parent = self._computed_cache.get(current) if current is not None else None

        for node in reversed(chain):
            is_root = node.parent_element is None
            style = self._compute_style(node, parent, is_root)
            if is_root:
                self._root_font_size = style["font-size"]
            self._computed_cache[node] = style
            parent = style
        return self._computed_cache[element]
