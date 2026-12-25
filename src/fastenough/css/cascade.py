"""The cascade and computed values.

Implements the cascade sorting order of CSS Cascade 5 for this subset:

1. origin and importance, from lowest to highest precedence: user agent
   normal, user normal, author normal, author important, user important, user
   agent important (animations and transitions are ignored);
2. the ``style`` attribute, which is author origin and beats every selector
   in its origin and importance tier;
2a. presentational hints (HTML attributes such as ``bgcolor`` and ``width``,
   computed by the private ``_hints`` module) form CSS Cascade 5's author
   presentational hint origin between user normal and author normal: every
   author declaration of a property, ``revert`` and ``revert-layer``
   included, beats a hint, and a hint beats every non-important user and
   user-agent declaration. A ``revert`` or a ``revert-layer`` that falls off
   the author origin therefore lands on the user origin, not on the hint
   (Cascade 5 counts hints as author for ``revert``; for ``revert-layer``,
   which it does not, this engine still does, a documented simplification);
3. cascade layer, from lowest to highest precedence: for normal declarations
   a layer declared later wins, and unlayered rules win over every layer; for
   important declarations the order is reversed, so an earlier layer wins and
   unlayered important rules are the weakest important;
4. specificity of the most specific matching complex selector;
5. order of appearance: stylesheet order within an origin, the rule's
   document-order number, then declaration order.

Layer order is computed by the resolver, because layers declared inside a
false ``@media`` or ``@supports`` do not take part in it. It is per origin and
global across the sheets of that origin, in sheet order. The resolver exposes
it through :meth:`StyleResolver.layer_order`. Imported sheets are indexed in
place through their ``ImportRule``, so their rules keep the root sheet's
order; an import whose conditions do not match is skipped entirely and does
not declare its layer.

:meth:`StyleResolver.cascaded_values` applies the cascade to longhands: the
property table in :mod:`fastenough.css.properties` validates each source
declaration and expands shorthands, so ``margin: 0`` later in the source beats
an earlier ``margin-top: 5px``. The result maps every winning longhand name to
a :class:`~fastenough.css.properties.LonghandDeclaration`, with ``revert`` and
``revert-layer`` already rolled back to the earlier origins or layers.

:meth:`StyleResolver.computed_style` applies defaulting (inheritance,
``inherit``/``initial``/``unset``) and the computed-value rules, and returns a
:class:`ComputedStyle`, a read-only mapping from every supported longhand to
its computed value. Computed lengths are ``float`` pixels; percentages stay
:class:`~fastenough.css.values.Percentage` for the renderer.

Stylesheets are indexed once per resolver. A complex selector is indexed
under every bucket key of its subject compound's ``index_keys`` (the
selector engine's rules: the id, else the first class, else the type names
the compound can only match by its own name or through ``:link``,
``:heading()`` or a type-only ``:is()``, else the first attribute name,
else ``("state",)`` for an interaction pseudo-class subject, else the
universal bucket), so an element only tests selectors that can possibly
match it: every key is a necessary condition for the subject compound.
An element with the right attribute fetches an attribute bucket through
one ``get_attribute`` probe per indexed name (the case-preserved spelling
too on a foreign element), and only an element with a
``pseudo_class_state`` hook fetches the state bucket, because without
the hook every interaction state is false. Before matching, a candidate
whose ``ancestor_keys`` (the plain id, class and type filters of the
compounds its selector requires on the ancestor chain) has a key with no
count among the element's ancestors is rejected: the filter is exact, so
a reject means no element can match. The ancestor counts are maintained
on a path of the last element's ancestors, amortized O(1) per element in
document order and at most one depth walk in any other order. Matches
and computed styles are cached by element identity in plain dicts:
``dom`` elements are hashable by identity, and mutating the tree or the
stylesheets does not invalidate the caches yet (create a new resolver
after a mutation).

Two further caches share work between elements whose results must be
equal. Every element's matched-rule list is summarized by a cascade
signature, the identities of its non-inline :class:`MatchedRule`
objects (one cached object per rule, specificity, origin and order, so
the ids are the list) plus the ``style`` attribute text, the only
per-element input of the inline pseudo-entry; the signature is computed
with the matched list and kept in one canonical object per distinct
signature. ``cascaded_values`` depends on nothing else, so its winners
are cached per signature. ``computed_style`` depends on the cascaded
values, the parent's :class:`ComputedStyle`, the element's rootness and
resolver constants, so it is cached per (signature, parent style
identity, rootness); a hit skips the cascade and the compute entirely,
and the resulting object is shared by every element with that key, so a
child of a shared parent hits too and the sharing cascades down the
tree. Computed styles whose values are equal are additionally interned
to one object, which gives equal parents one identity and raises the
hit rate. The root element's computed ``font-size`` travels inside the
style (its ``_root_font_size`` slot): a root computes with the initial
font size and stores its own, every other element copies its parent
style's stored value, so ``rem`` follows each document's root rather
than the last root the resolver saw. Every entry of these caches holds
the objects whose identities its key uses, and a DOM or stylesheet
mutation still just needs a new resolver.

Registered custom properties (``@property``, :mod:`fastenough.css._registered`)
can depend on the element's font, line height, writing mode and color scheme.
Those follow from the cascade signature and the parent style, so the style
cache stays exact; computed registered values are also cached by what each
one depends on, so those that depend on nothing are shared by all elements.
They are resolved in stages around ``font-size`` and ``line-height``
(``_RegisteredCustoms``). A resolver without ``@property`` rules takes none
of those paths.

Simplifications documented in :mod:`fastenough.css.properties`: ``revert`` and
``revert-layer`` reached through ``var()`` substitution behave as ``unset``,
the font-metric units are fixed fractions of an em (no font metrics yet), and ``currentcolor``
is resolved at computed-value time in properties other than ``color``.

Rules whose selector ends in a pseudo-element are indexed apart, per
pseudo-element name, so the element path never sees them as candidates: an
element's own style cannot change because of one, and an element pass pays
nothing for them. ``matched_rules``, ``cascaded_values`` and
``computed_style`` take a ``pseudo_element`` argument written as CSSOM's
``getComputedStyle`` takes it (``"::before"`` or the legacy ``":before"``,
ASCII case-insensitive; ``ValueError`` for any other name) and resolve that
pseudo-element of the element: only its own rules take part, never the
``style`` attribute, and origins, importance, layers, ``revert``,
``revert-layer``, ``var()`` and ``rem`` work exactly as for an element,
through the same code. A pseudo-element inherits every inheritable property
from its originating element's computed style, which the resolver computes
first (CSS Pseudo 4 §4: tree-abiding pseudo-elements inherit from their
originating element, and §7.1 lists ``::backdrop`` among them); the two
sharing caches key on the pseudo-element too, through the cascade signature,
while computed styles with equal values are still interned to one object.
Every property is computed for a pseudo-element for now; the restrictions of
``::first-line``, ``::first-letter`` and ``::marker`` are later work.

``var()`` substitution follows CSS Variables Level 1. A custom property whose
substitution fails, whose value is in a dependency cycle, or whose result
would be longer than :data:`~fastenough.css.properties.MAX_SUBSTITUTION_LENGTH`
is the guaranteed-invalid value, which is represented by leaving it out of the
computed style. A normal property that is invalid at computed-value time
behaves as ``unset``; it does not fall back to an earlier declaration.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from . import _container, _registered, parser, properties, selectors, serialize, values
from ._hints import presentational_hints
from ._quirks import quirks_stylesheet, quirky_margin_sides
from ._states import is_html
from .media import MediaContext
from .protocols import SelectableElement
from .stylesheet import (
    AnonymousLayer,
    ContainerRule,
    FontFaceRule,
    ImportRule,
    KeyframesRule,
    LayerBlockRule,
    LayerStatementRule,
    MediaRule,
    Origin,
    PropertyRule,
    ScopeRule,
    StyleRule,
    StyleSheet,
    SupportsRule,
    default_stylesheet,
    normalize_property_name,
)

__all__ = ["ComputedStyle", "MatchedRule", "StyleResolver"]

# Scaled by ten so the inline-style ranks can sit between the rule tiers.
_NORMAL_RANK = {Origin.USER_AGENT: 0, Origin.USER: 10, Origin.AUTHOR: 20}
_IMPORTANT_RANK = {Origin.AUTHOR: 30, Origin.USER: 40, Origin.USER_AGENT: 50}
# The two ranks as one shared pair per origin, stored in each index entry so
# the per-element path reads ints instead of hashing the enum.
_ORIGIN_RANKS = {
    origin: (_NORMAL_RANK[origin], _IMPORTANT_RANK[origin]) for origin in _NORMAL_RANK
}
# Inline style is author origin: above all author rules of the same
# importance, below the next origin tier.
_INLINE_NORMAL = 25
_INLINE_IMPORTANT = 35

# The bucket every element fetches; ``ComplexSelector.index_keys`` emits
# this same key for a subject compound that can match any element.
_UNIVERSAL = selectors.UNIVERSAL_INDEX_KEY
_NEG_INF = -math.inf
_MISSING = object()


class _ContainerChain:
    """One node in a linked chain of enclosing ``@container`` condition lists."""

    __slots__ = ("condition_list", "parent")

    def __init__(self, condition_list, parent) -> None:
        self.condition_list = condition_list
        self.parent = parent


class _ScopeNode:
    """Persistent skew-binary random-access node of active scoping roots.

    Nodes are ordered nearest-to-element first (head has largest ``depth``).
    Prepending is O(1) time and space, and indexing/depth lookup takes
    O(log n) steps via ``jump`` pointers, keeping 10,000-deep chains fast.
    """

    __slots__ = (
        "depth",
        "has_outer_constraint",
        "jump",
        "length",
        "prev",
        "root",
        "valid_outer",
    )

    def __init__(self, root, depth, prev, valid_outer=None):
        self.root = root
        self.depth = depth
        self.prev = prev
        self.valid_outer = valid_outer
        self.has_outer_constraint = (valid_outer is not None) or (
            prev is not None and prev.has_outer_constraint
        )
        if prev is None:
            self.length = 1
            self.jump = None
        else:
            self.length = prev.length + 1
            j1 = prev.jump
            if (
                j1 is not None
                and j1.jump is not None
                and prev.length - j1.length == j1.length - j1.jump.length
            ):
                self.jump = j1.jump
            else:
                self.jump = prev


def _scope_nth(node, idx):
    """Return the ``idx``-th node from ``node`` (0 is ``node``) in O(log n)."""
    while idx > 0:
        jump = node.jump
        if jump is not None:
            step = node.length - jump.length
            if step <= idx:
                node = jump
                idx -= step
                continue
        node = node.prev
        idx -= 1
    return node


def _scope_has_root(node, root_depth):
    """Whether ``node`` contains an active root at ``root_depth`` in O(log n)."""
    while node is not None:
        if node.depth == root_depth:
            return True
        if node.depth < root_depth:
            return False
        jump = node.jump
        if jump is not None and jump.depth >= root_depth:
            node = jump
        else:
            node = node.prev
    return False


def _scope_farthest(node):
    """Return the farthest (shallowest) node in ``node`` in O(log n)."""
    return _scope_nth(node, node.length - 1)


def _is_bare_scope_compound(compound):
    """Whether ``compound`` is solely ``:scope`` or an unparented ``&``."""
    if compound.type_name is not None or len(compound.filters) != 1:
        return False
    item = compound.filters[0]
    if isinstance(item, selectors._Nesting):
        return item.parents is None
    return item[0] == "scope"


def _has_direct_scope(compound):
    """Whether ``compound`` directly requires the element to be ``:scope``."""
    for item in compound.filters:
        if isinstance(item, selectors._Nesting):
            if item.parents is None:
                return True
        elif item[0] == "scope":
            return True
    return False


def _split_direct_scope_compound(compound):
    """Split direct ``:scope``/unparented ``&`` from unscoped constraints.

    Returns ``(True, guard_sel)`` when ``compound`` requires the element to be
    ``:scope`` directly and none of its remaining filters depend on the
    scoping root (``guard_sel`` is ``None`` for bare ``:scope``/``&``).
    """
    has_direct = False
    guard_filters = []
    for item in compound.filters:
        if (isinstance(item, selectors._Nesting) and item.parents is None) or (
            not isinstance(item, selectors._Nesting) and item[0] == "scope"
        ):
            has_direct = True
        elif selectors._filter_scoped(item):
            return (False, None)
        else:
            guard_filters.append(item)
    if not has_direct:
        return (False, None)
    if (
        compound.type_name in (None, "*")
        and not guard_filters
        and not compound.hover_active_quirk
    ):
        return (True, None)
    guard_compound = selectors._Compound(
        compound.type_name,
        tuple(guard_filters),
        compound.type_name_case,
        hover_active_quirk=compound.hover_active_quirk,
    )
    return (True, selectors.ComplexSelector((guard_compound,), (), None, None))


def _classify_scoped_selector(selector):
    """Classify a scoped ``ComplexSelector`` for fast root search."""
    if _has_direct_scope(selector.compounds[-1]):
        return ("self",)
    if len(selector.compounds) > 1:
        has_direct, guard_sel = _split_direct_scope_compound(selector.compounds[0])
        if has_direct:
            tail = selectors.ComplexSelector(
                selector.compounds[1:],
                selector.combinators[1:],
                selector.pseudo_element,
                selector.pseudo_argument,
            )
            if not tail.scoped:
                comb = selector.combinators[0]
                if comb == " ":
                    bare_sel = (
                        selector
                        if guard_sel is None
                        else selectors.ComplexSelector(
                            (
                                selectors._Compound(
                                    None,
                                    (
                                        selectors._Nesting(
                                            None, None, (0, 0, 0), 1, True
                                        ),
                                    ),
                                ),
                                *tail.compounds,
                            ),
                            (" ", *tail.combinators),
                            tail.pseudo_element,
                            tail.pseudo_argument,
                        )
                    )
                    return ("descendant", tail, guard_sel, bare_sel)
                if comb == ">":
                    if len(selector.compounds) == 2:
                        return ("child_1",)
                    if selector.combinators[1] == ">":
                        return ("child_2",)
                    if selector.combinators[1] == " ":
                        if len(selector.compounds) == 3:
                            subject_tail = selectors.ComplexSelector(
                                (selector.compounds[2],),
                                (),
                                selector.pseudo_element,
                                selector.pseudo_argument,
                            )
                            return (
                                "child_desc_1",
                                selector.compounds[1],
                                subject_tail,
                                guard_sel,
                            )
                        return ("child_desc", selector.compounds[1], guard_sel)
    guard = _has_root_guard(selector)
    if guard is None:
        return ("general",)
    first = selector.compounds[0]
    if selector.combinators == (" ",) and any(
        map(selectors._filter_scoped, first.filters)
    ):
        subject = selector.compounds[1]
        if not selectors._compound_scoped(subject):
            tail = selectors.ComplexSelector(
                (subject,), (), selector.pseudo_element, selector.pseudo_argument
            )
            anchor = selectors._Compound(
                first.type_name,
                tuple(f for f in first.filters if not selectors._filter_scoped(f)),
                first.type_name_case,
                hover_active_quirk=first.hover_active_quirk,
            )
            return ("has_ancestor", guard, anchor, tail)
    return ("has_scope", guard)


class _HasRootGuard:
    """What a selector's anchored ``:has()`` filters require of the root.

    ``groups`` holds one tuple of relative items per filter; a root passes
    when every filter has an item it satisfies. It stands in for a selector
    in ``_nearest_guard_scope_node``.
    """

    __slots__ = ("groups",)

    def __init__(self, groups):
        self.groups = groups

    def matches(self, root, cache, *, quirks=False):
        # The resolver's memo already carries the quirks mode.
        return all(
            any(selectors._match_has_from_root(item, root, cache) for item in items)
            for items in self.groups
        )


def _has_root_guard(selector):
    """The root guard of a selector that reads the root only through ``:has()``.

    Every filter that reads the root must be a ``:has()`` standing directly
    in a compound, each item of it anchored (``selectors._scope_anchor``)
    with the descendant combinator, as in ``div:has(:scope > .z) .y``. Then a
    match under a root implies the root passes the guard, and a match under
    a farther passing root implies one under any nearer passing root: the
    same element that had the farther root inside has the nearer one inside.
    So only the nearest passing root needs testing. Returns ``None`` for any
    other selector.
    """
    groups = []
    for compound in selector.compounds:
        for item in compound.filters:
            if not selectors._filter_scoped(item):
                continue
            if isinstance(item, selectors._Nesting) or item[0] != "has":
                return None
            for combinator, argument in item[1]:
                if combinator != " " or selectors._scope_anchor(argument) is None:
                    return None
            groups.append(item[1])
    return _HasRootGuard(tuple(groups)) if groups else None


def _quirks_keys(keys, quirks):
    if not quirks or not keys:
        return keys
    return tuple(
        (k, selectors._ascii_lower(v)) if k in ("id", "class") else (k, v)
        for k, v in keys
    )


def _scope_start_filter(start, quirks):
    """Build ``(required_ancestors, any_of_keys, impossible)`` for ``start``."""
    sels = start.selectors
    if len(sels) == 1:
        sel = sels[0]
        if not sel.index_keys:
            return ((), (), True)
        anc = _quirks_keys(sel.ancestor_keys, quirks)
        if all(k[0] in ("id", "class", "type") for k in sel.index_keys):
            return (anc, _quirks_keys(sel.index_keys, quirks), False)
        return (anc, (), False)
    any_keys = []
    possible = False
    for sel in sels:
        if not sel.index_keys:
            continue
        possible = True
        if all(k[0] in ("id", "class", "type") for k in sel.index_keys):
            any_keys.extend(_quirks_keys(sel.index_keys, quirks))
        else:
            return ((), (), False)
    if not possible:
        return ((), (), True)
    return ((), tuple(any_keys), False)


def _element_matches_index_filter(element, sel, self_keys, quirks):
    """Whether ``element`` passes ``sel.index_keys``."""
    keys = sel.index_keys
    if not keys:
        return False
    k0 = keys[0]
    kind = k0[0]
    if kind in ("id", "class", "type"):
        if quirks and kind in ("id", "class"):
            return any((k[0], selectors._ascii_lower(k[1])) in self_keys for k in keys)
        return any(k in self_keys for k in keys)
    if kind == "attr":
        attr_name = k0[1] if is_html(element) else sel.index_attr_case
        return element.get_attribute(attr_name) is not None
    if kind == "state":
        return getattr(element, "pseudo_class_state", None) is not None
    return True


_DEFAULT_USER_AGENT = object()

_BORDER_WIDTHS = tuple(
    f"border-{side}-width" for side in ("top", "right", "bottom", "left")
)

# The cascade-dependent keywords that roll back to an earlier origin or layer.
_REVERT = "revert"
_REVERT_LAYER = "revert-layer"
_REVERT_KEYWORDS = frozenset({_REVERT, _REVERT_LAYER})

# Slots in the per-property candidates list. The inline style is its own
# bucket even when it has the same origin as author rules, because
# ``revert-layer`` from an inline declaration has to see the author rules
# that the inline style just replaced.
_AUTHOR_RULES, _AUTHOR_INLINE, _USER_RULES, _USER_AGENT_RULES = 0, 1, 2, 3
_RULES_SLOT = {
    Origin.AUTHOR: _AUTHOR_RULES,
    Origin.USER: _USER_RULES,
    Origin.USER_AGENT: _USER_AGENT_RULES,
}
# The layer-free path packs the three origins into three slots and keeps any
# inline candidate separately.
_FLAT_SLOT = {Origin.AUTHOR: 0, Origin.USER: 1, Origin.USER_AGENT: 2}
# Origins from highest to lowest for the rollback of ``revert``.
_REVERT_ORDER = (Origin.AUTHOR, Origin.USER, Origin.USER_AGENT)

# A candidate is ``(key, declaration)``. The key is
# ``(rank, layer_key, specificity, sheet_order, source_order, index)``;
# for normal declarations ``layer_key`` is the layer position and for
# important declarations it is negated, which reverses the layer order. The
# inline style has its own rank (25 or 35) and a constant layer key, so it
# beats rule declarations of the same origin and importance whatever layer
# they are in.
_INLINE_LAYER_KEY = 0


def _is_revert(value) -> bool:
    return isinstance(value, str) and value in _REVERT_KEYWORDS


def _candidate_layer_position(candidate):
    """The layer position encoded in a rule candidate's sort key."""
    key, declaration = candidate
    return -key[1] if declaration.important else key[1]


def _best_slot(value):
    """The highest-keyed candidate in a rule slot (a candidate or a dict)."""
    if value is None:
        return None
    if not isinstance(value, dict):
        return value
    best = None
    for candidate in value.values():
        if best is None or candidate[0] > best[0]:
            best = candidate
    return best


