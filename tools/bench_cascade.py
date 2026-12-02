"""Benchmark the cascade on a synthetic page and stylesheet.

The page is the one ``tools/bench_parse.py`` generates (about 1 MB of
sections, cards, paragraphs, lists and tables). The author stylesheet has about
1,000 rules mixing id, class, type, attribute and descendant selectors. The
measurement resolves every element's cascaded values and then every element's
computed style, best of five, with a fresh resolver per run so the per-element
cache starts empty.

    .venv/bin/python tools/bench_cascade.py
"""

import importlib.util
import time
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


def resolve_all(page, stylesheet):
    resolver = css.StyleResolver(user_agent=(), author=stylesheet)
    for element in elements_in(page):
        resolver.cascaded_values(element)


def compute_all(page, stylesheet):
    resolver = css.StyleResolver(user_agent=(), author=stylesheet)
    for element in elements_in(page):
        resolver.computed_style(element)


def best_time(operation, runs=RUNS):
    best = None
    for _ in range(runs):
        start = time.perf_counter()
        operation()
        elapsed = time.perf_counter() - start
        if best is None or elapsed < best:
            best = elapsed
    return best


def main():
    from fastenough.dom import parse

    html = _load_bench_parse().synthetic_page()
    page = parse(html)
    stylesheet = css.parse_stylesheet(synthetic_author_stylesheet())
    element_count = sum(1 for _ in elements_in(page))

    elapsed = best_time(lambda: resolve_all(page, stylesheet))
    computed = best_time(lambda: compute_all(page, stylesheet))

    print(f"best of {RUNS} runs")
    print(f"page: {len(html):,} chars, {element_count:,} elements")
    print(f"stylesheet: {len(stylesheet.rules):,} style rules")
    print(f"cascade all elements: {elapsed * 1000:.1f}ms")
    print(f"computed style for all elements: {computed * 1000:.1f}ms")


if __name__ == "__main__":
    main()
