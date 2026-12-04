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


def elements_in(document):
    """Every element in the document, including the root, in document order."""
    root = document.document_element
    stack = [root]
    while stack:
        element = stack.pop()
        yield element
        stack.extend(reversed(list(element.element_children())))


def resolve_all(page, stylesheet, user_agent=()):
    resolver = css.StyleResolver(user_agent=user_agent, author=stylesheet)
    for element in elements_in(page):
        resolver.cascaded_values(element)


def compute_all(page, stylesheet, user_agent=()):
    resolver = css.StyleResolver(user_agent=user_agent, author=stylesheet)
    for element in elements_in(page):
        resolver.computed_style(element)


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
    options = arguments.parse_args(argv)
    from fastenough.dom import parse

    user_agent = css.default_stylesheet() if options.user_agent else ()
    html = _load_bench_parse().synthetic_page()
    page = parse(html)
    stylesheet = css.parse_stylesheet(synthetic_author_stylesheet())
    element_count = sum(1 for _ in elements_in(page))

    elapsed = best_time(lambda: resolve_all(page, stylesheet, user_agent))
    computed = best_time(lambda: compute_all(page, stylesheet, user_agent))

    print(f"best of {RUNS} runs")
    print(f"page: {len(html):,} chars, {element_count:,} elements")
    print(f"stylesheet: {len(stylesheet.rules):,} style rules")
    if options.user_agent:
        print("user-agent stylesheet: included")
    print(f"cascade all elements: {elapsed * 1000:.1f}ms")
    print(f"computed style for all elements: {computed * 1000:.1f}ms")
    if options.memory:
        peak, memo = cascade_memory(page, stylesheet, user_agent)
        print(f"tracemalloc peak of one cascade pass: {peak / 2**20:.1f} MiB")
        print(f"inner-selector memo entries: {memo:,}")


if __name__ == "__main__":
    main()
