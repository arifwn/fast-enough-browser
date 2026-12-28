"""Time evaluation (ADR 0041): ``tools/bench_js_driver.py``'s loop as JS source.

``s = s + o.x * i`` and a few other loop shapes, each 200,000 iterations
through ``realm.evaluate_script``, in microseconds per iteration. The generator
line is a ``for-of`` over that many yielded values.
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=200_000)
    parser.add_argument("--runs", type=int, default=3)
    options = parser.parse_args()
    realm = js.get_engine().create_agent().create_realm()
    for name, source in LOOPS.items():
        source = source.replace("N", str(options.iterations))
        best = float("inf")
        for _ in range(options.runs):
            start = time.perf_counter()
            realm.evaluate_script(source)
            best = min(best, time.perf_counter() - start)
        print(f"{name}: {best / options.iterations * 1e6:.2f} us/iteration")


if __name__ == "__main__":
    main()
