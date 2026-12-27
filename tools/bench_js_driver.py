"""Time the JS driver loop (ADR 0041's table).

The loop ``s = s + o.x * i``, 200,000 iterations, written as engine
generators the way evaluation will run it: one generator per node, ``get`` on
an ordinary object, the number operations. ``--inline`` reads literals and
variables inside the node that uses them, ADR 0041's allowed shortcut. The
step check's cost is the difference from the same loop without it.
"""

from __future__ import annotations

import argparse
import cProfile
import pstats
import time
from types import GeneratorType

from fastenough.js.api.limits import Limits
from fastenough.js.python.interpreter import driver
from fastenough.js.python.interpreter.agent import Agent
from fastenough.js.python.runtime import conversions, numbers
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.operations import create_data_property, get
from fastenough.js.python.runtime.realm import create_realm


def literal(env, node):
    yield from ()
    return node[1]


def identifier(env, node):
    yield from ()
    return env[node[1]]


def member(env, node):
    obj = yield evaluate(env, node[1])
    return (yield get(obj, node[2]))


def arithmetic(env, node):
    left = yield evaluate(env, node[2])
    right = yield evaluate(env, node[3])
    if type(left) is float and type(right) is float:
        return node[1](left, right)
    left = yield conversions.to_numeric(left)
    right = yield conversions.to_numeric(right)
    return node[1](left, right)


def less(env, node):
    left = yield evaluate(env, node[1])
    right = yield evaluate(env, node[2])
    return left < right


def assign(env, node):
    value = yield evaluate(env, node[2])
    env[node[1]] = value
    return value


def for_loop(env, node):
    _, test, body, update = node
    while conversions.to_boolean((yield evaluate(env, test))):
        yield evaluate(env, body)
        yield evaluate(env, update)


def evaluate(env, node):
    return node[0](env, node)


def operand(env, node):
    """The shortcut: the value itself, or a generator that gives it."""
    kind = node[0]
    if kind is literal:
        return node[1]
    if kind is identifier:
        return env[node[1]]
    return kind(env, node)


def member_inline(env, node):
    obj = operand(env, node[1])
    if type(obj) is GeneratorType:
        obj = yield obj
    return (yield get(obj, node[2]))


def arithmetic_inline(env, node):
    left = operand(env, node[2])
    if type(left) is GeneratorType:
        left = yield left
    right = operand(env, node[3])
    if type(right) is GeneratorType:
        right = yield right
    if type(left) is float and type(right) is float:
        return node[1](left, right)
    raise TypeError("the benchmark only has numbers")


def less_inline(env, node):
    yield from ()
    return operand(env, node[1]) < operand(env, node[2])


def program(count, inline):
    math_ = arithmetic_inline if inline else arithmetic
    dot = member_inline if inline else member
    compare = less_inline if inline else less
    s, i, o = (identifier, "s"), (identifier, "i"), (identifier, "o")
    one = (literal, 1.0)
    body = (
        assign,
        "s",
        (math_, numbers.add, s, (math_, numbers.multiply, (dot, o, "x"), i)),
    )
    update = (assign, "i", (math_, numbers.add, i, one))
    return (for_loop, (compare, i, (literal, float(count))), body, update)


def run_once(count, inline, agent=None):
    agent = agent or Agent(Limits())
    realm = create_realm(agent)
    obj = JSObject(realm.intrinsics["%Object.prototype%"])
    agent.run(create_data_property(obj, "x", 2.0), realm=realm)
    env = {"s": 0.0, "i": 0.0, "o": obj}
    start = time.perf_counter()
    agent.run(evaluate(env, program(count, inline)), realm=realm)
    elapsed = time.perf_counter() - start
    assert env["s"] == float(count) * (count - 1)
    return elapsed


def unchecked_drive(agent, generator):
    """``driver.drive`` without the step check, to measure it."""
    stack = [generator]
    value = None
    error = None
    try:
        while True:
            try:
                if error is None:
                    request = stack[-1].send(value)
                else:
                    pending, error = error, None
                    request = stack[-1].throw(pending)
            except StopIteration as stop:
                stack.pop()
                if not stack:
                    return stop.value
                value = stop.value
            except Exception as raised:
                stack.pop()
                if not stack:
                    raise
                error = raised
            else:
                if type(request) is not GeneratorType:
                    raise RuntimeError("not a generator")
                stack.append(request)
                value = None
    finally:
        while stack:
            stack.pop().close()


def main():
    from fastenough.js.python.interpreter import agent as agent_module

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=200_000)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--profile", action="store_true")
    options = parser.parse_args()
    count = options.iterations
    if options.profile:
        profiler = cProfile.Profile()
        profiler.runcall(run_once, count, False)
        pstats.Stats(profiler).sort_stats("tottime").print_stats(12)
        return
    for inline in (False, True):
        checked = min(run_once(count, inline) for _ in range(options.runs))
        agent_module.drive = unchecked_drive
        try:
            plain = min(run_once(count, inline) for _ in range(options.runs))
        finally:
            agent_module.drive = driver.drive
        steps = Agent()
        run_once(count, inline, steps)
        name = "inline literals and reads" if inline else "one generator per node"
        print(
            f"{name}: {checked / count * 1e6:.2f} us/iteration, "
            f"{steps._steps / count:.0f} steps/iteration; without the step "
            f"check {plain / count * 1e6:.2f} us "
            f"(check: {(checked - plain) / steps._steps * 1e9:.0f} ns/step)"
        )


if __name__ == "__main__":
    main()
