"""Time evaluation (ADR 0041): ``tools/bench_js_driver.py``'s loop as JS source.

``s = s + o.x * i`` and a few other loop shapes, each 200,000 iterations
through ``realm.evaluate_script``, in microseconds per iteration. The generator
line is a ``for-of`` over that many yielded values. The ``await`` line is an
async function awaiting a resolved value that many times (at most 100,000),
with the microtasks run.
"""

from __future__ import annotations

import argparse
import time

from fastenough import js

LOOPS = {
    "driver loop (globals)": (
        "var s = 0, i = 0, o = {x: 2}; for (; i < N; i = i + 1) s = s + o.x * i"
    ),
    "driver loop (locals)": (
        "(function () { var s = 0, o = {x: 2};"
        " for (var i = 0; i < N; i++) s = s + o.x * i })()"
    ),
    "arithmetic (locals, let)": (
        "{ let s = 0; for (let i = 0; i < N; i++) s += i * 2 }"
    ),
    "function call": (
        "(function () { function f(a) { return a + 1 }"
        " var s = 0; for (var i = 0; i < N; i++) s = f(s) })()"
    ),
    "method call, two arguments": (
        "(function () { var o = {x: 0, m(a, b) { return a + b }}, s = 0;"
        " for (var i = 0; i < N; i++) s = o.m(s, i) })()"
    ),
    "property writes": (
        "(function () { function P(v) { this.x = v; this.y = v }"
        " P.prototype.put = function (v) { this.x = v; this.y = v };"
        " var p = new P(0); for (var i = 0; i < N; i++) p.put(i) })()"
    ),
    "closure, made and called": (
        "(function () { var s = 0; for (var i = 0; i < N; i++) {"
        " const add = (a) => a + i; s = add(s) } })()"
    ),
    "if and && on properties": (
        "(function () { var o = {a: true, b: {c: 1}, d: null}, s = 0;"
        " for (var i = 0; i < N; i++) {"
        " if (o.a && o.b.c === 1 && typeof o.d !== 'function') s++ } })()"
    ),
    "object literal": (
        "(function () { var o; for (var i = 0; i < N; i++)"
        " o = {a: i, b: null, c: 'x', d: true} })()"
    ),
    "generator, per value": (
        "(function () { function* gen() { for (var i = 0; i < N; i++) yield i }"
        " var s = 0; for (const x of gen()) s += x })()"
    ),
    # An iteration is one element of 100,000, written once and read once.
    "typed array, per element": (
        "(function () { for (var r = 0; r < N / 100000; r++) {"
        " const a = new Float64Array(100000); let s = 0;"
        " for (let i = 0; i < a.length; i++) a[i] = i;"
        " for (let i = 0; i < a.length; i++) s += a[i] } })()"
    ),
}

AWAIT = (
    "var p = Promise.resolve(1); (async function () {"
    " var s = 0; for (var i = 0; i < N; i++) s += await p })()"
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=200_000)
    parser.add_argument("--runs", type=int, default=3)
    options = parser.parse_args()
    agent = js.get_engine().create_agent()
    realm = agent.create_realm()
    for name, source in LOOPS.items():
        source = source.replace("N", str(options.iterations))
        best = float("inf")
        for _ in range(options.runs):
            start = time.perf_counter()
            realm.evaluate_script(source)
            best = min(best, time.perf_counter() - start)
        print(f"{name}: {best / options.iterations * 1e6:.2f} us/iteration")
    count = min(options.iterations, 100_000)
    source = AWAIT.replace("N", str(count))
    best = float("inf")
    for _ in range(options.runs):
        start = time.perf_counter()
        realm.evaluate_script(source)
        agent.perform_microtask_checkpoint()
        best = min(best, time.perf_counter() - start)
    print(f"await, per await: {best / count * 1e6:.2f} us/iteration")


if __name__ == "__main__":
    main()