def _best_rules(candidates, origin, *, normal_only=False, below=None):
    """The best rule candidate of ``origin`` under the given filters.

    ``normal_only`` drops important declarations, which ``revert-layer``
    needs. ``below`` keeps only layers whose position is lower than the given
    one, never the unlayered bucket, which sorts last.
    """
    value = candidates[_RULES_SLOT[origin]]
    if value is None:
        return None
    if not isinstance(value, dict):
        if normal_only and value[1].important:
            return None
        if below is not None and 0 >= below:
            return None
        return value

    best = None
    for position, candidate in value.items():
        if below is not None and position >= below:
            continue
        if normal_only and candidate[1].important:
            continue
        if best is None or candidate[0] > best[0]:
            best = candidate
    return best


def _best_rules_below(walks, candidates, origin, position):
    """The best normal rule candidate in a layer below ``position``.

    A property that walks a long ``revert-layer`` chain would otherwise scan
    every lower bucket at each step. Sorting the origin's normal positions
    once and walking downward makes the whole chain linear after the sort.
    The sorted list is built lazily, so properties without ``revert-layer``
    never pay for it.
    """
    state = walks.get(origin)
    if state is None:
        value = candidates[_RULES_SLOT[origin]]
        if not isinstance(value, dict):
            return None
        ordered = [
            (candidate_position, candidate)
            for candidate_position, candidate in sorted(value.items(), reverse=True)
            if not candidate[1].important
        ]
        state = [ordered, 0]
        walks[origin] = state
    ordered, index = state
    while index < len(ordered) and ordered[index][0] >= position:
        index += 1
    state[1] = index
    if index >= len(ordered):
        return None
    candidate = ordered[index][1]
    state[1] = index + 1
    return candidate


def _best_origin(candidates, origin):
    """The best candidate of one origin, including the inline style."""
    best = _best_slot(candidates[_RULES_SLOT[origin]])
    if origin is Origin.AUTHOR:
        inline = candidates[_AUTHOR_INLINE]
        if inline is not None and (best is None or inline[0] > best[0]):
            best = inline
    return best


def _best_after(candidates, origin=None):
    """The best ``(origin, candidate)`` after ``origin`` in precedence order.

    ``None`` starts at the highest origin, which gives the overall winner. A
    revert discards its origin and looks at every earlier one at once, so an
    empty intermediate origin does not stop the rollback.
    """
    start = 0 if origin is None else _REVERT_ORDER.index(origin) + 1
    best = None
    best_origin = None
    for candidate_origin in _REVERT_ORDER[start:]:
        candidate = _best_origin(candidates, candidate_origin)
        if candidate is not None and (best is None or candidate[0] > best[0]):
            best = candidate
            best_origin = candidate_origin
    return best_origin, best


# The layer-free case keeps the original one-bucket-per-origin shape, with the
# inline style as its own author bucket. It is the common path for the shipped
# user-agent sheet and most pages.


def _best_origin_flat(candidates, origin, inline):
    best = candidates[_FLAT_SLOT[origin]]
    if (
        origin is Origin.AUTHOR
        and inline is not None
        and (best is None or inline[0] > best[0])
    ):
        best = inline
    return best


def _best_after_flat(candidates, inline, origin=None):
    start = 0 if origin is None else _REVERT_ORDER.index(origin) + 1
    best = None
    best_origin = None
    for candidate_origin in _REVERT_ORDER[start:]:
        candidate = _best_origin_flat(candidates, candidate_origin, inline)
        if candidate is not None and (best is None or candidate[0] > best[0]):
            best = candidate
            best_origin = candidate_origin
    return best_origin, best


def _best_rules_flat(candidates, origin, *, normal_only=False):
    candidate = candidates[_FLAT_SLOT[origin]]
    if candidate is None or (normal_only and candidate[1].important):
        return None
    return candidate


def _merge_layered_candidates(cand_a, cand_b):
    merged = [None, None, None, None]
    for slot in range(4):
        a = cand_a[slot]
        b = cand_b[slot]
        if a is None:
            merged[slot] = b
        elif b is None:
            merged[slot] = a
        elif slot == _AUTHOR_INLINE or not isinstance(a, dict):
            merged[slot] = a if a[0] > b[0] else b
        else:
            out = dict(a)
            for pos, cand in b.items():
                cur = out.get(pos)
                if cur is None or cand[0] > cur[0]:
                    out[pos] = cand
            merged[slot] = out
    return merged


def _merge_flat_candidates(cand_a, inline_a, cand_b, inline_b):
    merged = [None, None, None]
    for slot in range(3):
        a = cand_a[slot]
        b = cand_b[slot]
        if a is None:
            merged[slot] = b
        elif b is None:
            merged[slot] = a
        else:
            merged[slot] = a if a[0] > b[0] else b
    if inline_a is None:
        merged_inline = inline_b
    elif inline_b is None:
        merged_inline = inline_a
    else:
        merged_inline = inline_a if inline_a[0] > inline_b[0] else inline_b
    return merged, merged_inline


def _invert(l2p):
    collected = {}
    for logical_name, physical_name in l2p.items():
        collected.setdefault(physical_name, []).append(logical_name)
    return {name: tuple(names) for name, names in collected.items()}


# ``{(writing-mode, direction): {physical name: logical names mapping to it}}``,
# used to re-apply presentational hints after logical pairing.
_LOGICAL_TWINS = {
    key: _invert(l2p) for key, l2p in properties.LOGICAL_TO_PHYSICAL.items()
}


# Properties whose computed value depends on another property computed first.
# outline-color and outline-width read the computed outline-style (as the
# border widths read the border styles, and for the same reason: a none or
# auto outline style zeroes the width, and an auto style keeps the color's
# auto keyword). writing-mode and direction are computed before logical
# properties are paired with their physical counterparts, and color-scheme
# before every color, because it decides what light-dark() picks.
_FIRST = (
    "writing-mode",
    "color-scheme",
    "color",
    "font-family",
    "font-size",
    "font-weight",
    "line-height",
    "direction",
)
_LAST = ("float", "display", *_BORDER_WIDTHS, "outline-color", "outline-width")
_REST = (
    tuple(
        name
        for name in properties.LONGHANDS
        if name not in _FIRST
        and name not in _LAST
        and name not in properties.LOGICAL_LONGHANDS
    )
    + _LAST
)
_COMPUTE_ORDER = _FIRST + _REST
# With registered properties, ``color`` waits for the font: a custom property
# it reads may be in ``em``, and none of the three can read it.
_FIRST_REGISTERED = (
    "writing-mode",
    "color-scheme",
    "font-family",
    "font-size",
    "line-height",
    "color",
    "font-weight",
    "direction",
)
# The overflow values that make a box a scroll container (CSS Overflow 3
# section 3.1); visible and clip are the non-scrollable ones.
_SCROLLABLE_OVERFLOWS = frozenset(("hidden", "scroll", "auto"))
_INHERITED_SET = frozenset(
    name for name, prop in properties.LONGHANDS.items() if prop.inherited
)
_PHYSICAL_TO_LOGICAL = {
    key: {phys: log for log, phys in mapping.items()}
    for key, mapping in properties.LOGICAL_TO_PHYSICAL.items()
}
_SPECIAL_COMPUTE_KEYS = frozenset(
    {
        *_FIRST,
        *_LAST,
        "position",
        "border-top-style",
        "border-right-style",
        "border-bottom-style",
        "border-left-style",
        "outline-style",
        "-webkit-line-clamp",
        "-webkit-box-orient",
        "overflow-x",
        "overflow-y",
    }
)


def _find_color_initial_names() -> tuple[str, ...]:
    """Return every non-inherited longhand whose initial value reads ``color``.

    Derived from ``properties.LONGHANDS`` by computing every initial value under
    two contexts with different ``color`` values and default ``outline-style``.
    On the ``_compute_style`` fast path (non-root, ``parent is not None``, no
    custom properties, no logical declarations, no ``_SPECIAL_COMPUTE_KEYS``):

    - ``_FIRST`` (``writing-mode``, ``color-scheme``, ``color``,
      ``font-size``, ``font-weight``, ``line-height``, ``direction``) and
      ``_LAST`` (``float``, ``display``, border widths, ``outline-color``,
      ``outline-width``), plus ``position``, ``border-*-style``,
      ``outline-style``, ``-webkit-line-clamp``, ``-webkit-box-orient``, and
      ``overflow-x``/``overflow-y`` are excluded, and logical properties are
      excluded by ``logical_info is None``.
    - Therefore ``outline-style`` and all ``border-*-style`` are ``"none"``
      (so border/outline widths compute to ``0.0`` and ``outline-color``'s
      ``"auto"`` initial value resolves to ``context.color``), ``color``
      equals ``parent["color"]``, no non-inherited initial value has non-zero
      font-relative/viewport units or ``light-dark()``, ``display``
      blockification from ``parent._layout_display`` is applied in
      ``_base_values``, and ``content`` for ``::before``/``::after`` is
      adjusted in ``_compute_style``.
    - Thus these ``_COLOR_INITIAL_NAMES`` (the four ``border-*-color``, four
      ``border-{block,inline}-*-color``, ``outline-color``, and
      ``text-decoration-color``) are the complete set of initial values that
      still depend on the element's ``color`` on the fast path.
    """
    ctx_a = properties.ComputeContext(
        computed={"color": values.Color(0.0, 0.0, 0.0, 1.0)},
        parent=None,
        root_font_size=16.0,
        viewport=(0.0, 0.0),
        is_root=False,
    )
    ctx_b = properties.ComputeContext(
        computed={"color": values.Color(1.0, 2.0, 3.0, 1.0)},
        parent=None,
        root_font_size=16.0,
        viewport=(0.0, 0.0),
        is_root=False,
    )
    return tuple(
        name
        for name, prop in properties.LONGHANDS.items()
        if not prop.inherited
        and prop.compute(prop.initial, ctx_a) != prop.compute(prop.initial, ctx_b)
    )


_COLOR_INITIAL_NAMES = _find_color_initial_names()


_ALL_LONGHANDS = properties.SHORTHANDS["all"].longhands
_ALL_LONGHAND_SET = frozenset(_ALL_LONGHANDS)
# logical property group -> its longhands, logical and physical.
_GROUP_MEMBERS = {
    group: tuple(
        name
        for name, (other, _) in properties.LOGICAL_GROUP.items()
        if other == group and name in _ALL_LONGHAND_SET
    )
    for group, _ in properties.LOGICAL_GROUP.values()
}


def _names_under_all(declared):
    """The longhands that need their own cascade when ``all`` is declared too:
    the ones declared by name, and with any logical one its whole group."""
    names = _ALL_LONGHAND_SET.intersection(declared)
    groups = {
        properties.LOGICAL_GROUP[name][0]
        for name in names
        if name in properties.LOGICAL_LONGHANDS
    }
    for group in groups:
        names = names.union(_GROUP_MEMBERS[group])
    return names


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


def _normalize_pseudo_element(value):
    """CSSOM's ``getComputedStyle`` pseudo-element argument, normalized.

    The argument must be ``"::name"`` for one of the eight pseudo-elements
    this engine supports, or the one-colon spelling that only the four CSS 2
    pseudo-elements have (``":before"``, ``":after"``, ``":first-line"``,
    ``":first-letter"``), ASCII case-insensitive, as the selector parser
    reads names. Callers treat ``None`` and ``""`` as the element itself,
    as CSSOM does. Anything else raises ``ValueError``: CSSOM would quietly
    use the element for a string without a leading colon and return an empty
    style for an unknown pseudo-element, but a Python caller is better
    served by an error. The return value is the lowercase name without
    colons, the form the selector engine stores.
    """
    if not isinstance(value, str):
        raise TypeError(f"pseudo-element {value!r} must be a string")
    if value.startswith("::") and "(" in value:
        # ``::highlight(name)``: the selector parser reads the argument.
        try:
            parsed = selectors.compile(value).selectors
        except selectors.SelectorError:
            parsed = ()
        if len(parsed) == 1:
            name = parsed[0].pseudo_element
            if name is not None and name.startswith("highlight("):
                return name
        raise ValueError(f"unsupported pseudo-element {value!r}")
    if value.startswith("::"):
        name = selectors._ascii_lower(value[2:])
    elif value.startswith(":"):
        name = selectors._ascii_lower(value[1:])
        if name not in selectors._LEGACY_PSEUDO_ELEMENTS:
            raise ValueError(
                f"pseudo-element {value!r} has no one-colon spelling; write '::{name}'"
            )
    else:
        raise ValueError(
            f"pseudo-element {value!r} must be written with a leading colon"
        )
    if name not in selectors._PSEUDO_ELEMENTS:
        raise ValueError(f"unsupported pseudo-element {value!r}")
    return name


# What applies to a highlight pseudo-element (css-pseudo-4, "Styling
# Highlights"), besides custom properties.
_HIGHLIGHT_PROPERTIES = tuple(
    name
    for name in (
        "color",
        "background-color",
        "text-decoration-line",
        "text-decoration-style",
        "text-decoration-color",
        "text-decoration-thickness",
        "text-decoration-skip-ink",
        "text-underline-offset",
        "text-underline-position",
        "text-shadow",
        "fill",
        "stroke",
        "stroke-width",
    )
    if name in properties.LONGHANDS
)


def _is_highlight(name):
    return name in selectors._HIGHLIGHT_PSEUDO_ELEMENTS or name.startswith("highlight(")


def _element_ancestor_keys(element, quirks=False):
    """The id, class and type keys one element adds to the filter multiset.

    Built from exactly the reads the matcher makes: ``get_attribute("id")``
    compared with ``==`` (or ASCII-lowercased in quirks mode),
    ``split_ascii_whitespace(get_attribute("class") or "")`` and
    ``local_name.lower()``. A key a selector requires must be missing only
    when the element cannot match, nothing weaker.
    """
    keys = [("type", element.local_name.lower())]
    element_id = element.get_attribute("id")
    if element_id is not None:
        keys.append(
            ("id", selectors._ascii_lower(element_id) if quirks else element_id)
        )
    class_value = element.get_attribute("class")
    if class_value:
        if quirks:
            class_value = selectors._ascii_lower(class_value)
        keys.extend(
            ("class", value) for value in selectors.split_ascii_whitespace(class_value)
        )
    return keys


@dataclass(frozen=True, slots=True)
class MatchedRule:
    """A style rule that matched an element.

    ``stylesheet`` is the sheet the rule belongs to, ``rule`` the
    :class:`~fastenough.css.stylesheet.StyleRule`, ``index`` its index in that
    sheet, ``source_order`` its document-order number in the whole sheet,
    ``specificity`` the specificity of the most specific complex
    selector in its list that matched, ``proximity`` the number of hops from
    the innermost scoping root to the subject (or ``None`` when unscoped or
    inline), and ``declarations`` the rule's raw
    declarations in source order. ``longhands`` holds the validated, expanded
    longhand declarations the cascade uses. ``origin`` and ``sheet_order``
    are the cascade inputs carried along for diagnostics and sorting. The
    enclosing ``@media``, ``@supports`` or ``@layer`` chain is reached through
    ``rule.parent_rule``, and ``layer`` is the rule's full cascade layer path
    (``()`` when unlayered).

    The inline ``style`` attribute is a pseudo-entry: ``inline`` is true,
    ``stylesheet`` and ``rule`` are ``None``, ``index`` is 0, ``specificity``
    is ``(0, 0, 0)`` (it beats selectors by origin rank, not specificity),
    ``proximity`` is ``None``, ``layer`` is ``()``, and ``declarations`` are
    the parsed style attribute.
    It is always the last entry of :meth:`StyleResolver.matched_rules`.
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
    layer: tuple = ()
    proximity: int | None = None


class ComputedStyle(Mapping[str, Any]):
    """The computed style of one element: a read-only mapping.

    Keys are every supported longhand name plus any custom properties the
    element or an ancestor declares. Values are computed values: keywords as
    lowercase strings, lengths as ``float`` pixels, percentages as
    :class:`~fastenough.css.values.Percentage`, colors as
    :class:`~fastenough.css.values.Color`, and so on. Custom property values
    are tuples of component values with every ``var()`` substituted; an absent
    custom property is the guaranteed-invalid value.

    Treat every value as read-only. Custom property tuples and the parser
    objects nested inside them are shared between elements and with the
    stylesheet, so mutating one would change every style that uses it. To
    change styles, edit the stylesheet or the DOM and build a new
    :class:`StyleResolver`. Elements whose inputs are equal (matched rules,
    parent style, rootness) may share one :class:`ComputedStyle` object,
    so do not use object identity to tell elements apart.

    With ``@property`` rules, a registered property's value is its computed
    form (lengths in pixels, say), still as component values, and one with an
    initial value is a key of every style.
    """

    __slots__ = (
        "_cq_axes",
        "_custom_sizes",
        "_element_dependent",
        "_font_medium",
        "_has_custom",
        "_layout_display",
        "_line_clamp",
        "_quirky_margins",
        "_root_font_size",
        "_root_line_height",
        "_values",
    )

    def __init__(
        self,
        values: Mapping[str, Any],
        has_custom: bool = False,
        custom_sizes: Mapping[str, int] | None = None,
    ) -> None:
        self._values = values
        self._has_custom = has_custom
        self._custom_sizes = {} if custom_sizes is None else custom_sizes
        self._font_medium = True
        # Set to the real value by ``StyleResolver._compute_style``: the
        # root element's computed ``font-size``, which every non-root style
        # copies from its parent style and which is the reference for
        # ``rem``. The default is the initial font size, which is also
        # what a root element computes with.
        self._root_font_size = 16.0
        # Which vertical margins layout treats as quirky (quirks mode only):
        # 1 for ``margin-top``, 2 for ``margin-bottom``. See ``_quirks``.
        self._quirky_margins = 0
        # How many lines a ``display: -webkit-box`` element clamps to, or 0.
        # Its computed ``display`` is ``flow-root`` or ``inline-block``, which
        # does not tell it from an element that says so.
        self._line_clamp = 0
        # The same for ``rlh``: the root element's used line height.
        self._root_line_height = 16.0 * properties.LINE_HEIGHT_NORMAL
        disp = values.get("display")
        self._layout_display = None if disp == "contents" else disp
        # Set by ``StyleResolver._compute_style``: whether a computed value
        # depends on the element's own attributes (a ``content`` value that
        # holds or may produce ``attr()``). Such a style is cached per
        # element only, never in the sharing caches, whose keys do not
        # name the attributes.
        self._element_dependent = False
        # Bitmask of container-unit axes read while computing this style.
        self._cq_axes = 0

    def __getitem__(self, name: str) -> Any:
        return self._values[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __repr__(self) -> str:
        return f"ComputedStyle({len(self._values)} properties)"


class _Invalid:
    """The guaranteed-invalid value of a property that has an initial value."""

    __slots__ = ()


_INVALID = _Invalid()


class _RegisteredStyle(ComputedStyle):
    """A style of a resolver with ``@property`` rules.

    ``_values`` holds what is the element's own; the initial values of
    registered properties are one mapping that every style shares, and
    :data:`_INVALID` in ``_values`` hides one.
    """

    __slots__ = ("_initials",)

    def __getitem__(self, name: str) -> Any:
        try:
            value = self._values[name]
        except KeyError:
            return self._initials[name]
        if value is _INVALID:
            raise KeyError(name)
        return value

    def __iter__(self) -> Iterator[str]:
        values = self._values
        for name, value in values.items():
            if value is not _INVALID:
                yield name
        for name in self._initials:
            if name not in values:
                yield name

    def __len__(self) -> int:
        values, initials = self._values, self._initials
        shared = 0
        for name, value in values.items():
            if name in initials:
                # Once for the initial value this hides or replaces, and once
                # more when there is nothing to show for it.
                shared += 2 if value is _INVALID else 1
        return len(values) + len(initials) - shared


class _RegisteredCustoms:
    """The custom properties of one element when some are registered.

    Unlike :meth:`StyleResolver._custom_properties`, the values here can
    depend on the element's own computed values, so they are resolved in
    stages: what ``writing-mode``, ``font-size`` and ``line-height`` read
    first, then the rest. Within a stage the order is that of the ``var()``
    references, so a reference reads a computed value.

    ``values`` and ``sizes`` are what the style stores. Also the ``lookup``
    for ``var()``, since a missing name may still have an initial value.
    """

    def __init__(self, registry, cascaded, parent, inherit_all=False):
        self.registry = registry
        self.parent = parent
        values = self.values = {}
        sizes = self.sizes = {}
        if parent is not None:
            local = () if inherit_all else registry.local
            parent_sizes = parent._custom_sizes
            for name, value in parent._values.items():
                if name.startswith("--") and name not in local:
                    values[name] = value
                    size = parent_sizes.get(name)
                    if size is None:
                        size = properties.component_size(value)
                    sizes[name] = size
        self.declared = {
            name: declaration
            for name, declaration in cascaded.items()
            if name.startswith("--")
        }
        self.pending = dict.fromkeys(self.declared)
        self._references: dict = {}

    def __call__(self, name):
        value = self.values.get(name)
        if value is _INVALID:
            return None
        if value is not None:
            return value, self.sizes[name]
        value = self.registry.initials.get(name)
        if value is None:
            return None
        return value, self.registry.initial_sizes[name]

    def _referenced(self, name):
        """The declared custom properties that ``name``'s value reads."""
        found = self._references.get(name)
        if found is None:
            value = self.declared[name].value
            found = ()
            if not isinstance(value, str) and properties._contains_var(value):
                declared = self.declared
                found = tuple(
                    sorted(
                        reference
                        for reference in properties.var_references(value)
                        if reference in declared
                    )
                )
            self._references[name] = found
        return found

    def resolve(self, names, context, forbidden=0):
        """Resolve ``names`` and what they reference.

        ``forbidden`` are the dependency flags that would make a cycle with
        the property that reads ``names``. Return whether there is one.
        """
        pending = self.pending
        stack = [name for name in names if name in pending]
        if not stack:
            return False
        closure = dict.fromkeys(stack)
        while stack:
            for reference in self._referenced(stack.pop()):
                if reference in pending and reference not in closure:
                    closure[reference] = None
                    stack.append(reference)
        graph = {
            name: [item for item in self._referenced(name) if item in closure]
            for name in closure
        }
        cycles = _cycle_members(graph)
        for name in cycles:
            self._invalid(name)
        cyclic = set()
        for name in _dependency_order(graph, cycles):
            if (cyclic and not cyclic.isdisjoint(graph[name])) or self._compute(
                name, context, forbidden
            ):
                cyclic.add(name)
                self._invalid(name)
        for name in closure:
            del pending[name]
        return not cyclic.isdisjoint(names)

    def _set(self, name, value, size):
        if value is self.registry.initials.get(name):
            self.values.pop(name, None)
            self.sizes.pop(name, None)
        else:
            self.values[name] = value
            self.sizes[name] = size

    def _remove(self, name):
        """Leave the initial value, or nothing without one."""
        self.values.pop(name, None)
        self.sizes.pop(name, None)

    def _inherit(self, name):
        parent = self.parent
        value = None if parent is None else parent._values.get(name)
        if value is None:
            # The parent has the initial value, or nothing at all.
            self._remove(name)
        else:
            size = parent._custom_sizes.get(name)
            if size is None:
                size = properties.component_size(value)
            self._set(name, value, size)

    def _invalid(self, name):
        """Invalid at computed-value time: a registered property with a type
        is unset, any other is the guaranteed-invalid value (as in Chrome
        for ``syntax: "*"``, even with an initial value)."""
        rule = self.registry.rules.get(name)
        if name not in self.registry.typed:
            if name in self.registry.initials:
                self.values[name] = _INVALID
                self.sizes[name] = 0
            else:
                self._remove(name)
        elif rule.inherits:
            self._inherit(name)
        else:
            self._remove(name)

    def _keyword(self, name, keyword):
        rule = self.registry.rules.get(name)
        if keyword == "initial":
            self._remove(name)
        elif keyword == "inherit" or rule is None or rule.inherits:
            self._inherit(name)
        else:
            self._remove(name)

    def _compute(self, name, context, forbidden):
        """Set one declared property. Return true, and set nothing, when its
        value depends on something ``forbidden``."""
        declaration = self.declared[name]
        value = declaration.value
        if isinstance(value, str) and value in properties.CSS_WIDE_KEYWORDS:
            self._keyword(name, value)
            return False
        registry = self.registry
        substituted = properties._contains_var(value)
        size = None
        if substituted:
            result = properties.substitute_vars(value, self)
            if result is None:
                self._invalid(name)
                return False
            value, size = result
            if name in registry.rules:
                # A fallback can produce a CSS-wide keyword.
                keyword = properties._is_css_wide(value)
                if keyword:
                    self._keyword(name, keyword)
                    return False
        if name not in registry.typed:
            if size is None:
                size = properties.component_size(value)
            self._set(name, value, size)
            return False
        flags = _registered.dependencies(value, system_colors=True)
        if flags & forbidden:
            return True
        if substituted:
            key = (name, serialize.component_values_text(value))
        else:
            key = (name, id(declaration))
        computed = registry.value(key, flags, value, context, declaration)
        if computed is None:
            self._invalid(name)
        else:
            self._set(name, *computed)
        return False

    def prepare(self, name, cascaded, context):
        """Resolve what the longhand ``name`` of ``_FIRST_REGISTERED`` needs,
        before it is computed. Return whether it is in a cycle."""
        root = _registered.ROOT_LINE if context.is_root else 0
        if name == "writing-mode":
            names = _longhand_references(cascaded, "writing-mode")
            names |= _longhand_references(cascaded, "color-scheme")
            self.resolve(names, context, _registered.FONT | _registered.LINE | root)
        elif name == "font-size":
            forbidden = _registered.FONT | _registered.LINE | root
            if context.is_root:
                forbidden |= _registered.ROOT
            names = _longhand_references(cascaded, "font-size")
            if names and cascaded["font-size"].value.property == "font":
                # Chrome 158 sees no cycle through the shorthand, against the
                # draft, and computes the properties with the parent's size.
                parent = context.parent
                context.computed["font-size"] = (
                    16.0 if parent is None else parent["font-size"]
                )
                self.resolve(names, context)
                del context.computed["font-size"]
                return False
            return self.resolve(names, context, forbidden)
        elif name == "line-height":
            names = _longhand_references(cascaded, "line-height")
            return self.resolve(names, context, _registered.LINE | root)
        elif name == "color":
            self.resolve(tuple(self.pending), context)
        return False


