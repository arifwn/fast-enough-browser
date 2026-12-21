"""Benchmark the cascade on a synthetic page and stylesheet.

The page is the one ``tools/bench_parse.py`` generates (about 1 MB of
sections, cards, paragraphs, lists and tables). The author stylesheet has about
1,000 rules mixing id, class, type, attribute and descendant selectors. The
measurement resolves every element's cascaded values and then every element's
computed style, best of five, with a fresh resolver per run so the per-element
cache starts empty.

    .venv/bin/python tools/bench_cascade.py

By default the resolver has no user-agent sheet, matching the numbers in
``docs/modules/css.md``. Flags:

* ``--user-agent`` includes ``css.default_stylesheet()`` in the resolver,
  the configuration a real cascade pass uses.
* ``--memory`` also measures one cascade pass under ``tracemalloc`` and
  prints its peak memory and the number of inner-selector memo entries.
  Combine it with ``--user-agent`` for the memory-heavy configuration:
  only inner selectors are memoized, so the memo should stay small while
  the peak shows what a cascade pass really allocates.
* ``--stats`` adds one untimed cascade pass that counts, per element, the
  candidate selectors the rule index offers, how many of those the
  ancestor filter rejects before matching, and how many match. It mirrors
  ``StyleResolver._rule_matches`` in ``StatsResolver`` below; keep the two
  in sync. It also adds one untimed computed pass over the two sharing
  caches: the computed-style cache hit rate over all elements, the
  cascaded-values cache hit rate over the lookups that pass performs
  (one per computed style), and the entry count of each cache.
* ``--descendant`` appends about 300 author rules whose subjects are
  common on the page but whose ancestors never are (``.missing-N p``,
  ``#absent-N li a``, ``table.none-N td``), the shape real-world sheets
  are full of and the ancestor filter exists for.
* ``--pseudo`` appends about 100 rules whose subjects are pseudo-elements
  (``.bench-N::before``, ``p::after``) and also times one
  ``computed_style(element, "::before")`` pass over every element, the
  pseudo-element path a renderer's text layout would take. That pass runs
  on a fresh resolver and so includes computing every originating
  element's style first; the added rules also change the element-pass
  numbers, so compare element passes with and without this flag
  separately.
* ``--scope`` wraps the synthetic stylesheet's rules in ~300 ``@scope``
  blocks with component-like roots (``.card``, ``.card-N``, ``.block-N``,
  ``.section``, ``#card-N``), half of them with a ``to (...)`` limit.
* ``--container`` wraps the synthetic stylesheet's rules in ~300
  ``@container`` blocks mixing named, size and ``style()`` conditions,
  evaluated with a fixed ``container_sizes`` callable.
"""

import argparse
import importlib.util
import time
import tracemalloc
from pathlib import Path

from fastenough import css

RUNS = 5


