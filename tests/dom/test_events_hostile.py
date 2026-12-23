"""Hostile sizes for dispatch and mutation observers.

Each case runs at two sizes and bounds the ratio of the times, so quadratic
behavior fails. The collector is off while timing: it is what would make the
ratio noisy.
"""

from __future__ import annotations

import gc
import sys
import time

import pytest

from fastenough import dom
from fastenough.dom import Event, MutationObserver


def _ratio(make, small, large, runs=3):
    """Best time of ``make(large)()`` over that of ``make(small)()``."""
    best = []
    for size in (small, large):
        times = []
        for _ in range(runs):
            run = make(size)
            gc.collect()
            gc.disable()
            try:
                start = time.perf_counter()
                run()
                times.append(time.perf_counter() - start)
            finally:
                gc.enable()
        best.append(min(times))
    return best[1] / best[0]


def _deep(document, depth):
    """The leaf and root of a chain, built from the bottom (appending is O(depth))."""
    leaf = node = document.create_element("div")
    for _ in range(depth - 1):
        parent = document.create_element("div")
        parent.append(node)
        node = parent
    return leaf, node


@pytest.mark.slow
def test_dispatch_through_a_deep_tree():
    def make(depth):
        leaf, root = _deep(dom.parse(""), depth)
        calls = []
        root.add_event_listener("x", calls.append, True)
        root.add_event_listener("x", calls.append)

        def run():
            for _ in range(20):
                calls.clear()
                leaf.dispatch_event(Event("x", bubbles=True))
            assert len(calls) == 2

        return run

    assert depth_is_past_the_recursion_limit()
    assert _ratio(make, 2_500, 10_000) < 8


def depth_is_past_the_recursion_limit():
    return 10_000 > sys.getrecursionlimit()


@pytest.mark.slow
def test_observed_mutation_in_a_deep_tree():
    leaf, root = _deep(dom.parse(""), 10_000)
    observer = MutationObserver(lambda records, o: None)
    observer.observe(root, subtree=True, attributes=True, child_list=True)
    leaf.set_attribute("a", "1")
    leaf.remove()
    assert len(observer.take_records()) == 2


@pytest.mark.slow
def test_many_listeners_removing_each_other():
    def make(count):
        target = dom.EventTarget()
        calls = []
        listeners = []

        def listener(number):
            def run(event):
                calls.append(number)
                if number % 2 == 0:
                    target.remove_event_listener("x", listeners[number + 1])

            return run

        listeners.extend(listener(number) for number in range(count))

        def run():
            for item in listeners:
                target.add_event_listener("x", item)
            target.dispatch_event(Event("x"))
            assert calls == list(range(0, count, 2))

        return run

    assert _ratio(make, 2_500, 10_000) < 8


@pytest.mark.slow
def test_moving_every_node_of_an_observed_subtree():
    def make(count):
        document = dom.parse("<body></body>")
        body = document.body
        parents = [
            body.append(document.create_element("div")) for _ in range(count // 100)
        ]
        leaves = []
        for parent in parents:
            leaves += [parent.append(document.create_element("p")) for _ in range(100)]
        observer = MutationObserver(lambda records, o: None)
        observer.observe(body, subtree=True, child_list=True)

        def run():
            for number, leaf in enumerate(leaves):
                parents[(number // 100 + 1) % len(parents)].append(leaf)
            assert len(observer.take_records()) == 2 * count
            document.notify_mutation_observers()

        return run

    assert _ratio(make, 25_000, 100_000, runs=1) < 8


@pytest.mark.slow
def test_replacing_many_children_is_linear_and_one_record():
    def make(count):
        target = dom.parse("<body></body>").body
        target.inner_html = "<i></i>" * count
        old = tuple(target.child_nodes)
        observer = MutationObserver(lambda records, o: None)
        observer.observe(target, subtree=True, child_list=True)
        markup = "<b></b>" * count

        def run():
            target.inner_html = markup
            (record,) = observer.take_records()
            assert record.removed_nodes == old
            assert len(record.added_nodes) == count

        return run

    assert _ratio(make, 12_500, 50_000) < 8


@pytest.mark.slow
def test_moving_one_node_many_times_keeps_one_transient():
    body = dom.parse("<body><div></div><p></p></body>").body
    div, node = body.children
    observer = MutationObserver(lambda records, o: None)
    observer.observe(body, subtree=True, child_list=True)
    for _ in range(20_000):
        div.append(node)
        body.append(node)
    assert len(node._registrations) <= 2
    observer.disconnect()
