"""Slow scaling tests for the cascade and its rule index.

The cascade resolves every element independently, so doubling the number of
elements should about double the time. The index is built once per resolver,
so four times the rules should also take about four times as long. Both use
the same timing approach as the parser scaling tests: a collection before each
run, the garbage collector disabled while timing, best of five, and the two
sizes measured alternately so machine load affects them alike.
"""

import gc
import time

import pytest

from fastenough import css
from fastenough.css import selectors
from fastenough.css.stylesheet import Origin, StyleRule, StyleSheet
from fastenough.dom import parse


def _page(blocks):
    parts = ["<!DOCTYPE html><html><body>"]
    for index in range(blocks):
        parts.append(
            f'<section id="s{index}">'
            f'<div class="card card-{index % 5}" data-index="{index}">'
            f'<p class="lede">Text <b>bold</b> <a href="/x">link</a></p>'
            "<ul><li>one</li><li>two</li></ul></div></section>"
        )
    parts.append("</body></html>")
    return parse("".join(parts))


def _elements(document):
    stack = [document.document_element]
    while stack:
        element = stack.pop()
        yield element
        stack.extend(reversed(list(element.element_children())))


def _nested_page(depth):
    """A single chain of ``depth`` divs, to exercise parent-to-child computation."""
    parts = ["<!DOCTYPE html><html><body>"]
    parts.extend("<div>" for _ in range(depth))
    parts.append("x")
    parts.extend("</div>" for _ in range(depth))
    parts.append("</body></html>")
    return parse("".join(parts))


def _cascade_all(document, stylesheet):
    resolver = css.StyleResolver(user_agent=(), author=stylesheet)
    for element in _elements(document):
        resolver.cascaded_values(element)


def _compute_all(document, stylesheet):
    resolver = css.StyleResolver(user_agent=(), author=stylesheet)
    for element in _elements(document):
        resolver.computed_style(element)


def _name_sheet(count):
    text = "\n".join(f".nomatch-{index} {{ color: red }}" for index in range(count))
    return css.parse_stylesheet(text)


def _unmatched_rule_sheet(count):
    """``count`` rules that share a class no element in the page has."""
    selector = selectors.compile(".nomatch")
    rules = [StyleRule(selector, ".nomatch", [], index, None) for index in range(count)]
    return StyleSheet(Origin.AUTHOR, rules)


def _best_times(operation, first, second, runs=5):
    best_first = best_second = None
    gc.disable()
    try:
        for _ in range(runs):
            for argument, is_first in ((first, True), (second, False)):
                gc.collect()
                start = time.perf_counter()
                operation(argument)
                elapsed = time.perf_counter() - start
                if is_first:
                    if best_first is None or elapsed < best_first:
                        best_first = elapsed
                elif best_second is None or elapsed < best_second:
                    best_second = elapsed
    finally:
        gc.enable()
    return best_first, best_second


@pytest.mark.slow
def test_cascade_time_grows_linearly_with_elements():
    small_page = _page(1_000)
    large_page = _page(4_000)
    stylesheet = _name_sheet(200)

    small_time, large_time = _best_times(
        lambda page: _cascade_all(page, stylesheet), small_page, large_page
    )

    assert large_time < small_time * 6, (
        f"cascading 4x the elements took {large_time / small_time:.1f}x as long"
    )


@pytest.mark.slow
def test_cascade_time_grows_linearly_with_rules_that_cannot_match():
    page = _page(40)
    small_rules = _unmatched_rule_sheet(60_000)
    large_rules = _unmatched_rule_sheet(240_000)

    small_time, large_time = _best_times(
        lambda stylesheet: _cascade_all(page, stylesheet), small_rules, large_rules
    )

    assert large_time < small_time * 6, (
        f"indexing 4x the rules took {large_time / small_time:.1f}x as long"
    )


@pytest.mark.slow
def test_computed_style_time_grows_linearly_with_flat_elements():
    small_page = _page(1_000)
    large_page = _page(4_000)
    stylesheet = _name_sheet(200)

    small_time, large_time = _best_times(
        lambda page: _compute_all(page, stylesheet), small_page, large_page
    )

    assert large_time < small_time * 6, (
        f"computing 4x the elements took {large_time / small_time:.1f}x as long"
    )


@pytest.mark.slow
def test_computed_style_time_grows_linearly_with_nested_elements():
    small_page = _nested_page(1_000)
    large_page = _nested_page(4_000)
    stylesheet = _name_sheet(200)

    small_time, large_time = _best_times(
        lambda page: _compute_all(page, stylesheet), small_page, large_page
    )

    assert large_time < small_time * 6, (
        f"computing 4x the nested elements took {large_time / small_time:.1f}x as long"
    )