def _load_bench_parse():
    path = Path(__file__).with_name("bench_parse.py")
    spec = importlib.util.spec_from_file_location("_bench_parse", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_TYPES = ("section", "div", "p", "ul", "li", "table", "td", "a", "h2", "span")


def synthetic_author_stylesheet():
    """A deterministic stylesheet of about 1,000 varied rules.

    Selectors are unique where possible, so the rule index keeps the candidate
    set small: a shared class or attribute bucket with hundreds of rules would
    benchmark selector matching rather than the cascade.
    """
    parts = []
    for index in range(680):
        parts.append(
            f"#card-{index} {{ color: #c0{index % 10}0; margin: {index % 7}px }}"
        )
    for index in range(100):
        parts.append(
            f".bench-{index} {{ padding: {index % 5}px;"
            f" border-color: #00{index % 100:02d}; }}"
        )
    for index in range(100):
        parts.append(f"{_TYPES[index % len(_TYPES)]} {{ margin-top: {index % 11}px; }}")
    for index in range(20):
        parts.append(f'[data-bench="{index}"] {{ background-color: #0{index % 10}0; }}')
    for index in range(100):
        parts.append(
            f"section .card-body .bench-{index} {{ line-height: 1.{index % 9}; }}"
        )
    return "\n".join(parts)


def descendant_heavy_rules():
    """About 300 rules that reach common subject buckets but never match.

    Every subject (``p``, ``a``, ``td``) is common on the page, and every
    required ancestor (``.missing-N``, ``#absent-N``, ``table.none-N``)
    is absent, so each rule is a candidate on many elements and fails on
    its ancestors: the descendant-heavy shape the ancestor filter exists
    for.
    """
    parts = []
    for index in range(100):
        parts.append(f".missing-{index} p {{ padding: {index % 5}px; }}")
    for index in range(100):
        parts.append(f"#absent-{index} li a {{ color: #0{index % 10}0; }}")
    for index in range(100):
        parts.append(f"table.none-{index} td {{ border-color: #00{index % 100:02d}; }}")
    return "\n".join(parts)


def pseudo_element_rules():
    """About 100 rules whose subjects are pseudo-elements, for ``--pseudo``.

    The classed subjects reach the same buckets as the element rules, and
    the typed ones are indexed under their type, so a ``::before`` pass
    really matches, cascades and computes for most elements.
    """
    parts = []
    for index in range(60):
        parts.append(
            f".bench-{index}::before {{ content: 'n{index}'; color: #10{index % 10}0; }}"
        )
    for index in range(40):
        parts.append(f"{_TYPES[index % len(_TYPES)]}::after {{ content: 'a{index}'; }}")
    return "\n".join(parts)


def scoped_author_stylesheet():
    """Wrap the synthetic rules in ~300 ``@scope`` blocks, half with ``to (...)``."""
    rules = synthetic_author_stylesheet().splitlines()
    roots = [
        *(f".card-{index % 5}" for index in range(100)),
        *(f".block-{index % 7}" for index in range(100)),
        *(f"#card-{index}" for index in range(50)),
        *(".section" for _ in range(50)),
    ]
    limits = (".data", ".list", ".card-header")
    parts = []
    per_scope = max(1, len(rules) // len(roots))
    rule_index = 0
    for block_index, root in enumerate(roots):
        end = len(rules) if block_index == len(roots) - 1 else rule_index + per_scope
        body = " ".join(rules[rule_index:end])
        rule_index = end
        if block_index % 2 == 0:
            limit = limits[block_index % len(limits)]
            parts.append(f"@scope ({root}) to ({limit}) {{ {body} }}")
        else:
            parts.append(f"@scope ({root}) {{ {body} }}")
    return "\n".join(parts)


def container_author_stylesheet():
    """Wrap the synthetic rules in ~300 ``@container`` blocks mixing conditions."""
    rules = synthetic_author_stylesheet().splitlines()
    conditions = (
        "card (width > 200px)",
        "panel style(--theme: light)",
        "(inline-size >= 10em) and style(--mode: compact)",
        "(width > 100px)",
        "style(--mode: compact)",
        "card (width > 200px), style(--theme: light)",
    )
    parts = [
        "section { container: card / inline-size; --mode: compact; }",
        ".card { container: panel / size; --theme: light; }",
    ]
    count = 300
    per_block = max(1, len(rules) // count)
    rule_index = 0
    for block_index in range(count):
        end = len(rules) if block_index == count - 1 else rule_index + per_block
        body = " ".join(rules[rule_index:end])
        rule_index = end
        cond = conditions[block_index % len(conditions)]
        parts.append(f"@container {cond} {{ {body} }}")
    return "\n".join(parts)


def elements_in(document):
    """Every element in the document, including the root, in document order."""
    root = document.document_element
    stack = [root]
    while stack:
        element = stack.pop()
        yield element
        stack.extend(reversed(list(element.element_children())))


def resolve_all(page, stylesheet, user_agent=(), container_sizes=None):
    resolver = css.StyleResolver(
        user_agent=user_agent, author=stylesheet, container_sizes=container_sizes
    )
    for element in elements_in(page):
        resolver.cascaded_values(element)


def compute_all(page, stylesheet, user_agent=(), container_sizes=None):
    resolver = css.StyleResolver(
        user_agent=user_agent, author=stylesheet, container_sizes=container_sizes
    )
    for element in elements_in(page):
        resolver.computed_style(element)


def compute_all_pseudo(page, stylesheet, user_agent=()):
    """One ``::before`` computed-style pass over every element."""
    resolver = css.StyleResolver(user_agent=user_agent, author=stylesheet)
    for element in elements_in(page):
        resolver.computed_style(element, "::before")


def icon_pseudo_benchmark(parse_fn):
    """Build the 1,500-class / 5,000-element icon-font ``::before`` benchmark."""
    rules = "\n".join(f".icon-{i}::before {{ content: 'x'; }}" for i in range(1500))
    elements = "".join(
        f'<div class="icon-{i % 1500}"></div>' if i < 1000 else "<div></div>"
        for i in range(5000)
    )
    page = parse_fn(elements)
    empty_sheet = css.parse_stylesheet("")
    icon_sheet = css.parse_stylesheet(rules)
    without_rules = best_time(lambda: compute_all_pseudo(page, empty_sheet))
    with_rules = best_time(lambda: compute_all_pseudo(page, icon_sheet))
    return without_rules, with_rules


def cascade_memory(page, stylesheet, user_agent=()):
    """One cascade pass under tracemalloc.

    Returns the peak traced memory of the pass (resolver construction
    included) and the number of inner-selector memo entries left in the
    resolver afterwards.
    """
    tracemalloc.start()
    try:
        resolver = css.StyleResolver(user_agent=user_agent, author=stylesheet)
        for element in elements_in(page):
            resolver.cascaded_values(element)
        peak = tracemalloc.get_traced_memory()[1]
        memo = len(resolver._selector_cache)
    finally:
        tracemalloc.stop()
    return peak, memo


class StatsResolver(css.StyleResolver):
    """A resolver that counts the candidate loop's outcomes.

    ``_rule_matches`` is a copy of the element path of
    ``StyleResolver._match_candidates`` with counters added (the pseudo path
    never enters it); when the real one changes, change this copy too, or
    the ``--stats`` numbers stop describing the code they measure.
    """

    def __init__(self, *arguments, **keywords):
        super().__init__(*arguments, **keywords)
        self.candidate_count = 0
        self.rejection_count = 0
        self.match_count = 0

    def _candidates(self, element):
        for entry in super()._candidates(element):
            self.candidate_count += 1
            yield entry

    def _rule_matches(self, element):
        matches = {}
        counts = self._ancestor_counts(element) if self._has_ancestor_keys else None
        for sheet, origin, order, rule, selector, ranks, important in self._candidates(
            element
        ):
            keys = selector.ancestor_keys
            if keys:
                present = True
                for key in keys:
                    if key not in counts:
                        present = False
                        break
                if not present:
                    self.rejection_count += 1
                    continue
            if not selector.matches(element, self._selector_cache):
                continue
            self.match_count += 1
            specificity = selector.specificity
            current = matches.get(id(rule))
            if current is None or specificity > current[4]:
                matches[id(rule)] = (
                    sheet,
                    origin,
                    order,
                    rule,
                    specificity,
                    ranks,
                    important,
                )
        return matches.values()


def cascade_stats(page, stylesheet, user_agent=()):
    """One untimed cascade pass that counts candidates and matches."""
    resolver = StatsResolver(user_agent=user_agent, author=stylesheet)
    for element in elements_in(page):
        resolver.cascaded_values(element)
    return resolver


def sharing_stats(page, stylesheet, user_agent=()):
    """One untimed computed pass, measuring the two sharing caches.

    The pass visits every element in document order on a fresh resolver,
    so each element is one ``computed_style`` call whose ancestors are
    already cached: every element is one computed-style cache lookup,
    every miss computes one style and so makes one cascaded-values lookup,
    and each miss adds exactly one entry to its cache. The entry counts
    therefore are the miss counts.
    """
    resolver = css.StyleResolver(user_agent=user_agent, author=stylesheet)
    for element in elements_in(page):
        resolver.computed_style(element)
    return len(resolver._style_cache), len(resolver._cascaded_cache)


def best_time(operation, runs=RUNS):
    best = None
    for _ in range(runs):
        start = time.perf_counter()
        operation()
        elapsed = time.perf_counter() - start
        if best is None or elapsed < best:
            best = elapsed
    return best


def main(argv=None):
    arguments = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    arguments.add_argument(
        "--user-agent",
        action="store_true",
        help="include css.default_stylesheet() in the resolver",
    )
    arguments.add_argument(
        "--memory",
        action="store_true",
        help="also print the tracemalloc peak of one cascade pass",
    )
    arguments.add_argument(
        "--stats",
        action="store_true",
        help="also print per-element candidate, rejection and match counts",
    )
    arguments.add_argument(
        "--descendant",
        action="store_true",
        help="append 300 rules whose subjects are common but whose "
        "ancestors never match",
    )
    arguments.add_argument(
        "--pseudo",
        action="store_true",
        help="append 100 pseudo-element rules and also time one ::before "
        "computed pass over all elements",
    )
    arguments.add_argument(
        "--scope",
        action="store_true",
        help="wrap the synthetic rules in ~300 @scope blocks (half with to (...))",
    )
    arguments.add_argument(
        "--container",
        action="store_true",
        help="wrap the synthetic rules in ~300 @container blocks with a fixed size callable",
    )
    options = arguments.parse_args(argv)
    from fastenough.dom import parse

    user_agent = css.default_stylesheet() if options.user_agent else ()
    html = _load_bench_parse().synthetic_page()
    page = parse(html)
    if options.scope:
        author_text = scoped_author_stylesheet()
    elif options.container:
        author_text = container_author_stylesheet()
    else:
        author_text = synthetic_author_stylesheet()
    container_sizes = (lambda _el: (480.0, 320.0)) if options.container else None
    if options.descendant:
        author_text += "\n" + descendant_heavy_rules()
    if options.pseudo:
        author_text += "\n" + pseudo_element_rules()
    stylesheet = css.parse_stylesheet(author_text)
    element_count = sum(1 for _ in elements_in(page))

    elapsed = best_time(
        lambda: resolve_all(page, stylesheet, user_agent, container_sizes)
    )
    computed = best_time(
        lambda: compute_all(page, stylesheet, user_agent, container_sizes)
    )

    print(f"best of {RUNS} runs")
    print(f"page: {len(html):,} chars, {element_count:,} elements")
    if options.scope:
        rule_count = sum(1 for _ in stylesheet.style_rules())
        print(
            f"stylesheet: {rule_count:,} style rules in"
            f" {len(stylesheet.rules):,} @scope blocks"
        )
    elif options.container:
        rule_count = sum(1 for _ in stylesheet.style_rules())
        print(
            f"stylesheet: {rule_count:,} style rules in"
            f" {len(stylesheet.rules) - 2:,} @container blocks"
        )
    else:
        print(f"stylesheet: {len(stylesheet.rules):,} style rules")
    if options.user_agent:
        print("user-agent stylesheet: included")
    if options.pseudo:
        pseudo = best_time(lambda: compute_all_pseudo(page, stylesheet, user_agent))
        icon_without, icon_with = icon_pseudo_benchmark(parse)
    else:
        pseudo = None
    print(f"cascade all elements: {elapsed * 1000:.1f}ms")
    print(f"computed style for all elements: {computed * 1000:.1f}ms")
    if pseudo is not None:
        print(f"::before computed style for all elements: {pseudo * 1000:.1f}ms")
        print(
            "::before icon page (5,000 elements, no ::before / 1,500 class rules): "
            f"{icon_without * 1000:.1f}ms / {icon_with * 1000:.1f}ms "
            f"({icon_with / icon_without:.2f}x)"
        )
    if options.stats:
        stats = cascade_stats(page, stylesheet, user_agent)
        print(f"candidates per element: {stats.candidate_count / element_count:.1f}")
        print(
            "ancestor filter rejections per element: "
            f"{stats.rejection_count / element_count:.1f}"
        )
        print(f"matches per element: {stats.match_count / element_count:.1f}")
        style_entries, cascaded_entries = sharing_stats(page, stylesheet, user_agent)
        print(
            "computed-style cache: "
            f"{style_entries:,} entries, "
            f"{100 * (element_count - style_entries) / element_count:.1f}% hits "
            "of one computed pass"
        )
        print(
            "cascaded-values cache: "
            f"{cascaded_entries:,} entries, "
            f"{100 * (style_entries - cascaded_entries) / style_entries:.1f}% hits "
            f"of the pass's {style_entries:,} lookups"
        )
    if options.memory:
        peak, memo = cascade_memory(page, stylesheet, user_agent)
        print(f"tracemalloc peak of one cascade pass: {peak / 2**20:.1f} MiB")
        print(f"inner-selector memo entries: {memo:,}")


if __name__ == "__main__":
    main()