def _longhand_references(cascaded, name):
    declaration = cascaded.get(name)
    if declaration is None or not isinstance(
        declaration.value, properties.PendingSubstitution
    ):
        return set()
    return properties.var_references(declaration.value.value)


@dataclass(frozen=True, slots=True)
class _ValidatedDeclaration:
    """Source-level declaration data shared by rules and inline styles."""

    declarations: tuple
    longhands: tuple


@dataclass(frozen=True, slots=True)
class _CustomDeclarations:
    """The per-declaration-set half of the custom property cache.

    ``raw`` holds the values that still contain ``var()``; ``graph``,
    ``cycles`` and ``order`` are computed from it once. ``external`` names
    reference an inherited value and are the second cache key's names.
    ``declarations`` keeps the declaration objects whose ``id`` is in the key
    alive, so an id cannot be reused for a different object.
    """

    raw: dict
    graph: dict
    cycles: set
    order: list
    external: tuple
    declarations: tuple


def _validate_declarations(declarations, quirks=False):
    longhands = []
    for position, declaration in enumerate(declarations):
        parsed = (
            properties.parse_declaration(
                declaration.name, declaration.value, quirks=True
            )
            if quirks
            else properties.parse_declaration(declaration.name, declaration.value)
        )
        if parsed is None:
            continue
        parsed = properties.collapse_all(declaration.name, parsed)
        for name, value in parsed.items():
            longhands.append(
                properties.LonghandDeclaration(
                    name, value, declaration.important, position
                )
            )
    return _ValidatedDeclaration(tuple(declarations), tuple(longhands))


def _quirky_margins(sides, cascaded, matched, computed) -> int:
    """The ``sides`` of an element's vertical margins (1 top, 2 bottom) whose
    winning declaration comes from a user-agent sheet and is not zero (as for
    a list inside a list, which has no margin to drop). A form's start margin
    has no declaration at all, and is quirky."""
    user_agent = {
        id(declaration)
        for entry in matched
        if entry.origin is Origin.USER_AGENT
        for declaration in entry.longhands
    }
    result = 0
    for bit, name in ((1, "margin-top"), (2, "margin-bottom")):
        if not sides & bit:
            continue
        declaration = cascaded.get(name)
        if declaration is None:
            if bit == 1 and sides & 4:
                result |= bit
        elif computed[name] != 0.0 and id(declaration) in user_agent:
            result |= bit
    return result


def _registered_style(registry, values_, custom, custom_sizes):
    has_custom = bool(custom) or bool(registry.initials)
    style = _RegisteredStyle(values_, has_custom, custom_sizes)
    style._initials = registry.initials
    return style


def _content_depends_on_element(cascaded) -> bool:
    """Whether the computed ``content`` reads the element's own attributes.

    True when the winning declaration holds an ``attr()`` item or is still
    pending substitution, where ``var()`` could produce one. Such a style
    depends on inputs the sharing caches' keys do not name, so the resolver
    keeps it per element only (CSS Content 3 §1: ``attr()`` computes to the
    originating element's attribute value).
    """
    declaration = cascaded.get("content")
    if declaration is None:
        return False
    value = declaration.value
    if isinstance(value, values.ContentWithAlt):
        return any(isinstance(item, values.AttrValue) for item in value.items) or any(
            isinstance(item, values.AttrValue) for item in value.alt
        )
    if isinstance(value, tuple):
        return any(isinstance(item, values.AttrValue) for item in value)
    return isinstance(value, properties.PendingSubstitution)


class StyleResolver:
    """Resolve cascaded and computed values for elements against stylesheets.

    ``document_mode`` is the document's mode. ``"quirks"`` adds the rules the
    HTML Standard gives only that mode, on top of the default user-agent sheet
    (without that sheet there are none).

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

    Media queries and root-sheet state (``StyleSheet.disabled`` and
    ``StyleSheet.media``) are evaluated once, while the sheets are indexed. A
    different viewport, media type, or toggled ``sheet.disabled`` therefore
    needs a new resolver; that fits the caching model below.

    The rule index is built at the same time: a complex selector goes under
    every key of its subject compound's ``index_keys``, and an element is
    tested only against the buckets whose key it produces, so a candidate
    selector's subject compound can match. The attribute buckets are
    probed per element through ``get_attribute`` (the case-preserved
    spellings the selectors used, on foreign elements, whose
    ``get_attribute`` is case-sensitive), the state bucket only for an
    element with a ``pseudo_class_state`` hook, and a selector whose
    ``index_keys`` is empty (``:heading(7)``, an all-dropped ``:is()``) is
    indexed nowhere because it can never match. Before a candidate is
    matched, its ``ancestor_keys``, the plain id, class and type filters
    of the compounds its selector requires on the ancestor chain, are
    looked up in a multiset of the element's ancestors' keys (see
    :meth:`_ancestor_counts`): a key with no count rejects the candidate,
    exactly, because a match would have put the key there.

    The resolver caches matches and computed styles per element in plain
    dicts, using the element's identity hash (``dom`` does not override
    ``__eq__``). On top of that, two caches share work between elements
    whose results must be equal: the cascaded winners are cached per
    cascade signature (the matched-rule list's identities plus the
    ``style`` attribute text, kept in one canonical object per distinct
    signature), and the computed style is cached per (signature, parent
    style identity, rootness), so equal-input elements share one
    :class:`ComputedStyle` object and equal-valued styles are interned
    to one object. See the module docstring for why those keys are
    exact. DOM or stylesheet mutation invalidation is a later concern:
    build a new resolver after changing either.
    """

    def __init__(
        self,
        user_agent: Any = _DEFAULT_USER_AGENT,
        user: StyleSheet | Iterable[StyleSheet] | None = (),
        author: StyleSheet | Iterable[StyleSheet] | None = (),
        viewport: tuple[int | float, int | float] | None = None,
        media: MediaContext | None = None,
        document_mode: str = "no-quirks",
        container_sizes: Callable[[SelectableElement], tuple[float, float] | None]
        | None = None,
    ) -> None:
        if user_agent is _DEFAULT_USER_AGENT:
            user_agent = default_stylesheet()
        user_agent_sheets = _as_stylesheets(user_agent)
        self.document_mode = document_mode
        self._legacy_bitmap_font_sizes = False
        self._quirks_mode = document_mode == "quirks"
        # Limited-quirks mode has none of the quirks rules. They extend the
        # default user-agent sheet, so without it there are none either.
        self._quirks = self._quirks_mode and any(
            sheet is default_stylesheet() for sheet in user_agent_sheets
        )
        if self._quirks:
            user_agent_sheets = [*user_agent_sheets, quirks_stylesheet()]
        self.stylesheets = {
            Origin.USER_AGENT: user_agent_sheets,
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
        self._prefers_dark = media.prefers_color_scheme == "dark"
        self._index = {}
        # Rules whose selector ends in a pseudo-element, indexed by the
        # pseudo-element's lowercase name into per-name rule buckets and
        # attribute probe tables matching ``_index`` and ``_attr_probe``.
        # The element path never reads this index, so a pseudo-element rule
        # cannot change an element's own style, and an element pass pays
        # nothing for it.
        self._pseudo_index = {}
        self._pseudo_attr_probe = {}
        # Attribute names with a bucket, each mapped to the case-preserved
        # spellings its selectors used, probed per element in _candidates.
        self._attr_probe = {}
        # The exact ancestor filter's state: the path of the last element's
        # ancestors (strong references, so no id is reused while held), the
        # position of each path element, and the multiset of their keys.
        # A DOM mutation needs a new resolver, so nothing is invalidated.
        self._ancestor_path = []
        self._ancestor_positions = {}
        self._ancestor_multiset = {}
        self._has_ancestor_keys = False
        self._quirks_ancestor_keys = {}
        self._matched_cache = {}
        # The same pair for pseudo-element queries, keyed by (element,
        # name); the keys hold strong references to the elements.
        self._pseudo_matched_cache = {}
        self._pseudo_computed_cache = {}
        # The properties a highlight's ``currentcolor`` is inherited for.
        self._highlight_current = {}
        # One MatchedRule per (rule, specificity, origin, order): the fields
        # depend on nothing else, and the entry itself holds the rule, so
        # the id in the key stays valid. Bounded by the index size.
        self._matched_rule_cache = {}
        # Cascaded winners keyed by the cascade signature (the matched
        # tuple's identities plus the style text): the winners depend only
        # on the matched-rule list and resolver constants, so elements with
        # the same signature share one dict. The entry holds the matched
        # tuple, keeping the ids in the key alive.
        self._cascaded_cache = {}
        # One canonical signature object per distinct signature: elements
        # with equal matched rules and style text share it, so the ids in
        # it are stored once per distinct matched list, not once per
        # element. The entry holds the signature and a matched tuple that
        # produced it, keeping every id in the key alive.
        self._signature_cache = {}
        # Presentational hint declarations per distinct hint tuple (the
        # tuple is plain strings, so it is its own stable key).
        self._hint_cache = {}
        # Computed styles keyed by (cascade signature, parent style
        # identity, rootness): a hit skips the cascade and the compute
        # entirely, and the same ComputedStyle object is shared by every
        # element with that key. The entry holds the matched tuple and the
        # parent style, keeping every object whose id is in the key alive.
        self._style_cache = {}
        # Computed styles interned by (values, root font size): two styles
        # with equal values are interchangeable (the custom sizes are
        # derived from the values), so the second reuses the first object
        # and equal parents gain one identity, which raises the style
        # cache's hit rate. A style with an unhashable value is not
        # interned.
        self._style_intern_cache = {}
        self._initial_values = None
        self._base_cache = {}
        self._fast_path = True
        self._computed_cache = {}
        # One memo for inner selector matching, shared for the resolver's
        # lifetime. Only inner selectors (behind :is()-like pseudo-classes
        # or &) are memoized, so top-level rule matches never add entries.
        # A resolver is already invalid after a DOM mutation, so element
        # identities in the memo cannot go stale under it.
        self._selector_cache = (
            {selectors._QUIRKS_KEY: True} if self._quirks_mode else {}
        )
        # Custom property caches, per resolver so an edited stylesheet or a new
        # media context is never served stale results. Level one is keyed by
        # the element's custom declarations, level two also by the inherited
        # values of the names they reference but do not declare.
        self._custom_decl_cache = {}
        self._all_cache = {}
        self._custom_value_cache = {}
        self._declaration_size_cache = {}
        # Layer order is built while indexing because only matching
        # conditional blocks declare layers. Each origin keeps the children of
        # every layer in first-declaration order, and a set of declared paths.
        self._layer_children = {origin: {} for origin in Origin}
        self._layer_declared = {origin: set() for origin in Origin}
        # Keyframes seen while indexing, with the sheet position they need
        # for the layer-order decision. A sheet without keyframes pays one
        # empty list.
        self._keyframe_candidates = []
        self._font_face_candidates = []
        self._property_candidates = []
        # Scoped rule metadata and per-resolver caches (allocated only when used;
        # ``self._has_scopes`` keeps pages without @scope on the fast path).
        self._rule_scopes = {}
        self._scope_owner_root = {}
        self._scope_start_filters = {}
        self._depth_cache = {}
        self._self_keys_cache = {}
        self._compound_match_cache = {}
        self._scope_active_cache = {}
        self._selector_shape_cache = {}
        self._scope_guard_cache = {}
        self._root_guard_cache = {}
        # Container query state: optional size provider, per-element size cache,
        # rule container chains, and per-resolver container lookup/eval caches.
        self._container_sizes = container_sizes
        self._container_size_cache = {}
        self._container_dep_sink: set[Any] | None = None
        self._rule_containers = {}
        self._container_ancestor_cache = {}
        self._container_caps_cache = {}
        self._container_nearest_any_cache = {}
        self._container_chain_cache = {}
        self._container_shared_chain_cache = {}
        self._container_style_sig_cache = {}
        self._container_sig_transparent_cache = {}
        self._container_cond_cache = {}
        self._container_eval_cache = {}
        self._container_style_eval_cache = {}
        self._container_ctx_cache = {}
        self._container_custom_text_cache = {}
        self._canon_cond_cache = {}
        self._canon_cond_list_cache = {}
        self._canon_chain_cache = {}
        for origin, sheets in self.stylesheets.items():
            for order, sheet in enumerate(sheets):
                self._index_sheet(sheet, origin, order)
        self._has_scopes = bool(self._rule_scopes)
        self._has_containers = bool(self._rule_containers)
        self._container_uses_parent = (
            any(cond.uses_parent for cond in self._canon_cond_cache.values())
            if self._has_containers
            else False
        )
        self._container_has_range = (
            any(cond.has_range for cond in self._canon_cond_cache.values())
            if self._has_containers
            else False
        )
        self._container_queried_custom = (
            tuple(
                sorted(
                    {
                        name
                        for cond in self._canon_cond_cache.values()
                        if cond.name is None and cond.req_mask == 0
                        for name in cond.custom_names
                    }
                )
            )
            if self._has_containers
            else ()
        )
        if self._has_scopes:
            self._selector_cache[selectors._MULTI_SCOPE_KEY] = True
        self._layer_order = {}
        self._layer_position = {}
        for origin in Origin:
            flat = self._flatten_layers(origin)
            self._layer_order[origin] = flat
            positions = {path: index for index, path in enumerate(flat)}
            # Unlayered rules are the implicit outer layer, after every
            # explicit layer, for both normal and important declarations.
            positions[()] = len(flat)
            self._layer_position[origin] = positions
        self._has_layers = {
            origin: bool(self._layer_order[origin]) for origin in Origin
        }
        self._any_layers = any(self._has_layers.values())
        self._keyframes = self._build_keyframes()
        # ``None`` without any ``@property`` rule, which keeps custom
        # properties on their unregistered paths.
        self._registry = self._build_registry()
        self._font_faces, self._font_faces_by_family = self._build_font_faces()

    def _build_keyframes(self):
        """Pick the winning ``@keyframes`` definition per name and origin.

        CSS Cascade 5's cascade-layers section: at-rules inside cascade
        layers use the layer order, and within one layer the last definition
        in document order wins. Unlayered definitions beat every explicit layer, as
        unlayered style declarations do. Across origins the normal cascade
        order applies, so an author definition beats a user and a user-agent
        one of the same name. A definition inside a false ``@media`` or
        ``@supports`` block was never indexed.
        """
        best = {origin: {} for origin in Origin}
        for origin, order, rule in self._keyframe_candidates:
            key = (
                _ORIGIN_RANKS[origin][0],
                self._layer_position[origin].get(rule.layer, -1),
                order,
                rule.source_order,
            )
            current = best[origin].get(rule.name)
            if current is None or key >= current[0]:
                best[origin][rule.name] = (key, rule)
        return {
            origin: {name: entry[1] for name, entry in rules.items()}
            for origin, rules in best.items()
        }

    def keyframes(self, name: str) -> KeyframesRule | None:
        """The winning :class:`KeyframesRule` named ``name``, or ``None``.

        Names are case-sensitive (CSS Animations 1 section 3). The lookup
        follows origin precedence: author, then user, then user agent, as
        :meth:`_build_keyframes` records the per-origin winners. The
        returned rule is the definition :func:`serialize_rule` writes back.
        """
        if not isinstance(name, str):
            return None
        for origin in (Origin.AUTHOR, Origin.USER, Origin.USER_AGENT):
            rule = self._keyframes[origin].get(name)
            if rule is not None:
                return rule
        return None

    def _build_registry(self):
        """The winning ``@property`` rule per name, ready for computing.

        As for ``@keyframes``: origin, then layer (unlayered last), then
        document order, which is what Chrome 158 does.
        """
        best = {}
        for origin, order, rule in self._property_candidates:
            key = (
                _ORIGIN_RANKS[origin][0],
                self._layer_position[origin].get(rule.layer, -1),
                order,
                rule.source_order,
            )
            current = best.get(rule.name)
            if current is None or key >= current[0]:
                best[rule.name] = (key, rule)
        if not best:
            return None
        rules = {name: entry[1] for name, entry in best.items()}
        return _registered.Registry(rules, self.viewport, self._prefers_dark)

    def registered_property(self, name: str) -> PropertyRule | None:
        """The :class:`PropertyRule` that registers ``name``, or ``None``.

        The winner is chosen by origin (author before user before user
        agent), then cascade layer (unlayered first), then document order.
        Rules inside false conditions and in disabled sheets do not count.
        """
        if self._registry is None or not isinstance(name, str):
            return None
        return self._registry.rules.get(name)

    def _build_font_faces(self):
        """Order usable ``@font-face`` rules by cascade precedence.

        CSS Fonts 4 section 4.1 & CSS Cascade 5 section 6.4: a rule without
        both ``font-family`` and ``src`` is never used; all usable faces stay
        available, and conflicting definitions of the same family and
        descriptors resolve by origin, cascade layer, sheet order and source
        order. Returning highest-precedence first lets a font matcher pick
        the first matching face.
        """
        ordered = sorted(
            self._font_face_candidates,
            key=lambda item: (
                _ORIGIN_RANKS[item[0]][0],
                self._layer_position[item[0]].get(item[2].layer, -1),
                item[1],
                item[2].source_order,
            ),
            reverse=True,
        )
        all_faces = tuple(item[2] for item in ordered)
        by_family = {}
        for rule in all_faces:
            key = rule.descriptors["font-family"].casefold()
            by_family.setdefault(key, []).append(rule)
        return all_faces, {k: tuple(v) for k, v in by_family.items()}

    def font_faces(self, family: str | None = None) -> tuple[FontFaceRule, ...]:
        """Usable :class:`FontFaceRule` objects in precedence order.

        Returns rules with both ``font-family`` and ``src`` from enabled
        stylesheets and matching conditional rules, ordered highest cascade
        precedence first (author unlayered latest, then author layers in
        descending layer order, then user, then user-agent). When
        ``family`` is given, filters case-insensitively to that family name.
        """
        if family is None:
            return self._font_faces
        if not isinstance(family, str):
            return ()
        return self._font_faces_by_family.get(family.casefold(), ())

    def _declare_layer(self, origin, path):
        """Record that ``path`` was declared, prefix layers first."""
        declared = self._layer_declared[origin]
        if path in declared:
            return
        children = self._layer_children[origin]
        parent = path[:-1]
        # Nested blocks arrive outer first, so the parent is usually known
        # already. This keeps deep nesting from rebuilding every prefix.
        if not parent or parent in declared:
            declared.add(path)
            children.setdefault(parent, []).append(path)
            return
        missing = [path]
        length = len(parent)
        while length and parent[:length] not in declared:
            missing.append(parent[:length])
            length -= 1
        for prefix in reversed(missing):
            declared.add(prefix)
            children.setdefault(prefix[:-1], []).append(prefix)

    def _flatten_layers(self, origin):
        """The explicit layer paths of one origin in ascending precedence.

        The walk is a post-order traversal of the layer tree: a layer's nested
        layers come before the layer's own implicit sub-layer, and the
        unlayered implicit outer layer is left out because it always sorts
        last.
        """
        children = self._layer_children[origin]
        flattened = []
        stack = [((), iter(children.get((), ())))]
        while stack:
            path, iterator = stack[-1]
            for child in iterator:
                stack.append((child, iter(children.get(child, ()))))
                break
            else:
                stack.pop()
                if path:
                    flattened.append(path)
        return tuple(flattened)

    def _record_selector_ancestors(self, selector):
        """Register ``selector.ancestor_keys`` for the resolver's ancestor filter."""
        if not selector.ancestor_keys:
            return
        self._has_ancestor_keys = True
        if self._quirks_mode and any(
            k[0] in ("id", "class") for k in selector.ancestor_keys
        ):
            self._quirks_ancestor_keys[id(selector)] = _quirks_keys(
                selector.ancestor_keys, True
            )

    def _index_sheet(self, sheet, origin, order):
        """Index one root sheet, descending into matching conditionals.

        ``order`` is the root sheet's position in its origin and stays the
        same for imported rules, which cascade as if written in place. An
        imported sheet's rules are visited when its ``@import`` is reached,
        and its layer is declared even when the sheet did not load. A
        disabled root sheet or one whose ``media`` does not match is skipped.
        """
        if sheet.disabled:
            return
        if sheet.media is not None and not sheet.media.matches(self.media):
            return
        owner_root = (
            sheet.owner_node.parent_element if sheet.owner_node is not None else None
        )
        stack = [(rule, sheet, (), False, None) for rule in reversed(sheet.rules)]
        while stack:
            rule, rule_sheet, scopes, dead_scope, containers = stack.pop()
            if isinstance(rule, MediaRule):
                if rule.media.matches(self.media):
                    stack.extend(
                        (child, rule_sheet, scopes, dead_scope, containers)
                        for child in reversed(rule.rules)
                    )
                continue
            if isinstance(rule, SupportsRule):
                if rule.matches:
                    stack.extend(
                        (child, rule_sheet, scopes, dead_scope, containers)
                        for child in reversed(rule.rules)
                    )
                continue
            if isinstance(rule, LayerBlockRule):
                self._declare_layer(origin, rule.layer)
                stack.extend(
                    (child, rule_sheet, scopes, dead_scope, containers)
                    for child in reversed(rule.rules)
                )
                continue
            if isinstance(rule, ContainerRule):
                child_containers = self._canonical_container_chain(
                    rule.conditions, containers
                )
                stack.extend(
                    (child, rule_sheet, scopes, dead_scope, child_containers)
                    for child in reversed(rule.rules)
                )
                continue
            if isinstance(rule, ScopeRule):
                child_dead = dead_scope
                if not child_dead:
                    if rule.start is None:
                        self._scope_owner_root[id(rule)] = (owner_root, rule)
                        if owner_root is None:
                            child_dead = True
                    else:
                        start_filter = _scope_start_filter(
                            rule.start, self._quirks_mode
                        )
                        self._scope_start_filters[id(rule)] = (start_filter, rule)
                        if start_filter[2]:
                            child_dead = True
                        else:
                            for selector in rule.start.selectors:
                                self._record_selector_ancestors(selector)
                    if not child_dead and rule.end is not None:
                        for selector in rule.end.selectors:
                            self._record_selector_ancestors(selector)
                child_scopes = (*scopes, rule)
                stack.extend(
                    (child, rule_sheet, child_scopes, child_dead, containers)
                    for child in reversed(rule.rules)
                )
                continue
            if isinstance(rule, LayerStatementRule):
                for layer in rule.layers:
                    self._declare_layer(origin, layer)
                continue
            if isinstance(rule, ImportRule):
                if rule.supports is not None and not rule.supports.matches:
                    continue
                if not rule.media.matches(self.media):
                    continue
                if rule.layer is not None:
                    self._declare_layer(origin, rule.layer)
                if rule.stylesheet is not None:
                    stack.extend(
                        (child, rule.stylesheet, scopes, dead_scope, containers)
                        for child in reversed(rule.stylesheet.rules)
                    )
                continue
            if isinstance(rule, KeyframesRule):
                self._keyframe_candidates.append((origin, order, rule))
                continue
            if isinstance(rule, PropertyRule):
                self._property_candidates.append((origin, order, rule))
                continue
            if isinstance(rule, FontFaceRule):
                if "font-family" in rule.descriptors and "src" in rule.descriptors:
                    self._font_face_candidates.append((origin, order, rule))
                continue
            if not isinstance(rule, StyleRule):
                continue
            if dead_scope:
                stack.extend(
                    (child, rule_sheet, scopes, dead_scope, containers)
                    for child in reversed(rule.rules)
                )
                continue
            if containers is not None:
                self._rule_containers[rule] = containers
            if scopes:
                req_key = None
                all_simple = len(scopes) == 1
                last_sf = self._scope_start_filters.get(id(scopes[-1]))
                if last_sf is not None:
                    anc, any_keys, _imp = last_sf[0]
                    if len(any_keys) == 1 and not anc:
                        req_key = any_keys[0]
                    else:
                        all_simple = False
                else:
                    all_simple = False
                self._rule_scopes[id(rule)] = (rule, scopes, req_key, all_simple)
            ranks = _ORIGIN_RANKS[origin]
            # The rule's importance is fixed at parse time, so the
            # per-element path never walks its declarations for it.
            important = any(item.important for item in rule.declarations)
            for selector in rule.selector.selectors:
                self._record_selector_ancestors(selector)
                if selector.pseudo_element is not None:
                    pseudo_name = selector.pseudo_element
                    index = self._pseudo_index.get(pseudo_name)
                    if index is None:
                        index = {}
                        self._pseudo_index[pseudo_name] = index
                    attr_probe = self._pseudo_attr_probe.get(pseudo_name)
                    if attr_probe is None and selector.index_attr_case is not None:
                        attr_probe = {}
                        self._pseudo_attr_probe[pseudo_name] = attr_probe
                else:
                    index = self._index
                    attr_probe = self._attr_probe
                # An ("attr", name) key lowers the attribute name, because
                # HTML lookups are case-insensitive; a foreign element is
                # probed with the spelling each selector used instead.
                case = selector.index_attr_case
                if case is not None:
                    name = selector.index_keys[0][1]
                    cases = attr_probe.get(name)
                    if cases is None:
                        attr_probe[name] = [case]
                    elif case not in cases:
                        cases.append(case)
                for key in selector.index_keys:
                    if self._quirks_mode and key[0] in ("id", "class"):
                        key = (key[0], selectors._ascii_lower(key[1]))
                    index.setdefault(key, []).append(
                        (rule_sheet, origin, order, rule, selector, ranks, important)
                    )
            stack.extend(
                (child, rule_sheet, scopes, dead_scope, containers)
                for child in reversed(rule.rules)
            )

    def layer_order(
        self, origin: Origin = Origin.AUTHOR
    ) -> tuple[tuple[str | AnonymousLayer, ...], ...]:
        """The explicit cascade layers of ``origin``, lowest precedence first.

        Paths are tuples of name segments and
        :class:`~fastenough.css.stylesheet.AnonymousLayer` instances. Nested
        layers come immediately before their parent, which is the parent's
        implicit sub-layer; the implicit unlayered outer layer is not
        included because it always sorts last.
        """
        return self._layer_order[origin]

    def _candidates(self, element):
        """Yield indexed selectors that can possibly match ``element``."""
        return self._candidates_in(element, self._index, self._attr_probe)

    def _candidates_in(self, element, index, attr_probe):
        """Yield indexed selectors from ``index`` that can possibly match ``element``.

        The element's keys mirror the matcher's reads exactly, so that a
        missing key means "cannot match": ``id`` and ``class`` through
        ``get_attribute``, the type as the lowercased local name (the full
        match applies ADR 0011's case rules), one ``get_attribute`` probe
        per indexed attribute name (the case-preserved spellings too on a
        foreign element, whose ``get_attribute`` is case-sensitive), and
        the state bucket only for an element with a
        ``pseudo_class_state`` hook, because without one an interaction
        pseudo-class is always false.
        """
        keys = [_UNIVERSAL]
        quirks = self._quirks_mode
        element_id = element.get_attribute("id")
        if element_id is not None:
            keys.append(
                ("id", selectors._ascii_lower(element_id) if quirks else element_id)
            )
        class_value = element.get_attribute("class")
        if class_value:
            if quirks:
                class_value = selectors._ascii_lower(class_value)
            for value in selectors.split_ascii_whitespace(class_value):
                keys.append(("class", value))
        # Type selectors are bucketed lowercased. Looking up the lowercased
        # local name finds both HTML names and foreign names written in any
        # case; the full match applies ADR 0011's case rules.
        keys.append(("type", element.local_name.lower()))
        if attr_probe:
            if is_html(element):
                for name in attr_probe:
                    if element.get_attribute(name) is not None:
                        keys.append(("attr", name))
            else:
                for name, cases in attr_probe.items():
                    for case in cases:
                        if element.get_attribute(case) is not None:
                            keys.append(("attr", name))
                            break
        if getattr(element, "pseudo_class_state", None) is not None:
            keys.append(("state",))
        for key in keys:
            yield from index.get(key, ())

    def _ancestor_counts(self, element):
        """The ancestor-key multiset for ``element``, kept on a path.

        The path stores the last element's ancestors from the root down to
        its parent, with each element's position in a dict by ``id``. A new
        element walks up from its parent to the nearest ancestor already on
        the path (running out of parents ends the walk), the path is popped
        back to that ancestor while the popped keys' counts are decremented,
        and the walked chain is pushed while its keys are incremented. In
        document order, the walk is amortized O(1) per element; any other
        order, including alternating between documents, costs at most one
        walk of the element's depth. A count that reaches zero leaves the
        dict, so "key in counts" is the filter's whole test. Like the
        selector memo, this state lives in the resolver, so a DOM mutation
        already requires a new one and nothing is ever invalidated.
        """
        counts = self._ancestor_multiset
        path = self._ancestor_path
        positions = self._ancestor_positions
        chain = []
        node = element.parent_element
        while node is not None and id(node) not in positions:
            chain.append(node)
            node = node.parent_element
        keep = 0 if node is None else positions[id(node)] + 1
        quirks = self._quirks_mode
        while len(path) > keep:
            popped = path.pop()
            del positions[id(popped)]
            for key in _element_ancestor_keys(popped, quirks):
                counts[key] -= 1
                if not counts[key]:
                    del counts[key]
        for node in reversed(chain):
            path.append(node)
            positions[id(node)] = len(path) - 1
            for key in _element_ancestor_keys(node, quirks):
                counts[key] = counts.get(key, 0) + 1
        return counts

    def _rule_matches(self, element):
        """Return the matching rules for ``element``."""
        candidates = self._candidates(element)
        if self._has_scopes:
            return self._match_candidates_scoped(element, candidates, None)
        return self._match_candidates(element, candidates, None)

    def _pseudo_rule_matches(self, element, name):
        """The matching rules for one pseudo-element of ``element``.

        The candidates come from ``name``'s own key-indexed buckets; the
        ancestor filter applies unchanged, because a pseudo-element
        selector's ``ancestor_keys`` describe the originating element's
        ancestors, and the compounds match through
        :meth:`~fastenough.css.selectors.ComplexSelector.matches` with the
        pseudo-element keyword.
        """
        index = self._pseudo_index.get(name)
        if not index:
            return ()
        candidates = self._candidates_in(
            element, index, self._pseudo_attr_probe.get(name)
        )
        if self._has_scopes:
            return self._match_candidates_scoped(element, candidates, name)
        return self._match_candidates(element, candidates, name)

    def _element_depth(self, element):
        """0-based depth of ``element`` from the tree root, cached iteratively."""
        cache = self._depth_cache
        entry = cache.get(id(element))
        if entry is not None:
            return entry[0]
        chain = []
        node = element
        while node is not None and id(node) not in cache:
            chain.append(node)
            node = node.parent_element
        depth = -1 if node is None else cache[id(node)][0]
        for item in reversed(chain):
            depth += 1
            cache[id(item)] = (depth, item)
        return depth

    def _nearest_compound_match(self, compound, element):
        """Nearest inclusive ancestor of ``element`` matching ``compound``."""
        if element is None:
            return None
        cache = self._compound_match_cache
        comp_id = id(compound)
        entry = cache.get((comp_id, id(element)))
        if entry is not None:
            return entry[0]
        chain = []
        node = element
        while node is not None and (comp_id, id(node)) not in cache:
            chain.append(node)
            node = node.parent_element
        current = None if node is None else cache[(comp_id, id(node))][0]
        selector_cache = self._selector_cache
        for item in reversed(chain):
            if selectors._match_compound(compound, item, selector_cache):
                current = item
            cache[(comp_id, id(item))] = (current, compound, item)
        return current

    def _selector_shape(self, selector):
        entry = self._selector_shape_cache.get(id(selector))
        if entry is not None:
            return entry[0]
        shape = _classify_scoped_selector(selector)
        self._selector_shape_cache[id(selector)] = (shape, selector)
        return shape

    def _passes_start_filter(self, scope_rule, self_keys, counts):
        """Quick inclusive-ancestor key check for ``scope_rule.start``."""
        entry = self._scope_start_filters.get(id(scope_rule))
        if entry is None:
            return True
        anc, any_keys, impossible = entry[0]
        if impossible:
            return False
        for key in anc:
            if key not in counts:
                return False
        if any_keys:
            for key in any_keys:
                if key in counts or key in self_keys:
                    return True
            return False
        return True

    def _candidate_end_selectors(self, element, end_selector, self_keys, counts):
        """The complex selectors in ``end_selector`` whose quick keys pass."""
        quirks = self._quirks_mode
        quirks_ancestors = self._quirks_ancestor_keys
        result = []
        for sel in end_selector.selectors:
            keys = (
                quirks_ancestors.get(id(sel), sel.ancestor_keys)
                if quirks
                else sel.ancestor_keys
            )
            if keys:
                present = True
                for key in keys:
                    if key not in counts:
                        present = False
                        break
                if not present:
                    continue
            if _element_matches_index_filter(element, sel, self_keys, quirks):
                result.append(sel)
        return result

    def _outer_constraint_ok(self, valid_outer, outer_node):
        if valid_outer is None:
            return True
        kind, payload = valid_outer
        if kind == "le":
            return _scope_farthest(outer_node).depth <= payload
        return any(_scope_has_root(outer_node, depth) for depth in payload)

    def _filter_parent_scope_nodes(
        self,
        element,
        scope_rule,
        parent_node,
        outer_node,
        outer_has_end,
        end_sels,
    ):
        """Keep only the roots in ``parent_node`` still active at ``element``."""
        if parent_node is None:
            return None
        check_outer = outer_has_end and parent_node.has_outer_constraint
        if not end_sels and not check_outer:
            return parent_node
        quirks = self._quirks_mode
        selector_cache = self._selector_cache
        # Fast path when a single-compound descendant limit (e.g. ``to (div)``)
        # already matches ``element``: it cuts off every strict ancestor root.
        active_end = []
        for sel in end_sels:
            shape = self._selector_shape(sel)
            if shape[0] == "descendant":
                _, tail, guard_sel, _ = shape
                if not tail.matches(element, selector_cache, quirks=quirks):
                    continue
                if guard_sel is None and len(tail.compounds) == 1:
                    return None
            active_end.append(sel)
        if not active_end and not check_outer:
            return parent_node
        # Walk from nearest to farthest; collect kept nodes until the tail is
        # completely unchanged, sharing the unchanged suffix without copying.
        kept_nodes = []
        dropped = False
        cur = parent_node
        while cur is not None:
            survives = True
            if check_outer and not self._outer_constraint_ok(
                cur.valid_outer, outer_node
            ):
                survives = False
            if survives and active_end:
                root = cur.root
                for sel in active_end:
                    if sel.matches(element, selector_cache, scope=root, quirks=quirks):
                        survives = False
                        break
            if survives:
                kept_nodes.append(cur)
            else:
                dropped = True
            cur = cur.prev
        if not dropped:
            return parent_node
        if not kept_nodes:
            return None
        tail = None
        for cur in reversed(kept_nodes):
            tail = _ScopeNode(cur.root, cur.depth, tail, cur.valid_outer)
        return tail

    def _check_new_scope_root(
        self,
        element,
        scope_rule,
        outer_node,
        outer_has_end,
        end_sels,
        self_keys,
        counts,
    ):
        """Return ``(is_root, valid_outer)`` for ``element`` under ``scope_rule``."""
        quirks = self._quirks_mode
        selector_cache = self._selector_cache
        valid_outer = None
        if scope_rule.start is None:
            owner_entry = self._scope_owner_root.get(id(scope_rule))
            if owner_entry is None or element is not owner_entry[0]:
                return (False, None)
            if outer_node is not None and outer_has_end:
                valid_outer = ("in", (outer_node.depth,))
        else:
            if not self._passes_start_filter(scope_rule, self_keys, counts):
                return (False, None)
            if outer_node is None or not scope_rule.start.scoped:
                if not scope_rule.start.matches(element, selector_cache, quirks=quirks):
                    return (False, None)
            elif not outer_has_end:
                matched = False
                for sel in scope_rule.start.selectors:
                    if (
                        self._match_scoped_selector(sel, element, outer_node, None)
                        is not None
                    ):
                        matched = True
                        break
                if not matched:
                    return (False, None)
            else:
                matched = False
                best_le = None
                exact_depths = set()
                for sel in scope_rule.start.selectors:
                    shape = self._selector_shape(sel)
                    if shape[0] == "descendant" and shape[2] is None:
                        prox = self._match_scoped_selector(
                            sel, element, outer_node, None
                        )
                        if prox is not None:
                            matched = True
                            max_depth = self._element_depth(element) - prox
                            if best_le is None or max_depth > best_le:
                                best_le = max_depth
                    else:
                        cur = outer_node
                        while cur is not None:
                            if sel.matches(
                                element, selector_cache, scope=cur.root, quirks=quirks
                            ):
                                matched = True
                                exact_depths.add(cur.depth)
                            cur = cur.prev
                if not matched:
                    return (False, None)
                if best_le is not None and not exact_depths:
                    valid_outer = ("le", best_le)
                elif best_le is not None:
                    # Combine: keep all roots matching either condition via exact set
                    cur = outer_node
                    while cur is not None:
                        if cur.depth <= best_le:
                            exact_depths.add(cur.depth)
                        cur = cur.prev
                    valid_outer = ("in", tuple(sorted(exact_depths)))
                else:
                    valid_outer = ("in", tuple(sorted(exact_depths)))
        # Check whether <scope-end> cuts the new root off at itself.
        # Selectors whose shape starts with :scope followed by " " or ">"
        # require a strict ancestor root and can never match scope=element.
        for sel in end_sels:
            if self._selector_shape(sel)[0] in (
                "descendant",
                "child_1",
                "child_2",
                "child_desc",
                "child_desc_1",
            ):
                continue
            if sel.matches(element, selector_cache, scope=element, quirks=quirks):
                return (False, None)
        return (True, valid_outer)

    def _element_self_keys(self, element):
        """Cached ``frozenset`` of ``element``'s own id, class and type keys."""
        cache = self._self_keys_cache
        entry = cache.get(id(element))
        if entry is not None:
            return entry[0]
        keys = frozenset(_element_ancestor_keys(element, self._quirks_mode))
        cache[id(element)] = (keys, element)
        return keys

    def _scope_cache_key(self, scopes):
        """Cache key for ``scopes``; top-level rules share by ``(start, end)``."""
        if len(scopes) == 1:
            rule = scopes[0]
            if rule.start is not None:
                return (id(rule.start), id(rule.end))
        return scopes

    def _active_scope_nodes(self, element, scopes, counts=None, self_keys=None):
        """Return the ``_ScopeNode`` chain of active roots for ``element``."""
        cache = self._scope_active_cache
        skey = self._scope_cache_key(scopes)
        entry = cache.get((id(element), skey))
        if entry is not None:
            return entry[0]
        num_levels = len(scopes)
        if num_levels == 1:
            scope_rule = scopes[0]
            parent = element.parent_element
            if parent is None:
                parent_scope_node = None
            else:
                pentry = cache.get((id(parent), skey))
                parent_scope_node = _MISSING if pentry is None else pentry[0]
            if parent_scope_node is not _MISSING:
                if counts is None:
                    counts = self._ancestor_counts(element)
                if self_keys is None:
                    self_keys = self._element_self_keys(element)
                if scope_rule.end is not None and (
                    parent_scope_node is not None
                    or scope_rule.start is None
                    or self._passes_start_filter(scope_rule, self_keys, counts)
                ):
                    end_sels = self._candidate_end_selectors(
                        element, scope_rule.end, self_keys, counts
                    )
                else:
                    end_sels = ()
                kept_node = self._filter_parent_scope_nodes(
                    element,
                    scope_rule,
                    parent_scope_node,
                    None,
                    False,
                    end_sels,
                )
                is_root, valid_outer = self._check_new_scope_root(
                    element,
                    scope_rule,
                    None,
                    False,
                    end_sels,
                    self_keys,
                    counts,
                )
                result_node = (
                    _ScopeNode(
                        element, self._element_depth(element), kept_node, valid_outer
                    )
                    if is_root
                    else kept_node
                )
                cache[(id(element), skey)] = (result_node, element)
                return result_node
        outer_has_end = False
        mutated_counts = False
        for level in range(num_levels):
            prefix = scopes[: level + 1]
            pkey = self._scope_cache_key(prefix)
            scope_rule = scopes[level]
            if (id(element), pkey) in cache:
                if scope_rule.end is not None:
                    outer_has_end = True
                continue
            chain = []
            node = element
            while node is not None and (id(node), pkey) not in cache:
                chain.append(node)
                node = node.parent_element
            parent_scope_node = None if node is None else cache[(id(node), pkey)][0]
            prev_pkey = self._scope_cache_key(scopes[:level]) if level > 0 else None
            mutated_counts = True
            for item in reversed(chain):
                if level > 0:
                    outer_node = cache[(id(item), prev_pkey)][0]
                    if outer_node is None:
                        cache[(id(item), pkey)] = (None, item)
                        parent_scope_node = None
                        continue
                else:
                    outer_node = None
                item_counts = self._ancestor_counts(item)
                item_self_keys = (
                    self_keys
                    if (item is element and self_keys is not None)
                    else self._element_self_keys(item)
                )
                if scope_rule.end is not None and (
                    parent_scope_node is not None
                    or scope_rule.start is None
                    or self._passes_start_filter(
                        scope_rule, item_self_keys, item_counts
                    )
                ):
                    end_sels = self._candidate_end_selectors(
                        item, scope_rule.end, item_self_keys, item_counts
                    )
                else:
                    end_sels = ()
                kept_node = self._filter_parent_scope_nodes(
                    item,
                    scope_rule,
                    parent_scope_node,
                    outer_node,
                    outer_has_end,
                    end_sels,
                )
                is_root, valid_outer = self._check_new_scope_root(
                    item,
                    scope_rule,
                    outer_node,
                    outer_has_end,
                    end_sels,
                    item_self_keys,
                    item_counts,
                )
                if is_root:
                    result_node = _ScopeNode(
                        item, self._element_depth(item), kept_node, valid_outer
                    )
                else:
                    result_node = kept_node
                cache[(id(item), pkey)] = (result_node, item)
                parent_scope_node = result_node
            if scope_rule.end is not None:
                outer_has_end = True
        if mutated_counts:
            self._ancestor_counts(element)
        return cache[(id(element), skey)][0]

    def _matches_root_guard(self, guard_sel, root):
        """Cached unscoped check of ``guard_sel`` against a candidate ``root``."""
        cache = self._root_guard_cache
        key = (id(guard_sel), id(root))
        entry = cache.get(key)
        if entry is not None:
            return entry[0]
        matched = guard_sel.matches(
            root, self._selector_cache, quirks=self._quirks_mode
        )
        cache[key] = (matched, guard_sel, root)
        return matched

    def _nearest_guard_scope_node(self, guard_sel, node):
        """Nearest ``_ScopeNode`` in ``node`` whose root matches ``guard_sel``."""
        guard_key = id(guard_sel)
        node_cache = self._scope_guard_cache
        chain = []
        cur = node
        hit = None
        while cur is not None:
            cached = node_cache.get((guard_key, id(cur)))
            if cached is not None:
                hit = cached[0]
                break
            if self._matches_root_guard(guard_sel, cur.root):
                hit = cur
                node_cache[(guard_key, id(cur))] = (cur, guard_sel, cur)
                break
            chain.append(cur)
            cur = cur.prev
        for step in chain:
            node_cache[(guard_key, id(step))] = (hit, guard_sel, step)
        return hit

    def _nearest_descendant_scope_node(
        self, bare_sel, element, node, selector_cache, pseudo_element, quirks
    ):
        """Nearest ``_ScopeNode`` in ``node`` where monotonic ``bare_sel`` matches."""
        if bare_sel.matches(
            element,
            selector_cache,
            scope=node.root,
            pseudo_element=pseudo_element,
            quirks=quirks,
        ):
            return node
        if node.length == 1:
            return None
        farthest = _scope_nth(node, node.length - 1)
        if not bare_sel.matches(
            element,
            selector_cache,
            scope=farthest.root,
            pseudo_element=pseudo_element,
            quirks=quirks,
        ):
            return None
        lo = 1
        hi = node.length - 1
        while lo < hi:
            mid = (lo + hi) // 2
            mid_node = _scope_nth(node, mid)
            if bare_sel.matches(
                element,
                selector_cache,
                scope=mid_node.root,
                pseudo_element=pseudo_element,
                quirks=quirks,
            ):
                hi = mid
            else:
                lo = mid + 1
        return _scope_nth(node, lo)

    def _match_scoped_selector(self, selector, element, scope_node, pseudo_element):
        """Return hops from nearest matching root in ``scope_node``, or ``None``."""
        quirks = self._quirks_mode
        selector_cache = self._selector_cache
        elem_depth = self._element_depth(element)
        shape = self._selector_shape(selector)
        kind = shape[0]
        if kind == "self":
            if scope_node.root is element and selector.matches(
                element,
                selector_cache,
                scope=element,
                pseudo_element=pseudo_element,
                quirks=quirks,
            ):
                return 0
            return None
        if kind == "descendant":
            _, tail, guard_sel, bare_sel = shape
            if not tail.matches(
                element,
                selector_cache,
                pseudo_element=pseudo_element,
                quirks=quirks,
            ):
                return None
            node = scope_node.prev if scope_node.root is element else scope_node
            if node is None:
                return None
            if len(tail.compounds) == 1:
                if guard_sel is None:
                    return elem_depth - node.depth
                hit = self._nearest_guard_scope_node(guard_sel, node)
                return None if hit is None else elem_depth - hit.depth
            tail_node = self._nearest_descendant_scope_node(
                bare_sel, element, node, selector_cache, pseudo_element, quirks
            )
            if tail_node is None:
                return None
            if guard_sel is None:
                return elem_depth - tail_node.depth
            hit = self._nearest_guard_scope_node(guard_sel, tail_node)
            return None if hit is None else elem_depth - hit.depth
        if kind == "child_1":
            parent = element.parent_element
            if parent is None:
                return None
            if _scope_has_root(scope_node, elem_depth - 1) and selector.matches(
                element,
                selector_cache,
                scope=parent,
                pseudo_element=pseudo_element,
                quirks=quirks,
            ):
                return 1
            return None
        if kind == "child_2":
            parent = element.parent_element
            if parent is None:
                return None
            grand = parent.parent_element
            if grand is None:
                return None
            if _scope_has_root(scope_node, elem_depth - 2) and selector.matches(
                element,
                selector_cache,
                scope=grand,
                pseudo_element=pseudo_element,
                quirks=quirks,
            ):
                return 2
            return None
        if kind == "child_desc_1":
            _, child_compound, subject_tail, guard_sel = shape
            if not subject_tail.matches(
                element,
                selector_cache,
                pseudo_element=pseudo_element,
                quirks=quirks,
            ):
                return None
            min_root_depth = _scope_farthest(scope_node).depth
            anc = self._nearest_compound_match(child_compound, element.parent_element)
            while anc is not None:
                root = anc.parent_element
                if root is None:
                    break
                root_depth = self._element_depth(root)
                if root_depth < min_root_depth:
                    break
                if _scope_has_root(scope_node, root_depth) and (
                    guard_sel is None or self._matches_root_guard(guard_sel, root)
                ):
                    return elem_depth - root_depth
                anc = self._nearest_compound_match(child_compound, root)
            return None
        if kind == "child_desc":
            _, child_compound, guard_sel = shape
            min_root_depth = _scope_farthest(scope_node).depth
            anc = self._nearest_compound_match(child_compound, element.parent_element)
            while anc is not None:
                root = anc.parent_element
                if root is None:
                    break
                root_depth = self._element_depth(root)
                if root_depth < min_root_depth:
                    break
                if (
                    _scope_has_root(scope_node, root_depth)
                    and (guard_sel is None or self._matches_root_guard(guard_sel, root))
                    and selector.matches(
                        element,
                        selector_cache,
                        scope=root,
                        pseudo_element=pseudo_element,
                        quirks=quirks,
                    )
                ):
                    return elem_depth - root_depth
                anc = self._nearest_compound_match(child_compound, root)
            return None
        if kind == "has_scope":
            hit = self._nearest_guard_scope_node(shape[1], scope_node)
            if hit is not None and selector.matches(
                element,
                selector_cache,
                scope=hit.root,
                pseudo_element=pseudo_element,
                quirks=quirks,
            ):
                return elem_depth - hit.depth
            return None
        if kind == "has_ancestor":
            # ``C:has(...) .y``: under the nearest root passing the guard,
            # C may be any element strictly above that root. Walking up from
            # the subject instead would test every element below the root.
            _, guard, anchor, tail = shape
            if not tail.matches(
                element,
                selector_cache,
                pseudo_element=pseudo_element,
                quirks=quirks,
            ):
                return None
            hit = self._nearest_guard_scope_node(guard, scope_node)
            if (
                hit is None
                or self._nearest_compound_match(anchor, hit.root.parent_element) is None
            ):
                return None
            return elem_depth - hit.depth
        cur = scope_node
        while cur is not None:
            if selector.matches(
                element,
                selector_cache,
                scope=cur.root,
                pseudo_element=pseudo_element,
                quirks=quirks,
            ):
                return elem_depth - cur.depth
            cur = cur.prev
        return None

    def _match_candidates(self, element, candidates, pseudo_element):
        """The cascade over indexed candidates, with the ancestor filter.

        A candidate whose ``ancestor_keys`` has a key with no count among
        the element's ancestors is dropped before matching: those keys are
        the plain id, class and type filters of compounds the selector
        requires on the ancestor chain, so a missing key means the
        selector cannot match, whatever the other compounds say.
        """
        counts = self._ancestor_counts(element) if self._has_ancestor_keys else None
        quirks = self._quirks_mode
        quirks_ancestors = self._quirks_ancestor_keys
        has_containers = self._has_containers
        if has_containers:
            rule_containers = self._rule_containers
            chain_cache = self._container_chain_cache
            cand_el = element if pseudo_element is not None else element.parent_element
            cand_chains = None if cand_el is None else chain_cache.get(cand_el)
        # What ComplexSelector.matches checks holds by construction here:
        # each index holds one pseudo-element's selectors (or none's), and
        # the memo carries the resolver's quirks mode from the start. So the
        # matcher is called directly, without the per-candidate checks.
        selector_cache = self._selector_cache
        match_from = selectors._match_from
        bind_scope = selectors._bind_scope
        matches = {}
        for sheet, origin, order, rule, selector, ranks, important in candidates:
            keys = (
                quirks_ancestors.get(id(selector), selector.ancestor_keys)
                if quirks
                else selector.ancestor_keys
            )
            if keys:
                present = True
                for key in keys:
                    if key not in counts:
                        present = False
                        break
                if not present:
                    continue
            if selector.scoped:
                bind_scope(selector_cache, None)
            if not match_from(
                selector, len(selector.compounds) - 1, element, selector_cache
            ):
                continue
            if has_containers:
                chain = rule_containers.get(rule)
                if chain is not None:
                    if cand_el is None:
                        continue
                    if cand_chains is None:
                        cand_chains = self._get_cand_chains(cand_el)
                    ok = cand_chains.get(chain)
                    if ok is None:
                        ok = self._matches_container_chain_for(
                            cand_el, chain, cand_chains
                        )
                    if not ok:
                        continue
            specificity = selector.specificity
            current = matches.get(rule)
            if current is None or specificity > current[4]:
                matches[rule] = (
                    sheet,
                    origin,
                    order,
                    rule,
                    specificity,
                    ranks,
                    important,
                )
        return matches.values()

    def _match_candidates_scoped(self, element, candidates, pseudo_element):
        """The cascade over indexed candidates when ``@scope`` rules exist."""
        counts = self._ancestor_counts(element)
        quirks = self._quirks_mode
        quirks_ancestors = self._quirks_ancestor_keys
        rule_scopes = self._rule_scopes
        has_containers = self._has_containers
        if has_containers:
            rule_containers = self._rule_containers
            chain_cache = self._container_chain_cache
            cand_el = element if pseudo_element is not None else element.parent_element
            cand_chains = None if cand_el is None else chain_cache.get(cand_el)
        self_keys = None
        matches = {}
        for sheet, origin, order, rule, selector, ranks, important in candidates:
            keys = (
                quirks_ancestors.get(id(selector), selector.ancestor_keys)
                if quirks
                else selector.ancestor_keys
            )
            if keys:
                present = True
                for key in keys:
                    if key not in counts:
                        present = False
                        break
                if not present:
                    continue
            scope_entry = rule_scopes.get(id(rule))
            if scope_entry is None:
                # As in _match_candidates.
                if selector.scoped:
                    selectors._bind_scope(self._selector_cache, None)
                if not selectors._match_from(
                    selector,
                    len(selector.compounds) - 1,
                    element,
                    self._selector_cache,
                ):
                    continue
                if has_containers:
                    chain = rule_containers.get(rule)
                    if chain is not None:
                        if cand_el is None:
                            continue
                        if cand_chains is None:
                            cand_chains = self._get_cand_chains(cand_el)
                        ok = cand_chains.get(chain)
                        if ok is None:
                            ok = self._matches_container_chain_for(
                                cand_el, chain, cand_chains
                            )
                        if not ok:
                            continue
                specificity = selector.specificity
                current = matches.get(rule)
                if current is None or specificity > current[4]:
                    matches[rule] = (
                        sheet,
                        origin,
                        order,
                        rule,
                        specificity,
                        ranks,
                        important,
                        None,
                    )
                continue
            scopes = scope_entry[1]
            req_key = scope_entry[2]
            specificity = selector.specificity
            current = matches.get(rule)
            if current is not None and specificity < current[4]:
                continue
            if self_keys is None:
                self_keys = self._element_self_keys(element)
            if req_key is not None:
                if req_key not in counts and req_key not in self_keys:
                    continue
                if not scope_entry[3]:
                    possible = True
                    for scope_rule in scopes[:-1]:
                        if not self._passes_start_filter(scope_rule, self_keys, counts):
                            possible = False
                            break
                    if not possible:
                        continue
            else:
                possible = True
                for scope_rule in scopes:
                    if not self._passes_start_filter(scope_rule, self_keys, counts):
                        possible = False
                        break
                if not possible:
                    continue
            scope_node = self._active_scope_nodes(element, scopes, counts, self_keys)
            if scope_node is None:
                continue
            proximity = self._match_scoped_selector(
                selector, element, scope_node, pseudo_element
            )
            if proximity is None:
                continue
            if has_containers:
                chain = rule_containers.get(rule)
                if chain is not None:
                    if cand_el is None:
                        continue
                    if cand_chains is None:
                        cand_chains = self._get_cand_chains(cand_el)
                    ok = cand_chains.get(chain)
                    if ok is None:
                        ok = self._matches_container_chain_for(
                            cand_el, chain, cand_chains
                        )
                    if not ok:
                        continue
            if current is None or (specificity, -proximity) > (current[4], -current[7]):
                matches[rule] = (
                    sheet,
                    origin,
                    order,
                    rule,
                    specificity,
                    ranks,
                    important,
                    proximity,
                )
        return matches.values()

    def _inline_declarations(self, style):
        """The parsed ``style`` attribute text, already name-normalized."""
        if not style:
            return ()
        declarations = []
        for item in parser.parse_declaration_list(style):
            if isinstance(item, parser.Declaration):
                item.name = normalize_property_name(item.name)
                declarations.append(item)
        return tuple(declarations)

    def _compute_matched_rules(self, element, pseudo_element=None):
        """Return ``(matched tuple, cascade signature)`` for ``element``.

        The signature names the matched-rule list without naming the
        element: the identities of the non-inline :class:`MatchedRule`
        objects (each is one cached object per rule, specificity, origin
        and order, so their ids are the list) plus the ``style``
        attribute text, the only per-element input of the inline
        pseudo-entry. Two elements with the same signature have equal
        matched-rule lists, and the sharing caches key on exactly that.

        With ``pseudo_element`` set to a lowercase name, the rules come
        from that pseudo-element's own index and the ``style`` attribute is
        never read, because an inline style applies to elements only; the
        name joins the signature, so the sharing caches never hand one
        pseudo-element's winners to another (or to the element's own).
        """
        if pseudo_element is None:
            rule_matches = self._rule_matches(element)
        else:
            rule_matches = self._pseudo_rule_matches(element, pseudo_element)
        entries = []
        cache = self._matched_rule_cache
        if self._has_scopes:
            if self._any_layers:
                for (
                    sheet,
                    origin,
                    order,
                    rule,
                    specificity,
                    ranks,
                    important,
                    proximity,
                ) in rule_matches:
                    rank = ranks[1] if important else ranks[0]
                    position = self._layer_position[origin][rule.layer]
                    layer_key = -position if important else position
                    key = (id(rule), specificity, origin, order, proximity)
                    matched = cache.get(key)
                    if matched is None:
                        matched = MatchedRule(
                            sheet,
                            rule,
                            rule.index,
                            specificity,
                            tuple(rule.declarations),
                            origin,
                            order,
                            longhands=rule.longhands,
                            source_order=rule.source_order,
                            layer=rule.layer,
                            proximity=proximity,
                        )
                        cache[key] = matched
                    prox_key = _NEG_INF if proximity is None else -proximity
                    entries.append(
                        (
                            rank,
                            layer_key,
                            specificity,
                            prox_key,
                            order,
                            rule.source_order,
                            matched,
                        )
                    )
                entries.sort(key=lambda entry: entry[:6])
                result = [entry[6] for entry in entries]
            else:
                for (
                    sheet,
                    origin,
                    order,
                    rule,
                    specificity,
                    ranks,
                    important,
                    proximity,
                ) in rule_matches:
                    rank = ranks[1] if important else ranks[0]
                    key = (id(rule), specificity, origin, order, proximity)
                    matched = cache.get(key)
                    if matched is None:
                        matched = MatchedRule(
                            sheet,
                            rule,
                            rule.index,
                            specificity,
                            tuple(rule.declarations),
                            origin,
                            order,
                            longhands=rule.longhands,
                            source_order=rule.source_order,
                            proximity=proximity,
                        )
                        cache[key] = matched
                    prox_key = _NEG_INF if proximity is None else -proximity
                    entries.append(
                        (
                            rank,
                            specificity,
                            prox_key,
                            order,
                            rule.source_order,
                            matched,
                        )
                    )
                entries.sort(key=lambda entry: entry[:5])
                result = [entry[5] for entry in entries]
        elif self._any_layers:
            for (
                sheet,
                origin,
                order,
                rule,
                specificity,
                ranks,
                important,
            ) in rule_matches:
                rank = ranks[1] if important else ranks[0]
                position = self._layer_position[origin][rule.layer]
                layer_key = -position if important else position
                key = (id(rule), specificity, origin, order)
                matched = cache.get(key)
                if matched is None:
                    matched = MatchedRule(
                        sheet,
                        rule,
                        rule.index,
                        specificity,
                        tuple(rule.declarations),
                        origin,
                        order,
                        longhands=rule.longhands,
                        source_order=rule.source_order,
                        layer=rule.layer,
                    )
                    cache[key] = matched
                entries.append(
                    (
                        rank,
                        layer_key,
                        specificity,
                        order,
                        rule.source_order,
                        matched,
                    )
                )
            entries.sort(key=lambda entry: entry[:5])
            result = [entry[5] for entry in entries]
        else:
            for (
                sheet,
                origin,
                order,
                rule,
                specificity,
                ranks,
                important,
            ) in rule_matches:
                rank = ranks[1] if important else ranks[0]
                key = (id(rule), specificity, origin, order)
                matched = cache.get(key)
                if matched is None:
                    matched = MatchedRule(
                        sheet,
                        rule,
                        rule.index,
                        specificity,
                        tuple(rule.declarations),
                        origin,
                        order,
                        longhands=rule.longhands,
                        source_order=rule.source_order,
                    )
                    cache[key] = matched
                entries.append(
                    (
                        rank,
                        specificity,
                        order,
                        rule.source_order,
                        matched,
                    )
                )
            entries.sort(key=lambda entry: entry[:4])
            result = [entry[4] for entry in entries]
        ids = tuple(id(entry) for entry in result)
        if pseudo_element is None:
            style = element.get_attribute("style")
            inline = self._inline_declarations(style)
            if inline:
                validated = _validate_declarations(inline, self._quirks_mode)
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
            hints = presentational_hints(element)
        else:
            style = None
            hints = None
        # The hints name the attribute values they came from (already
        # resolved for ancestor-dependent ones such as a cell's
        # cellpadding), so elements that differ only in a presentational
        # attribute never share a signature.
        signature = (ids, style, pseudo_element, hints)
        if self._quirks and pseudo_element is None:
            # Two names can match the same rules and differ in their quirk.
            sides = quirky_margin_sides(element)
            if sides:
                signature = (*signature, sides)
        canonical = self._signature_cache.get(signature)
        if canonical is None:
            self._signature_cache[signature] = (signature, tuple(result))
            return tuple(result), signature
        return tuple(result), canonical[0]

    def _matched_with_signature(self, element, pseudo_element=None):
        """The cached ``(matched tuple, signature)`` pair for ``element``."""
        if pseudo_element is None:
            cached = self._matched_cache.get(element)
            if cached is None:
                cached = self._compute_matched_rules(element)
                self._matched_cache[element] = cached
            return cached
        per = self._pseudo_matched_cache.get(element)
        if per is not None:
            cached = per.get(pseudo_element)
            if cached is not None:
                return cached
        else:
            per = {}
            self._pseudo_matched_cache[element] = per
        cached = self._compute_matched_rules(element, pseudo_element)
        per[pseudo_element] = cached
        return cached

    def matched_rules(
        self, element: SelectableElement, pseudo_element: str | None = None
    ) -> list[MatchedRule]:
        """Every rule that matched ``element``, lowest precedence first.

        The inline ``style`` attribute, when present, is the last entry as a
        pseudo-entry with ``inline`` true and no stylesheet or rule (see
        :class:`MatchedRule`). A rule appears once, with the specificity of
        its most specific matching complex selector; importance is per
        declaration and does not split a rule into several entries.

        ``pseudo_element`` selects the rules for one pseudo-element of
        ``element`` instead, written ``"::before"`` or with the legacy
        ``":before"`` spelling as CSSOM's ``getComputedStyle`` takes it
        (ASCII case-insensitive; ``ValueError`` for a name this engine does
        not support, so ``@supports selector()`` does not lie). The inline
        style is not among them: a ``style`` attribute applies to elements
        only.

        The result is cached by element identity, as described in the class
        docstring. It is returned as a new list, so callers may sort it.
        """
        name = (
            None
            if pseudo_element is None or pseudo_element == ""
            else _normalize_pseudo_element(pseudo_element)
        )
        matched, _ = self._matched_with_signature(element, name)
        return list(matched)

    def cascaded_values(
        self, element: SelectableElement, pseudo_element: str | None = None
    ) -> dict[str, properties.LonghandDeclaration]:
        """Return ``{longhand: winning LonghandDeclaration}`` for ``element``.

        Shorthands are expanded and invalid declarations are dropped before
        the cascade, so the keys are always longhand names. Custom properties
        appear under their own name with raw component values, or with a
        CSS-wide keyword when their whole value was one.

        A winning ``revert`` or ``revert-layer`` is rolled back here, and
        again if that winner is also a revert keyword:

        - ``revert`` discards the whole origin, both importances and the
          inline style, and re-decides among the earlier origins. A
          user-agent ``revert`` stays in the result for defaulting to treat as
          ``unset``.
        - ``revert-layer`` in a rule re-decides among the normal declarations
          of the same origin in layers with a lower position, never the
          inline style. If there is none, it rolls back to the earlier
          origins like ``revert``.
        - ``revert-layer`` in a normal inline declaration re-decides among
          the author normal rules in every layer, unlayered included.
        - ``revert-layer`` in an important inline declaration removes only
          the inline style and re-decides among all author rules, both
          importances.

        A property that rolls back to nothing is absent.

        Each property is reported under its own declared longhand name; logical
        and physical pairs are resolved later in :meth:`computed_style`, once
        ``writing-mode`` and ``direction`` are known.

        With ``pseudo_element`` (see :meth:`matched_rules`) the winners are
        decided among that pseudo-element's rules alone, with origins,
        importance, layers and the rollback keywords working exactly as for
        an element; the inline style takes no part.

        The winners depend only on the element's cascade signature (its
        matched-rule list and ``style`` text) and on resolver constants,
        so they are cached per signature and shared between elements; the
        returned dict is a fresh copy either way.
        """
        name = (
            None
            if pseudo_element is None or pseudo_element == ""
            else _normalize_pseudo_element(pseudo_element)
        )
        return self._cascaded_values_cached(element, name)

    def _cascaded_entry(self, element, name):
        """Return ``(winners, matched, logical_info, hint_info)``, cached.

        ``hint_info`` is ``None`` or ``(hints, author_names)``: the
        presentational hint declarations by longhand name and the names of
        every longhand any author declaration (rule or inline) set, which
        :meth:`_compute_style` needs to re-apply hints after logical
        properties are paired with physical ones.
        """
        matched, signature = self._matched_with_signature(element, name)
        entry = self._cascaded_cache.get(signature)
        if entry is None:
            if self._any_layers:
                winners, logical_info = self._cascaded_from_matched(matched)
            else:
                winners, logical_info = self._cascaded_from_matched_without_layers(
                    matched
                )
            hint_info = None
            if signature[3] is not None:
                hints = self._hint_declarations(signature[3])
                author_names = {
                    declaration.name
                    for entry in matched
                    if entry.origin is Origin.AUTHOR
                    for declaration in entry.longhands
                }
                if "all" in author_names:
                    author_names |= _ALL_LONGHAND_SET
                for hint_name, declaration in hints.items():
                    if hint_name in author_names:
                        continue
                    current = winners.get(hint_name)
                    if current is not None and current.important:
                        continue
                    winners[hint_name] = declaration
                hint_info = (hints, author_names)
            # The entry holds the matched tuple, keeping every object whose
            # id is in the signature alive, like the other identity-keyed
            # caches in this module.
            entry = (winners, matched, logical_info, hint_info)
            self._cascaded_cache[signature] = entry
        return entry

    def _hint_declarations(self, hints):
        """``{longhand: LonghandDeclaration}`` for one hint tuple, cached."""
        declarations = self._hint_cache.get(hints)
        if declarations is None:
            declarations = {}
            for index, (hint_name, text) in enumerate(hints):
                parsed = properties.parse_presentational_hint(hint_name, text)
                if parsed is None:
                    continue
                for longhand, value in parsed.items():
                    declarations[longhand] = properties.LonghandDeclaration(
                        longhand, value, False, index
                    )
            self._hint_cache[hints] = declarations
        return declarations

    def _cascaded_values_cached(self, element, name):
        """The winning declarations, through the signature cache.

        ``name`` is an already-normalized pseudo-element name or ``None``;
        the public :meth:`cascaded_values` normalizes its argument, and
        :meth:`_compute_style` calls :meth:`_cascaded_entry` directly.
        """
        return dict(self._cascaded_entry(element, name)[0])

    def _cascaded_from_matched(self, matched):
        """The layered cascade for one matched-rule list."""
        per_property = {}
        has_layers = self._has_layers
        has_scopes = self._has_scopes
        for entry in matched:
            inline = entry.inline
            if inline:
                slot = _AUTHOR_INLINE
                normal_rank = important_rank = None  # the inline ranks are constants
            else:
                origin = entry.origin
                slot = _RULES_SLOT[origin]
                position = self._layer_position[origin][entry.layer]
                normal_rank = _NORMAL_RANK[origin]
                important_rank = _IMPORTANT_RANK[origin]
            layered = False if inline else has_layers[origin]
            if has_scopes:
                prox_key = _NEG_INF if entry.proximity is None else -entry.proximity
            for declaration in entry.longhands:
                if inline:
                    rank = (
                        _INLINE_IMPORTANT if declaration.important else _INLINE_NORMAL
                    )
                    layer_key = _INLINE_LAYER_KEY
                else:
                    rank = important_rank if declaration.important else normal_rank
                    layer_key = -position if declaration.important else position
                if has_scopes:
                    key = (
                        rank,
                        layer_key,
                        entry.specificity,
                        prox_key,
                        entry.sheet_order,
                        entry.source_order,
                        declaration.index,
                    )
                else:
                    key = (
                        rank,
                        layer_key,
                        entry.specificity,
                        entry.sheet_order,
                        entry.source_order,
                        declaration.index,
                    )
                candidates = per_property.get(declaration.name)
                if candidates is None:
                    candidates = [None, None, None, None]
                    per_property[declaration.name] = candidates
                candidate = (key, declaration)
                if layered:
                    bucket = candidates[slot]
                    if bucket is None:
                        bucket = {}
                        candidates[slot] = bucket
                    current = bucket.get(position)
                    if current is None or key > current[0]:
                        bucket[position] = candidate
                else:
                    current = candidates[slot]
                    if current is None or key > current[0]:
                        candidates[slot] = candidate

        winners = {}
        every = per_property.pop("all", None)
        if every is not None:
            names = _names_under_all(per_property)
            for name in names:
                per_property[name] = _merge_layered_candidates(
                    per_property.get(name, (None, None, None, None)), every
                )
            self._fill_from_all(winners, self._rollback(every), names)
        for name, candidates in per_property.items():
            winner = self._rollback(candidates)
            if winner is not None:
                winners[name] = self._named(winner, name)
        if not any(name in properties.LOGICAL_LONGHANDS for name in per_property):
            return winners, None
        logical_groups = {
            properties.LOGICAL_GROUP[name][0]
            for name in per_property
            if name in properties.LOGICAL_LONGHANDS
        }
        logical_info = {
            name: candidates
            for name, candidates in per_property.items()
            if (group := properties.LOGICAL_GROUP.get(name)) is not None
            and group[0] in logical_groups
        }
        return winners, logical_info

    def _cascaded_from_matched_without_layers(self, matched):
        """The layer-free cascade for one matched-rule list."""
        per_property = {}
        inline_properties = None
        has_scopes = self._has_scopes
        for entry in matched:
            if entry.inline:
                if inline_properties is None:
                    inline_properties = {}
                for declaration in entry.longhands:
                    rank = (
                        _INLINE_IMPORTANT if declaration.important else _INLINE_NORMAL
                    )
                    key = (
                        rank,
                        entry.specificity,
                        entry.sheet_order,
                        entry.source_order,
                        declaration.index,
                    )
                    current = inline_properties.get(declaration.name)
                    if current is None or key > current[0]:
                        inline_properties[declaration.name] = (key, declaration)
                continue
            origin = entry.origin
            slot = _FLAT_SLOT[origin]
            normal_rank = _NORMAL_RANK[origin]
            important_rank = _IMPORTANT_RANK[origin]
            if has_scopes:
                prox_key = _NEG_INF if entry.proximity is None else -entry.proximity
            for declaration in entry.longhands:
                rank = important_rank if declaration.important else normal_rank
                if has_scopes:
                    key = (
                        rank,
                        entry.specificity,
                        prox_key,
                        entry.sheet_order,
                        entry.source_order,
                        declaration.index,
                    )
                else:
                    key = (
                        rank,
                        entry.specificity,
                        entry.sheet_order,
                        entry.source_order,
                        declaration.index,
                    )
                candidates = per_property.get(declaration.name)
                if candidates is None:
                    candidates = [None, None, None]
                    per_property[declaration.name] = candidates
                current = candidates[slot]
                if current is None or key > current[0]:
                    candidates[slot] = (key, declaration)

        winners = {}
        every = per_property.pop("all", None)
        inline_every = None
        if inline_properties is not None:
            inline_every = inline_properties.pop("all", None)
        if every is not None or inline_every is not None:
            every = every or [None, None, None]
            declared = set(per_property)
            if inline_properties is not None:
                declared.update(inline_properties)
            names = _names_under_all(declared)
            for name in names:
                merged, inline = _merge_flat_candidates(
                    per_property.get(name, (None, None, None)),
                    None if inline_properties is None else inline_properties.get(name),
                    every,
                    inline_every,
                )
                per_property[name] = merged
                if inline is not None:
                    inline_properties[name] = inline
            self._fill_from_all(
                winners, self._rollback_without_layers(every, inline_every), names
            )
        if inline_properties is None:
            for name, candidates in per_property.items():
                winner = self._rollback_without_layers(candidates, None)
                if winner is not None:
                    winners[name] = self._named(winner, name)
            if not any(name in properties.LOGICAL_LONGHANDS for name in per_property):
                return winners, None
            logical_groups = {
                properties.LOGICAL_GROUP[name][0]
                for name in per_property
                if name in properties.LOGICAL_LONGHANDS
            }
            logical_info = {
                name: (candidates, None)
                for name, candidates in per_property.items()
                if (group := properties.LOGICAL_GROUP.get(name)) is not None
                and group[0] in logical_groups
            }
            return winners, logical_info
        names = set(per_property)
        names.update(inline_properties)
        for name in names:
            inline = inline_properties.get(name)
            candidates = per_property.get(name)
            if candidates is None:
                candidates = [None, None, None]
            winner = self._rollback_without_layers(candidates, inline)
            if winner is not None:
                winners[name] = self._named(winner, name)
        if not any(name in properties.LOGICAL_LONGHANDS for name in names):
            return winners, None
        logical_groups = {
            properties.LOGICAL_GROUP[name][0]
            for name in names
            if name in properties.LOGICAL_LONGHANDS
        }
        empty = (None, None, None)
        logical_info = {}
        for name in names:
            group = properties.LOGICAL_GROUP.get(name)
            if group is not None and group[0] in logical_groups:
                logical_info[name] = (
                    per_property.get(name, empty),
                    inline_properties.get(name),
                )
        return winners, logical_info

    def _expand_all(self, declaration):
        """``{longhand: LonghandDeclaration}`` for a winning ``all``, built
        once per declaration and shared by every element it wins on."""
        cached = self._all_cache.get(id(declaration))
        if cached is None:
            # The entry holds the declaration to keep its id valid.
            cached = (
                declaration,
                {
                    name: properties.LonghandDeclaration(
                        name,
                        declaration.value,
                        declaration.important,
                        declaration.index,
                    )
                    for name in _ALL_LONGHANDS
                },
            )
            self._all_cache[id(declaration)] = cached
        return cached[1]

    def _named(self, winner, name):
        """``winner`` as a declaration of ``name``, if it is ``all``."""
        return winner if winner.name != "all" else self._expand_all(winner)[name]

    def _fill_from_all(self, winners, winner, declared):
        """Give ``all``'s winner to every longhand not declared by name."""
        if winner is None:
            return
        expanded = self._expand_all(winner)
        winners.update(expanded)
        for name in declared:
            winners.pop(name, None)

    @staticmethod
    def _rollback_without_layers(candidates, inline):
        """Apply the revert keywords when every rule is unlayered."""
        origin, candidate = _best_after_flat(candidates, inline)
        while candidate is not None:
            declaration = candidate[1]
            value = declaration.value
            if not _is_revert(value):
                return declaration
            if value == _REVERT:
                if origin is Origin.USER_AGENT:
                    return declaration
                origin, candidate = _best_after_flat(candidates, inline, origin)
                continue
            if candidate is inline:
                candidate = _best_rules_flat(
                    candidates,
                    Origin.AUTHOR,
                    normal_only=not declaration.important,
                )
                if candidate is None:
                    origin, candidate = _best_after_flat(
                        candidates, inline, Origin.AUTHOR
                    )
                continue
            # Every rule is unlayered, so there is no lower layer to try.
            if origin is Origin.USER_AGENT:
                return declaration
            origin, candidate = _best_after_flat(candidates, inline, origin)
        return None

    @staticmethod
    def _rollback(candidates):
        """Apply ``revert`` and ``revert-layer`` to one property's candidates."""
        origin, candidate = _best_after(candidates)
        walks = {}
        while candidate is not None:
            _, declaration = candidate
            inline = candidate is candidates[_AUTHOR_INLINE]
            value = declaration.value
            if not _is_revert(value):
                return declaration
            if value == _REVERT:
                if origin is Origin.USER_AGENT:
                    return declaration
                origin, candidate = _best_after(candidates, origin)
                continue
            # revert-layer
            if inline:
                candidate = _best_rules(
                    candidates,
                    Origin.AUTHOR,
                    normal_only=not declaration.important,
                )
                if candidate is None:
                    origin, candidate = _best_after(candidates, Origin.AUTHOR)
                continue
            position = _candidate_layer_position(candidate)
            candidate = _best_rules_below(walks, candidates, origin, position)
            if candidate is None:
                if origin is Origin.USER_AGENT:
                    return declaration
                origin, candidate = _best_after(candidates, origin)
        return None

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
            parsed = properties.parse_declaration(
                pending.property, items, quirks=self._quirks_mode
            )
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
            value = parsed.get(declaration.name)
            if value is None or isinstance(value, properties.PendingSubstitution):
                return self._defaulted(name, context)

        if isinstance(value, str) and value in properties.CSS_WIDE_KEYWORDS:
            if value == "inherit":
                if context.parent is not None:
                    return context.parent[declaration.name]
                return self._initial(name, context)
            if value in ("unset", "revert", "revert-layer"):
                return self._defaulted(name, context)
            return self._initial(name, context)
        return prop.compute(value, context)

    def _declaration_size(self, declaration):
        """The component count of one declaration value, cached by identity.

        The same declaration object appears on every element a rule matches,
        so the count is computed once per declaration, never again while it
        is alive. The cached tuple holds the declaration to keep its id valid.
        """
        key = id(declaration)
        cached = self._declaration_size_cache.get(key)
        if cached is None:
            size = properties.component_size(declaration.value)
            self._declaration_size_cache[key] = (declaration, size)
            return size
        return cached[1]

    def _build_custom_declarations(self, key, custom_declarations, raw):
        """Build and cache the graph and external names for one declaration set."""
        graph = {}
        referenced = set()
        for name, value in raw.items():
            references = properties.var_references(value)
            referenced.update(references)
            graph[name] = {reference for reference in references if reference in raw}
        fixed = {
            name
            for name, declaration in custom_declarations
            if name not in raw
            and not (
                isinstance(declaration.value, str)
                and declaration.value in properties.CSS_WIDE_KEYWORDS
            )
        }
        cycles = _cycle_members(graph)
        entry = _CustomDeclarations(
            raw,
            graph,
            cycles,
            _dependency_order(graph, cycles),
            tuple(sorted(referenced - set(raw) - fixed)),
            tuple(declaration for _, declaration in custom_declarations),
        )
        self._custom_decl_cache[key] = entry
        return entry

    def _custom_properties(self, cascaded, parent):
        """Compute the element's custom properties, ``var()`` included.

        Returns ``(values, sizes)``, where ``sizes`` caches each value's
        component count so a reference can be checked against the
        substitution limit before it is copied. An omitted name is the
        guaranteed-invalid value.

        The values that contain ``var()`` are resolved through two
        per-resolver caches. The first is keyed by the element's custom
        declarations, so the dependency graph and Tarjan pass run once per
        distinct declaration set; the second also keys on the inherited values
        the declarations reference, so elements in the same situation share
        the resolved tuples and their sizes.
        """
        custom_declarations = tuple(
            (name, declaration)
            for name, declaration in cascaded.items()
            if name.startswith("--")
        )
        values = {}
        sizes = {}
        if parent is not None:
            parent_sizes = parent._custom_sizes
            for name in parent:
                if name.startswith("--"):
                    value = parent[name]
                    values[name] = value
                    size = parent_sizes.get(name)
                    if size is None:
                        size = properties.component_size(value)
                    sizes[name] = size

        raw = {}
        for name, declaration in custom_declarations:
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
                sizes[name] = self._declaration_size(declaration)

        if not raw:
            return values, sizes

        key = tuple(
            (name, id(declaration)) for name, declaration in custom_declarations
        )
        entry = self._custom_decl_cache.get(key)
        if entry is None:
            entry = self._build_custom_declarations(key, custom_declarations, raw)

        inherited_key = []
        inherited_references = []
        for name in entry.external:
            if parent is not None and name in parent:
                value = parent[name]
                inherited_key.append((name, id(value)))
                inherited_references.append(value)
            else:
                inherited_key.append((name, None))
        value_key = (key, tuple(inherited_key))

        cached = self._custom_value_cache.get(value_key)
        if cached is None:
            lookup = _CustomLookup(values, sizes)
            resolved = {}
            for name in entry.cycles:
                # A cycle member is the guaranteed-invalid value.
                values.pop(name, None)
                sizes.pop(name, None)
            for name in entry.order:
                result = properties.substitute_vars(entry.raw[name], lookup)
                if result is None:
                    values.pop(name, None)
                    sizes.pop(name, None)
                else:
                    value, size = result
                    resolved[name] = (value, size)
                    lookup.values[name] = value
                    lookup.sizes[name] = size
            # Keep the declarations and inherited values alive: inline styles
            # are parsed fresh per element, and a freed object's id could
            # otherwise be reused for a different value and hit this entry.
            cached = (
                resolved,
                entry.declarations,
                tuple(inherited_references),
            )
            self._custom_value_cache[value_key] = cached
        else:
            for name, (value, size) in cached[0].items():
                values[name] = value
                sizes[name] = size
        return values, sizes

    def _base_values(self, parent):
        """A fresh base dict of longhand computed values for a child of ``parent``.

        Inherited properties come from ``parent._values`` and non-inherited
        ones from the resolver's cached initial values (with ``display``
        blockified when ``parent`` is a flex or grid container). Built once
        per distinct ``parent`` style and copied per miss of ``_style_cache``.
        """
        cached = self._base_cache.get(id(parent))
        if cached is not None:
            return cached[0]
        initial = self._initial_values
        if initial is None:
            init_ctx = properties.ComputeContext(
                computed={},
                parent=None,
                root_font_size=16.0,
                viewport=self.viewport,
                is_root=False,
                prefers_dark=self._prefers_dark,
            )
            initial = {
                name: prop.compute(prop.initial, init_ctx)
                for name, prop in properties.LONGHANDS.items()
            }
            self._initial_values = initial
        parent_values = parent._values
        base = {
            name: parent_values[name] if name in _INHERITED_SET else initial[name]
            for name in properties.LONGHANDS
        }
        parent_color = parent_values["color"]
        for name in _COLOR_INITIAL_NAMES:
            base[name] = parent_color
        if parent._layout_display in properties._BLOCKIFYING_CONTAINERS:
            base["display"] = "block"
        self._base_cache[id(parent)] = (base, parent)
        return base

    @staticmethod
    def _adjust_display(values, element, parent, pseudo_element):
        display = values["display"]
        if pseudo_element is not None:
            return
        if getattr(
            element, "namespace_uri", None
        ) == "http://www.w3.org/2000/svg" and element.local_name in (
            "text",
            "foreignObject",
        ):
            if display == "contents":
                values["display"] = "none"
                return
            if display in (
                "inline",
                "inline-block",
                "inline-flex",
                "inline-grid",
                "inline-table",
                "inline list-item",
                "inline flow-root list-item",
                "ruby",
            ):
                values["display"] = "block"
                return
        if (
            display == "inline"
            and parent is not None
            and values["writing-mode"] != parent["writing-mode"]
        ):
            values["display"] = "inline-block"

    def _compute_style(self, element, parent, is_root, pseudo_element=None):
        cascaded, matched, logical_info, hint_info = self._cascaded_entry(
            element, pseudo_element
        )
        registry = self._registry
        inherited_custom = parent is not None and parent._has_custom
        customs = None
        has_custom = (
            registry is not None
            or inherited_custom
            or any(name.startswith("--") for name in cascaded)
        )
        if registry is not None:
            customs = _RegisteredCustoms(registry, cascaded, parent)
            custom, custom_sizes = customs.values, customs.sizes
            lookup = customs
            pending_cache = {}
        elif has_custom:
            custom, custom_sizes = self._custom_properties(cascaded, parent)
            lookup = _CustomLookup(custom, custom_sizes)
            pending_cache = {}
        else:
            custom = {}
            custom_sizes = {}
            lookup = _EMPTY_LOOKUP
            pending_cache = {}

        if (
            parent is not None
            and not is_root
            and not has_custom
            and logical_info is None
            and self._fast_path
            and not (cascaded.keys() & _SPECIAL_COMPUTE_KEYS)
        ):
            ordered = self._base_values(parent).copy()
            context = properties.ComputeContext(
                computed=ordered,
                parent=parent,
                root_font_size=parent._root_font_size,
                viewport=self.viewport,
                is_root=False,
                element=element,
                pseudo_element=pseudo_element,
                prefers_dark=self._prefers_dark,
                root_line_height=parent._root_line_height,
                container_unit_size=self._container_unit_lookup(
                    element, pseudo_element
                ),
            )
            if pseudo_element in ("before", "after") and "content" not in cascaded:
                ordered["content"] = "none"
            p2l = _PHYSICAL_TO_LOGICAL[(ordered["writing-mode"], ordered["direction"])]
            for name in cascaded:
                ordered[name] = self._resolve(
                    name, cascaded, context, lookup, pending_cache
                )
                logical_name = p2l.get(name)
                if logical_name is not None:
                    ordered[logical_name] = ordered[name]
            self._adjust_display(ordered, element, parent, pseudo_element)
            style = ComputedStyle(ordered, False, custom_sizes)
            style._font_medium = parent._font_medium
            style._root_font_size = parent._root_font_size
            style._root_line_height = parent._root_line_height
            style._line_clamp = 0
            style._layout_display = ordered["display"]
            style._element_dependent = _content_depends_on_element(cascaded)
            style._cq_axes = context.cq_axes
            if self._quirks and pseudo_element is None:
                signature = self._matched_with_signature(element)[1]
                if len(signature) > 4:
                    style._quirky_margins = _quirky_margins(
                        signature[4], cascaded, matched, ordered
                    )
            return style

        context = properties.ComputeContext(
            computed={},
            parent=parent,
            # The root element's ``rem`` in ``font-size`` and ``rlh`` in the
            # font properties refer to the initial values (CSS Values 4);
            # its other declarations see its own, set below. Every other
            # element inherits both through the parent style, so the values
            # are per document rather than per resolver.
            root_font_size=16.0 if is_root else parent._root_font_size,
            viewport=self.viewport,
            is_root=is_root,
            # A pseudo-element computes against its originating element
            # (``element`` is that element, and ``pseudo_element`` names
            # the pseudo-element); only ``content`` reads these today.
            element=element,
            pseudo_element=pseudo_element,
            prefers_dark=self._prefers_dark,
            container_unit_size=self._container_unit_lookup(element, pseudo_element),
            legacy_bitmap_font_sizes=self._legacy_bitmap_font_sizes,
        )
        if not is_root:
            context.root_line_height = parent._root_line_height
        computed = {}
        size_declaration = cascaded.get("font-size")
        size_value = None if size_declaration is None else size_declaration.value
        inherited_size = size_value is None or (
            isinstance(size_value, str) and size_value in ("inherit", "unset")
        )
        medium_size = (
            (parent._font_medium if parent is not None else True)
            if inherited_size
            else (
                (isinstance(size_value, str) and size_value in ("medium", "initial"))
                or (
                    parent is not None
                    and parent._font_medium
                    and (
                        (
                            isinstance(size_value, str)
                            and size_value in ("larger", "smaller")
                        )
                        or isinstance(size_value, values.Percentage)
                        or (
                            isinstance(size_value, values.Length)
                            and size_value.unit == "em"
                        )
                    )
                )
            )
        )
        for name in _FIRST if customs is None else _FIRST_REGISTERED:
            if (
                name == "font-family"
                and customs is not None
                and isinstance(size_value, properties.PendingSubstitution)
                and size_value.property == "font"
            ):
                # The shorthand must resolve its registered variables in
                # the font-size context before font-family parses it.
                customs.prepare("font-size", cascaded, context)
            if customs is not None and customs.prepare(name, cascaded, context):
                computed[name] = self._defaulted(name, context)
            else:
                computed[name] = self._resolve(
                    name, cascaded, context, lookup, pending_cache
                )
            context.computed = computed
            if (
                name == "font-size"
                and inherited_size
                and medium_size
                and not self._legacy_bitmap_font_sizes
            ):
                if parent is None:
                    computed[name] = (
                        13.0 if properties._is_default_monospace(computed) else 16.0
                    )
                elif properties._is_default_monospace(
                    parent
                ) != properties._is_default_monospace(computed):
                    computed[name] *= (
                        13.0 / 16.0
                        if properties._is_default_monospace(computed)
                        else 16.0 / 13.0
                    )
            if is_root:
                if name == "font-size":
                    context.root_font_size = computed[name]
                elif name == "line-height":
                    context.root_line_height = context.line_height

        l2p = properties.LOGICAL_TO_PHYSICAL[
            (computed["writing-mode"], computed["direction"])
        ]
        if logical_info is None:
            effective_cascaded = cascaded
        else:
            effective_cascaded = dict(cascaded)
            for logical_name, logical_data in logical_info.items():
                if logical_name not in properties.LOGICAL_LONGHANDS:
                    continue
                physical_name = l2p[logical_name]
                physical_data = logical_info.get(physical_name)
                if physical_data is None:
                    winner = cascaded.get(logical_name)
                elif self._any_layers:
                    winner = self._rollback(
                        _merge_layered_candidates(logical_data, physical_data)
                    )
                else:
                    merged_cands, merged_inline = _merge_flat_candidates(
                        *logical_data, *physical_data
                    )
                    winner = self._rollback_without_layers(merged_cands, merged_inline)
                if winner is None:
                    effective_cascaded.pop(physical_name, None)
                else:
                    effective_cascaded[physical_name] = self._named(
                        winner, physical_name
                    )
            if hint_info is not None:
                # A user-agent logical declaration (``margin-inline: auto``)
                # just replaced its physical twin, which may have been a
                # hint; a hint loses only to author declarations of either
                # name and to important ones.
                hints, author_names = hint_info
                twins = _LOGICAL_TWINS[
                    (computed["writing-mode"], computed["direction"])
                ]
                for physical_name, declaration in hints.items():
                    logical_names = twins.get(physical_name)
                    if logical_names is None or physical_name in author_names:
                        continue
                    if any(name in author_names for name in logical_names):
                        continue
                    current = effective_cascaded.get(physical_name)
                    if current is not None and current.important:
                        continue
                    effective_cascaded[physical_name] = declaration

        for name in _REST:
            computed[name] = self._resolve(
                name, effective_cascaded, context, lookup, pending_cache
            )
            context.computed = computed

        # CSS Overflow 3 section 3.1: when the other axis has a scrollable
        # value, a specified visible computes to auto (clip stays clip,
        # giving a single-axis scroll container). This runs after the
        # logical pairs are resolved, so overflow-block and overflow-inline
        # take part through their physical axes.
        overflow_x = computed["overflow-x"]
        overflow_y = computed["overflow-y"]
        if overflow_x == "visible":
            if overflow_y in _SCROLLABLE_OVERFLOWS:
                computed["overflow-x"] = "auto"
        elif overflow_y == "visible" and overflow_x in _SCROLLABLE_OVERFLOWS:
            computed["overflow-y"] = "auto"

        for logical_name, physical_name in l2p.items():
            computed[logical_name] = computed[physical_name]

        ordered = {name: computed[name] for name in properties.LONGHANDS}
        ordered.update(custom)
        self._adjust_display(ordered, element, parent, pseudo_element)
        if registry is None:
            style = ComputedStyle(ordered, bool(custom), custom_sizes)
        else:
            style = _registered_style(registry, ordered, custom, custom_sizes)
        style._font_medium = medium_size
        style._root_font_size = (
            ordered["font-size"] if is_root else parent._root_font_size
        )
        style._root_line_height = context.root_line_height
        style._line_clamp = context.line_clamp
        disp = ordered["display"]
        style._layout_display = (
            (None if parent is None else parent._layout_display)
            if disp == "contents"
            else disp
        )
        style._element_dependent = _content_depends_on_element(cascaded)
        style._cq_axes = context.cq_axes
        if self._quirks and pseudo_element is None:
            signature = self._matched_with_signature(element)[1]
            if len(signature) > 4:
                style._quirky_margins = _quirky_margins(
                    signature[4], effective_cascaded, matched, ordered
                )
        return style

    def computed_style(
        self, element: SelectableElement, pseudo_element: str | None = None
    ) -> ComputedStyle:
        """Return the element's :class:`ComputedStyle`.

        The parent's style is needed first, so the resolver walks up to the
        nearest ancestor with a cached style (or the root) and computes the
        chain from there down iteratively. A 100,000-deep tree therefore does
        not hit ``RecursionError``.

        The result depends only on the element's cascade signature (its
        matched-rule list and ``style`` text), the parent's
        :class:`ComputedStyle` and whether the element is a root, so
        elements with the same three inputs share one style object (see
        :class:`ComputedStyle`). SVG text and foreignObject carry a distinct cache key for their
        element-specific display adjustments.

        With ``pseudo_element`` (written ``"::before"`` or ``":before"``,
        as CSSOM's ``getComputedStyle`` takes it, ASCII case-insensitive;
        ``ValueError`` for any other name) the style is that
        pseudo-element's: only its own rules take part, never the ``style``
        attribute, and every inheritable property comes from the
        originating element's computed style, which the resolver computes
        first (CSS Pseudo 4 §4: tree-abiding pseudo-elements, ::backdrop
        included, inherit from their originating element). Non-inherited
        properties take their initial values, as usual. Every property is
        computed for now: the property restrictions of ::first-line,
        ::first-letter and ::marker are later work, and so is every model
        the restrictions would need.
        """
        if pseudo_element is not None and pseudo_element != "":
            return self._pseudo_computed_style(element, pseudo_element)
        cached = self._computed_cache.get(element)
        if cached is not None:
            return cached

        chain = []
        current = element
        while current is not None and current not in self._computed_cache:
            chain.append(current)
            current = current.parent_element
        parent = self._computed_cache.get(current) if current is not None else None

        style_cache = self._style_cache
        has_sizes = self._container_sizes is not None
        for node in reversed(chain):
            is_root = node.parent_element is None
            matched, signature = self._matched_with_signature(node)
            key = (signature, None if parent is None else id(parent), is_root)
            if (
                node.local_name in ("text", "foreignObject")
                and getattr(node, "namespace_uri", None) == "http://www.w3.org/2000/svg"
            ):
                key = (*key, "svg-display")
            entry = style_cache.get(key)
            if entry is None:
                style = self._compute_style(node, parent, is_root)
                if style._element_dependent:
                    # A computed value reads the element's own attributes
                    # (content: attr(...)), which the key does not name, so
                    # only the per-element cache may hold this style.
                    pass
                elif has_sizes and style._cq_axes:
                    style = self._intern_style(style)
                    cq_axes = style._cq_axes
                    cq_key = self._cq_unit_key(
                        node,
                        None,
                        cq_axes,
                        style["writing-mode"] != "horizontal-tb",
                    )
                    style_cache[key] = (None, {cq_key: style}, matched, parent, cq_axes)
                else:
                    style = self._intern_style(style)
                    style_cache[key] = (style, matched, parent)
            elif entry[0] is not None:
                style = entry[0]
            else:
                _, cq_map, _, _, cq_axes = entry
                sample = next(iter(cq_map.values()))
                cq_key = self._cq_unit_key(
                    node,
                    None,
                    cq_axes,
                    sample["writing-mode"] != "horizontal-tb",
                )
                style = cq_map.get(cq_key)
                if style is None:
                    style = self._compute_style(node, parent, is_root)
                    if not style._element_dependent:
                        style = self._intern_style(style)
                        cq_map[cq_key] = style
            self._computed_cache[node] = style
            parent = style
        return self._computed_cache[element]

    def invalidate_container(self, container: SelectableElement) -> None:
        """Forget cached styles and queries depending on ``container``'s size.

        Called after ``container_sizes`` changes for ``container`` (for
        example, when flex or grid layout re-measures an ``inline-size``
        container at its final width). Clears ``container``'s own
        container-size, evaluation, and pseudo-element caches and drops all
        per-element caches in its descendant subtree iteratively while keeping
        the rule index and shared caches intact.
        """
        self._container_size_cache.pop(container, None)
        self._container_caps_cache.pop(container, None)
        self._container_nearest_any_cache.pop(container, None)
        self._container_ancestor_cache.pop(container, None)
        self._container_chain_cache.pop(container, None)
        self._container_shared_chain_cache.pop(container, None)
        self._container_cond_cache.pop(container, None)
        self._container_eval_cache.pop(container, None)
        self._container_ctx_cache.pop(container, None)
        self._pseudo_matched_cache.pop(container, None)
        self._pseudo_computed_cache.pop(container, None)
        self._highlight_current.pop(container, None)

        matched_cache = self._matched_cache
        computed_cache = self._computed_cache
        pseudo_matched = self._pseudo_matched_cache
        pseudo_computed = self._pseudo_computed_cache
        highlight_current = self._highlight_current
        size_cache = self._container_size_cache
        caps_cache = self._container_caps_cache
        nearest_any = self._container_nearest_any_cache
        anc_cache = self._container_ancestor_cache
        chain_cache = self._container_chain_cache
        shared_chain = self._container_shared_chain_cache
        cond_cache = self._container_cond_cache
        eval_cache = self._container_eval_cache
        ctx_cache = self._container_ctx_cache
        custom_text = self._container_custom_text_cache

        stack = list(container.element_children())
        while stack:
            node = stack.pop()
            matched_cache.pop(node, None)
            computed_cache.pop(node, None)
            pseudo_matched.pop(node, None)
            pseudo_computed.pop(node, None)
            highlight_current.pop(node, None)
            size_cache.pop(node, None)
            caps_cache.pop(node, None)
            nearest_any.pop(node, None)
            anc_cache.pop(node, None)
            chain_cache.pop(node, None)
            shared_chain.pop(node, None)
            cond_cache.pop(node, None)
            eval_cache.pop(node, None)
            ctx_cache.pop(node, None)
            custom_text.pop(node, None)
            stack.extend(node.element_children())

    def _pseudo_computed_style(self, element, pseudo_element):
        """The computed style of one pseudo-element of ``element``."""
        name = _normalize_pseudo_element(pseudo_element)
        per = self._pseudo_computed_cache.get(element)
        if per is not None:
            cached = per.get(name)
            if cached is not None:
                return cached
        if _is_highlight(name):
            return self._highlight_computed_style(element, name)
        # The originating element's computed style is the parent the
        # pseudo-element inherits from.
        parent = self.computed_style(element)
        matched, signature = self._matched_with_signature(element, name)
        # A pseudo-element is never a root: its ``rem`` values read the
        # root font size stored in the originating element's style.
        style_key = (signature, id(parent), False)
        entry = self._style_cache.get(style_key)
        if entry is None:
            style = self._compute_style(element, parent, False, name)
            if style._element_dependent:
                # Per-element cache only; see computed_style.
                pass
            elif self._container_sizes is not None and style._cq_axes:
                style = self._intern_style(style)
                cq_axes = style._cq_axes
                cq_key = self._cq_unit_key(
                    element,
                    name,
                    cq_axes,
                    style["writing-mode"] != "horizontal-tb",
                )
                self._style_cache[style_key] = (
                    None,
                    {cq_key: style},
                    matched,
                    parent,
                    cq_axes,
                )
            else:
                style = self._intern_style(style)
                self._style_cache[style_key] = (style, matched, parent)
        elif entry[0] is not None:
            style = entry[0]
        else:
            _, cq_map, _, _, cq_axes = entry
            sample = next(iter(cq_map.values()))
            cq_key = self._cq_unit_key(
                element,
                name,
                cq_axes,
                sample["writing-mode"] != "horizontal-tb",
            )
            style = cq_map.get(cq_key)
            if style is None:
                style = self._compute_style(element, parent, False, name)
                if not style._element_dependent:
                    style = self._intern_style(style)
                    cq_map[cq_key] = style
        per = self._pseudo_computed_cache.get(element)
        if per is None:
            self._pseudo_computed_cache[element] = {name: style}
        else:
            per[name] = style
        return style

    def _highlight_computed_style(self, element, name):
        """A highlight's style, built from the root's highlight down.

        A highlight pseudo-element inherits every applicable property,
        whether it is an inherited one or not, from the same highlight of the
        originating element's parent. Its custom properties inherit from the
        originating element, and every other property is that element's own
        value (css-pseudo-4, "Cascading and Per-Element Highlight Styles").

        ``currentcolor`` on a highlight's ``color`` is the color the text has
        without the highlight, and it is what the root's highlight starts
        with. A color that is ``currentcolor`` is therefore inherited as the
        keyword: the names are kept beside the style, and each element
        resolves them against its own color.
        """
        chain = []
        current = element
        while current is not None:
            per = self._pseudo_computed_cache.get(current)
            if per is not None and name in per:
                break
            chain.append(current)
            current = current.parent_element
        above = None
        above_current = frozenset()
        if current is not None:
            above = self._pseudo_computed_cache[current][name]
            above_current = self._highlight_current[current][name]
        for node in reversed(chain):
            origin = self.computed_style(node)
            cascaded, *_ = self._cascaded_entry(node, name)
            custom, custom_sizes = {}, {}
            lookup = _EMPTY_LOOKUP
            registry = self._registry
            if registry is None and (
                origin._has_custom or any(prop.startswith("--") for prop in cascaded)
            ):
                custom, custom_sizes = self._custom_properties(cascaded, origin)
                lookup = _CustomLookup(custom, custom_sizes)
            values_ = {prop: origin._values[prop] for prop in properties.LONGHANDS}
            context = properties.ComputeContext(
                computed=values_,
                parent=origin,
                root_font_size=origin._root_font_size,
                viewport=self.viewport,
                is_root=False,
                element=node,
                pseudo_element=name,
                prefers_dark=self._prefers_dark,
                container_unit_size=self._container_unit_lookup(node, name),
            )
            context.root_line_height = origin._root_line_height
            if registry is not None:
                # Even what does not inherit comes from the originating element.
                lookup = _RegisteredCustoms(registry, cascaded, origin, True)
                lookup.resolve(tuple(lookup.pending), context)
                custom, custom_sizes = lookup.values, lookup.sizes
            pending_cache = {}
            follows = set()
            for prop in _HIGHLIGHT_PROPERTIES:
                value = self._highlight_value(cascaded.get(prop), lookup, pending_cache)
                if value is None and above is not None and prop not in above_current:
                    values_[prop] = above[prop]
                    continue
                if value is None and (prop == "color" or prop in above_current):
                    value = "currentcolor"
                elif value is None or value == "initial":
                    value = properties.LONGHANDS[prop].initial
                if value == "currentcolor":
                    follows.add(prop)
                values_[prop] = properties.LONGHANDS[prop].compute(value, context)
            values_.update(custom)
            if registry is None:
                above = ComputedStyle(values_, bool(custom), custom_sizes)
            else:
                # ``values_`` started from the longhands alone, so a custom
                # property that is missing here has its initial value.
                above = _registered_style(registry, values_, custom, custom_sizes)
            above._root_font_size = origin._root_font_size
            above._root_line_height = origin._root_line_height
            above._layout_display = origin._layout_display
            above_current = frozenset(follows)
            self._pseudo_computed_cache.setdefault(node, {})[name] = above
            self._highlight_current.setdefault(node, {})[name] = above_current
        return above

    def _highlight_value(self, declaration, lookup, pending_cache):
        """The specified value, or ``None`` when the highlight inherits.

        Highlights inherit every property, so each CSS-wide keyword but
        ``initial`` means the same as no declaration.
        """
        if declaration is None:
            return None
        value = declaration.value
        if isinstance(value, properties.PendingSubstitution):
            parsed = self._substitute_pending(value, lookup, pending_cache)
            value = None if parsed is None else parsed.get(declaration.name)
            if isinstance(value, properties.PendingSubstitution):
                return None
        if value in ("inherit", "unset", "revert", "revert-layer"):
            return None
        return value

    def _intern_style(self, style):
        """Return the canonical :class:`ComputedStyle` for these values.

        Two styles with equal values of the same types (and the same root
        font size, which the values alone do not determine) are
        interchangeable: the custom sizes are a function of the values,
        because every size is the component count of the value it belongs
        to. The key carries each value's type because ``==`` alone merges
        ``1`` with ``1.0`` (``line-height: 1`` and ``1.0``, an int or float
        ``font-weight``), which would hand one element the other's type
        and make the result depend on call order. Reusing one object gives
        equal parents one identity, which raises the style cache's hit
        rate. A style with an unhashable value is returned as is.
        """
        try:
            values_view = style._values.values()
            if not style._has_custom:
                key = (
                    tuple(values_view),
                    tuple(map(type, values_view)),
                    style._root_font_size,
                    style._root_line_height,
                    style._layout_display,
                    style._quirky_margins,
                    style._line_clamp,
                    style._font_medium,
                )
            else:
                key = (
                    tuple(style._values.keys()),
                    tuple(values_view),
                    tuple(map(type, values_view)),
                    style._root_font_size,
                    style._root_line_height,
                    style._layout_display,
                    style._quirky_margins,
                    style._line_clamp,
                    style._font_medium,
                )
            interned = self._style_intern_cache.get(key)
        except TypeError:
            return style
        if interned is None:
            self._style_intern_cache[key] = style
            return style
        return interned

    def _get_container_size(self, element):
        """Return cached content-box ``(width, height)`` or ``None``."""
        if self._container_sizes is None:
            return None
        cached = self._container_size_cache.get(element)
        if cached is None and element not in self._container_size_cache:
            cached = self._container_sizes(element)
            self._container_size_cache[element] = cached
        return cached

    def _container_caps(self, node):
        """Return ``None`` or ``(container_names_or_none, size_mask)`` for ``node``."""
        caps = self._container_caps_cache.get(node, _MISSING)
        if caps is not _MISSING:
            return caps
        style = self._computed_cache.get(node)
        if style is None:
            style = self.computed_style(node)
        c_names = style["container-name"]
        if c_names == "none":
            c_names = None
        ct = style["container-type"]
        elem_mask = 0
        if ct != "normal" and style["display"] not in ("none", "contents"):
            has_size = ct == "size" or ct.startswith("size ")
            has_inline = (
                has_size or ct == "inline-size" or ct.startswith("inline-size ")
            )
            if has_inline and self._get_container_size(node) is not None:
                if has_size:
                    elem_mask = (
                        _container.REQ_W
                        | _container.REQ_H
                        | _container.REQ_I
                        | _container.REQ_B
                    )
                else:
                    vertical = style["writing-mode"] != "horizontal-tb"
                    elem_mask = _container.REQ_I | (
                        _container.REQ_H if vertical else _container.REQ_W
                    )
        caps = None if (c_names is None and elem_mask == 0) else (c_names, elem_mask)
        self._container_caps_cache[node] = caps
        return caps

    def _is_eligible_container(self, node, name, req_mask):
        """Whether ``node`` satisfies ``name`` and size containment ``req_mask``."""
        if name is None and req_mask == 0:
            return True
        caps = self._container_caps(node)
        if caps is None:
            return False
        c_names, elem_mask = caps
        if name is not None and (c_names is None or name not in c_names):
            return False
        return (elem_mask & req_mask) == req_mask

    def _nearest_any_container(self, candidate):
        """Amortized O(1) lookup for the nearest ancestor with any container caps."""
        cache = self._container_nearest_any_cache
        hit = cache.get(candidate, _MISSING)
        if hit is not _MISSING:
            return hit
        path = []
        cur = candidate
        found = None
        while cur is not None:
            cached = cache.get(cur, _MISSING)
            if cached is not _MISSING:
                found = cached
                break
            path.append(cur)
            if self._container_caps(cur) is not None:
                found = cur
                break
            cur = cur.parent_element
        for node in path:
            cache[node] = found
        return found

    def _nearest_container(self, candidate, name, req_mask):
        """Amortized O(1) lookup for the nearest eligible ancestor container."""
        if candidate is None:
            return None
        if req_mask and self._container_sizes is None:
            return None
        if name is None and req_mask == 0:
            return candidate
        cache = self._container_ancestor_cache
        subkey = (name, req_mask)
        per = cache.get(candidate)
        if per is not None and subkey in per:
            hit = per[subkey]
            if hit is not None and self._container_dep_sink is not None:
                self._container_dep_sink.add(hit)
            return hit
        cur = self._nearest_any_container(candidate)
        if cur is None:
            if per is None:
                cache[candidate] = {subkey: None}
            else:
                per[subkey] = None
            return None
        path = [candidate]
        found = None
        while cur is not None:
            cper = cache.get(cur)
            if cper is not None and subkey in cper:
                found = cper[subkey]
                break
            path.append(cur)
            caps = self._container_caps(cur)
            if caps is not None:
                c_names, elem_mask = caps
                if (name is None or (c_names is not None and name in c_names)) and (
                    elem_mask & req_mask
                ) == req_mask:
                    found = cur
                    break
            parent = cur.parent_element
            cur = None if parent is None else self._nearest_any_container(parent)
        for node in path:
            nper = cache.get(node)
            if nper is None:
                cache[node] = {subkey: found}
            else:
                nper[subkey] = found
        if found is not None and self._container_dep_sink is not None:
            self._container_dep_sink.add(found)
        return found

    def _container_unit_lookup(self, element, pseudo_element):
        """Callback returning the 100% size in CSS pixels for container units."""

        def lookup(axis: str, vertical: bool) -> float:
            if axis == "w":
                req = _container.REQ_W
                want_h = False
            elif axis == "h":
                req = _container.REQ_H
                want_h = True
            elif axis == "i":
                req = _container.REQ_H if vertical else _container.REQ_W
                want_h = vertical
            else:
                req = _container.REQ_W if vertical else _container.REQ_H
                want_h = not vertical
            if self._container_sizes is not None and element is not None:
                candidate = (
                    element if pseudo_element is not None else element.parent_element
                )
                container = self._nearest_container(candidate, None, req)
                if container is not None:
                    w, h = self._get_container_size(container)
                    return h if want_h else w
            vw, vh = self.viewport
            return vh if want_h else vw

        return lookup

    def _cq_unit_key(self, element, pseudo_element, cq_axes, vertical):
        """Cache key of resolved container-unit sizes for ``cq_axes``."""
        lookup = self._container_unit_lookup(element, pseudo_element)
        return (
            lookup("w", False) if cq_axes & properties._CQ_W else None,
            lookup("h", False) if cq_axes & properties._CQ_H else None,
            lookup("i", vertical) if cq_axes & properties._CQ_I else None,
            lookup("b", vertical) if cq_axes & properties._CQ_B else None,
        )

    def _canonical_container_chain(self, cond_list, parent):
        """Deduplicate equivalent ``ContainerConditionList``/``_ContainerChain``s."""
        canon_conds = []
        for cond in cond_list.conditions:
            ckey = _container._condition_key(cond)
            canon = self._canon_cond_cache.get(ckey)
            if canon is None:
                canon = cond
                self._canon_cond_cache[ckey] = canon
            canon_conds.append(canon)
        list_key = tuple(canon_conds)
        canon_list = self._canon_cond_list_cache.get(list_key)
        if canon_list is None:
            canon_list = _container.ContainerConditionList(canon_conds)
            self._canon_cond_list_cache[list_key] = canon_list
        chain_key = (canon_list, parent)
        chain = self._canon_chain_cache.get(chain_key)
        if chain is None:
            chain = _ContainerChain(canon_list, parent)
            self._canon_chain_cache[chain_key] = chain
        return chain

    def _container_custom_text(self, element, style, name: str, tokens=None) -> str:
        """Return cached serialized custom-property text for ``(element, name)``."""
        per = self._container_custom_text_cache.get(element)
        if per is not None:
            cached = per.get(name)
            if cached is not None:
                return cached
        else:
            per = {}
            self._container_custom_text_cache[element] = per
        raw = style[name] if tokens is None else tokens
        cached = _container._custom_tokens_text(raw)
        per[name] = cached
        return cached

    def _container_eval_contexts(self, container, need_size: bool):
        """Return ``(style_ctx, size_ctx)`` cached per ``container``."""
        entry = self._container_ctx_cache.get(container)
        if entry is None:
            c_style = self.computed_style(container)
            parent_el = container.parent_element
            parent_style = None if parent_el is None else self.computed_style(parent_el)
            compute_ctx = properties.ComputeContext(
                computed=c_style,
                parent=parent_style,
                root_font_size=c_style._root_font_size,
                viewport=self.viewport,
                is_root=parent_el is None,
                element=container,
                pseudo_element=None,
                prefers_dark=self._prefers_dark,
                root_line_height=c_style._root_line_height,
                container_unit_size=self._container_unit_lookup(container, None),
            )
            style_ctx = _container._StyleEvalContext(
                container, c_style, parent_style, compute_ctx, self
            )
            size_ctx = None
            if need_size:
                w, h = self._get_container_size(container)
                size_ctx = _container._SizeEvalContext(
                    w, h, c_style["writing-mode"] != "horizontal-tb", compute_ctx
                )
            entry = [style_ctx, size_ctx]
            self._container_ctx_cache[container] = entry
            return style_ctx, size_ctx
        style_ctx, size_ctx = entry
        if need_size and size_ctx is None:
            w, h = self._get_container_size(container)
            size_ctx = _container._SizeEvalContext(
                w,
                h,
                style_ctx.c_style["writing-mode"] != "horizontal-tb",
                style_ctx.compute_ctx,
            )
            entry[1] = size_ctx
        return style_ctx, size_ctx

    def _eval_container_condition(self, candidate, cond):
        """Whether one ``ContainerCondition`` matches for ``candidate``."""
        if cond.has_unknown:
            return False
        if cond.name is None and cond.req_mask == 0:
            container = candidate
        else:
            container = self._nearest_container(candidate, cond.name, cond.req_mask)
            if container is None:
                return False
        if cond.query is None:
            return True
        per_eval = self._container_eval_cache.get(container)
        if per_eval is not None:
            cached = per_eval.get(cond)
            if cached is not None:
                return cached
        else:
            per_eval = {}
            self._container_eval_cache[container] = per_eval
        if cond.req_mask == 0 and self._registry is None and not cond.has_range:
            c_style = self._computed_cache.get(container)
            if c_style is None:
                c_style = self.computed_style(container)
            if cond.uses_parent:
                parent_el = container.parent_element
                parent_style = (
                    None if parent_el is None else self.computed_style(parent_el)
                )
                s_key = (
                    cond,
                    id(c_style),
                    0 if parent_style is None else id(parent_style),
                )
            else:
                parent_style = None
                s_key = (cond, id(c_style), 0)
            s_cached = self._container_style_eval_cache.get(s_key)
            if s_cached is not None:
                result = s_cached[0]
                per_eval[cond] = result
                return result
            style_ctx, _ = self._container_eval_contexts(container, False)
            result = _container.evaluate_query_tree(cond.query, None, style_ctx) is True
            self._container_style_eval_cache[s_key] = (result, c_style, parent_style)
            per_eval[cond] = result
            return result
        style_ctx, size_ctx = self._container_eval_contexts(
            container, bool(cond.req_mask)
        )
        result = _container.evaluate_query_tree(cond.query, size_ctx, style_ctx) is True
        per_eval[cond] = result
        return result

    def _eval_condition_list(self, candidate, cond_list):
        """Whether any condition in ``cond_list`` matches for ``candidate``."""
        per = self._container_cond_cache.get(candidate)
        if per is not None:
            cached = per.get(cond_list)
            if cached is not None:
                return cached
        else:
            per = {}
            self._container_cond_cache[candidate] = per
        result = False
        for cond in cond_list.conditions:
            if self._eval_container_condition(candidate, cond):
                result = True
                break
        per[cond_list] = result
        return result

    def _style_custom_sig(self, style):
        """Compact hashable key of queried custom properties on ``style``."""
        if style is None or not self._container_queried_custom:
            return ()
        sid = id(style)
        sig = self._container_style_sig_cache.get(sid)
        if sig is None:
            sig = tuple(style.get(name) for name in self._container_queried_custom)
            self._container_style_sig_cache[sid] = (sig, style)
            return sig
        return sig[0]

    def _is_sig_container_transparent(self, cand_el) -> bool:
        """Whether ``cand_el`` (already cascaded) cannot set container or custom props."""
        matched_entry = self._matched_cache.get(cand_el)
        if matched_entry is None:
            return False
        sig = matched_entry[1]
        cached = self._container_sig_transparent_cache.get(sig)
        if cached is not None:
            return cached
        cascaded_entry = self._cascaded_cache.get(sig)
        if cascaded_entry is None:
            return False
        winners = cascaded_entry[0]
        transparent = (
            "container-type" not in winners
            and "container-name" not in winners
            and "all" not in winners
            and not any(name.startswith("--") for name in winners)
        )
        self._container_sig_transparent_cache[sig] = transparent
        return transparent

    def _get_cand_chains(self, cand_el):
        """Return the per-candidate chain outcome dict, shared when sound."""
        cache = self._container_chain_cache
        cand_chains = cache.get(cand_el)
        if cand_chains is not None:
            return cand_chains
        if self._registry is not None or self._container_has_range:
            cand_chains = {}
            cache[cand_el] = cand_chains
            return cand_chains
        cur = cand_el
        path = []
        if not self._container_uses_parent:
            while cur is not None:
                hit = cache.get(cur)
                if hit is not None:
                    for node in path:
                        cache[node] = hit
                    return hit
                if not self._is_sig_container_transparent(cur):
                    break
                path.append(cur)
                cur = cur.parent_element
        if cur is None:
            anc = None
            ssub = ((), ())
        else:
            anc = self._nearest_any_container(cur)
            if not self._container_queried_custom:
                ssub = ((), ())
            else:
                c_style = self._computed_cache.get(cur)
                if c_style is None:
                    c_style = self.computed_style(cur)
                c_sig = self._style_custom_sig(c_style)
                if self._container_uses_parent:
                    parent_el = cur.parent_element
                    p_style = (
                        None if parent_el is None else self.computed_style(parent_el)
                    )
                    p_sig = self._style_custom_sig(p_style)
                else:
                    p_sig = ()
                ssub = (c_sig, p_sig)
        per_shared = self._container_shared_chain_cache.get(anc)
        if per_shared is None:
            cand_chains = {}
            self._container_shared_chain_cache[anc] = {ssub: cand_chains}
        else:
            cand_chains = per_shared.get(ssub)
            if cand_chains is None:
                cand_chains = {}
                per_shared[ssub] = cand_chains
        if cur is not None:
            cache[cur] = cand_chains
        for node in path:
            cache[node] = cand_chains
        return cand_chains

    def _matches_container_chain_for(self, candidate, chain, cand_chains=None):
        """Iteratively evaluate a linked ``_ContainerChain`` for ``candidate``."""
        if cand_chains is None:
            cand_chains = self._get_cand_chains(candidate)
        cached = cand_chains.get(chain)
        if cached is not None:
            return cached
        pending = []
        cur = chain
        result = True
        while cur is not None:
            if cur in cand_chains:
                result = cand_chains[cur]
                break
            pending.append(cur)
            if not self._eval_condition_list(candidate, cur.condition_list):
                result = False
                break
            cur = cur.parent
        for item in pending:
            cand_chains[item] = result
        return result

    def _matches_container_chain(self, element, chain, pseudo_element):
        """Iteratively evaluate a linked ``_ContainerChain`` for ``element``."""
        candidate = element if pseudo_element is not None else element.parent_element
        if candidate is None:
            return False
        return self._matches_container_chain_for(candidate, chain)
