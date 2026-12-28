"""The driver's contract, with hand-written engine generators."""

import itertools
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from fastenough.js.api.errors import Terminated
from fastenough.js.api.limits import Limits
from fastenough.js.api.values import Undefined
from fastenough.js.python.interpreter.agent import REPORT_EVERY, Agent
from fastenough.js.python.interpreter.driver import (
    JSThrow,
    Request,
    Suspend,
    run_slice,
    stack_dump,
)
from fastenough.js.python.runtime import surrounding
from fastenough.js.python.runtime.functions import arg, create_builtin_function
from fastenough.js.python.runtime.realm import create_realm
from fastenough.utils import progress
from fastenough.utils.progress import ProgressCancelled


class Engine:
    """An agent with a realm, and ways to run things in it."""

    def __init__(self, **limits):
        self.errors = []
        self.agent = Agent(Limits(**limits), self.errors.append)
        self.realm = create_realm(self.agent)

    def function(self, behaviour):
        return create_builtin_function(behaviour, 1, "f", realm=self.realm)

    def run(self, generator, **kwargs):
        return self.agent.run(generator, realm=self.realm, **kwargs)

    def call(self, function, *args):
        return self.run(function.call(Undefined, list(args)))

    def is_clean(self):
        agent = self.agent
        return (
            not agent.contexts
            and agent._call_depth == 0
            and agent._run_depth == 0
            and surrounding.local.agent is None
            and not agent._interrupted
            and agent._abort is None
        )


def leaf():
    yield from ()
    return 1.0


def spin(log):
    """``try { try { for (;;) leaf() } catch { } finally { } }`` as engine code,
    with a bookkeeping ``finally`` around it.
    """

    def forever():
        while True:
            yield leaf()

    def script():
        try:
            try:
                yield forever()
            except JSThrow:
                completion = "catch"
            else:
                completion = None
            log.append("js finally")
            log.append(completion)
        finally:  # bookkeeping
            log.append("bookkeeping")

    return script()


def countdown(engine):
    def behaviour(this, args, new_target):
        n = arg(args, 0)
        if n == 0:
            return 0.0
        return (yield function.call(Undefined, [n - 1.0])) + 1.0

    function = engine.function(behaviour)
    return function


def test_values_and_calls():
    def outer():
        first = yield leaf()
        second = yield leaf()
        return first + second

    engine = Engine()
    assert engine.run(outer()) == 2.0
    assert engine.is_clean()


def test_deep_recursion():
    assert sys.getrecursionlimit() <= 10_000
    engine = Engine(call_depth=200_000)
    assert engine.call(countdown(engine), 100_000.0) == 100_000.0
    assert engine.is_clean()


def test_call_depth_is_exact():
    engine = Engine(call_depth=100)
    function = countdown(engine)
    assert engine.call(function, 99.0) == 99.0
    with pytest.raises(JSThrow):
        engine.call(function, 100.0)
    assert engine.is_clean()


def test_default_depth_range_error_is_catchable():
    engine = Engine()
    depth = 0

    def behaviour(this, args, new_target):
        nonlocal depth
        depth += 1
        yield function.call(Undefined, [])

    function = engine.function(behaviour)

    def script():
        try:
            yield function.call(Undefined, [])
        except JSThrow as thrown:
            caught = thrown.value
        else:
            caught = None
        assert caught is not None
        assert caught.prototype is engine.realm.intrinsics["%RangeError.prototype%"]
        # The stack is empty again, and execution continues.
        return (yield countdown(engine).call(Undefined, [5_000.0]))

    assert engine.run(script()) == 5_000.0
    assert depth == engine.agent.limits.call_depth == 10_000


def test_throw_crosses_frames():
    engine = Engine()
    finalized = []

    def thrower(n):
        if n == 0:
            raise JSThrow("boom")
        try:
            yield thrower(n - 1)
        finally:  # bookkeeping
            finalized.append(n)

    def script():
        try:
            yield thrower(1000)
        except JSThrow as thrown:
            return thrown

    thrown = engine.run(script())
    assert thrown.value == "boom"
    assert finalized == list(range(1, 1001))
    length = 0
    traceback = thrown.__traceback__
    while traceback is not None:
        length += 1
        traceback = traceback.tb_next
    assert length <= 2  # it does not grow with the depth


def test_python_errors_pass_through_and_close_the_stack():
    engine = Engine()
    closed = []

    def bug():
        yield leaf()
        raise ZeroDivisionError

    def script():
        try:
            yield bug()
        except JSThrow:
            closed.append("caught")
        finally:  # bookkeeping
            closed.append("finally")

    with pytest.raises(ZeroDivisionError):
        engine.run(script())
    assert closed == ["finally"]
    assert engine.is_clean()


def test_only_generators_are_yielded():
    def script():
        yield Request()

    with pytest.raises(RuntimeError, match="yielded"):
        Engine().run(script())


def test_step_budget():
    engine = Engine(steps=1000)
    log = []
    with pytest.raises(Terminated, match="budget"):
        engine.run(spin(log))
    assert log == ["bookkeeping"]
    assert engine.is_clean()
    assert engine.run(leaf()) == 1.0  # a new run has a new budget


def test_budget_counts_resumptions():
    def calls(n):
        for _ in range(n):
            yield leaf()

    # Each call is its own first resumption and one of the caller's.
    Engine(steps=9).run(calls(4))
    with pytest.raises(Terminated):
        Engine(steps=8).run(calls(4))


def test_interrupt_from_another_thread():
    engine = Engine()
    log = []
    timer = threading.Timer(0.05, engine.agent.interrupt)
    timer.start()
    try:
        with pytest.raises(Terminated, match="interrupted"):
            engine.run(spin(log))
    finally:
        timer.cancel()
    assert log == ["bookkeeping"]
    assert engine.is_clean()
    assert engine.run(leaf()) == 1.0


def test_interrupt_while_idle_stops_the_next_run_only():
    engine = Engine()
    engine.agent.interrupt()
    with pytest.raises(Terminated):
        engine.run(leaf())
    assert engine.run(leaf()) == 1.0


def test_interrupt_in_the_last_step_still_terminates():
    engine = Engine()

    def script():
        yield from ()
        engine.agent.interrupt()
        return 1.0

    with pytest.raises(Terminated):
        engine.run(script())
    assert engine.run(leaf()) == 1.0


def test_termination_closes_a_deep_stack():
    engine = Engine(call_depth=200_000, steps=30_000)
    with pytest.raises(Terminated):
        engine.call(countdown(engine), 100_000.0)
    assert engine.is_clean()


def nest(engine, levels):
    """A host function that calls itself through nested runs."""
    reached = []

    def host(this, args, new_target):
        n = len(reached)
        reached.append(n)
        if n < levels:
            engine.run(function.call(Undefined, []))
        return Undefined

    function = engine.function(host)
    return function, reached


def test_nested_runs_up_to_the_limit():
    engine = Engine()
    function, reached = nest(engine, 32)
    engine.call(function)
    assert len(reached) == 33  # the outermost run and 32 nested ones
    assert engine.is_clean()


def test_nested_runs_past_the_limit():
    engine = Engine()
    function, reached = nest(engine, 1000)
    with pytest.raises(JSThrow) as caught:
        engine.call(function)
    assert len(reached) == 33
    assert (
        caught.value.value.prototype
        is (engine.realm.intrinsics["%RangeError.prototype%"])
    )
    assert engine.is_clean()


def test_nested_runs_share_the_budget():
    engine = Engine(steps=100)

    def calls():
        for _ in range(40):
            yield leaf()

    def host(this, args, new_target):
        for _ in range(2):
            engine.run(calls())

    with pytest.raises(Terminated):
        engine.call(engine.function(host))
    assert engine.is_clean()


@pytest.mark.parametrize("again", [False, True])
def test_swallowed_termination_stays(again):
    engine = Engine(steps=500)
    log = []
    after = []

    def host(this, args, new_target):
        try:
            engine.run(spin(log))
        except BaseException:  # noqa: BLE001 - a rude host function
            after.append("swallowed")
        if again:
            try:
                engine.run(spin(log))
            except Terminated:
                after.append("stopped at entry")

    function = engine.function(host)

    def script():
        yield function.call(Undefined, [])
        after.append("script went on")

    with pytest.raises(Terminated):
        engine.run(script())
    assert "script went on" not in after
    assert log == ["bookkeeping"]  # the second spin never started
    assert after == ["swallowed", "stopped at entry"] if again else ["swallowed"]
    assert engine.is_clean()


def test_swallowed_termination_in_the_last_step():
    engine = Engine(steps=500)

    def host(this, args, new_target):
        try:
            engine.run(spin([]))
        except Terminated:
            pass
        return 1.0

    with pytest.raises(Terminated):
        engine.call(engine.function(host))


def test_swallowed_termination_before_an_uncaught_throw():
    engine = Engine(steps=500)

    def host(this, args, new_target):
        try:
            engine.run(spin([]))
        except Terminated:
            pass
        raise JSThrow("later")

    with pytest.raises(Terminated):
        engine.call(engine.function(host))
    assert engine.is_clean()


def job(engine, log, name, then=()):
    def run():
        yield leaf()
        log.append(name)
        for other in then:
            engine.agent.enqueue_job(job(engine, log, other), engine.realm)

    return run


def test_microtasks_run_in_order_with_the_ones_they_queue():
    engine = Engine()
    log = []
    engine.agent.enqueue_job(job(engine, log, "a", ("c", "d")), engine.realm)
    engine.agent.enqueue_job(job(engine, log, "b"), engine.realm)
    assert log == []
    engine.agent.perform_microtask_checkpoint()
    assert log == ["a", "b", "c", "d"]
    assert engine.is_clean()


def test_a_throwing_job_is_reported_and_the_queue_goes_on():
    engine = Engine()
    log = []

    def bad():
        yield leaf()
        engine.agent.perform_microtask_checkpoint()  # does nothing in a job
        log.append("in bad")
        raise JSThrow("oops")

    engine.agent.enqueue_job(bad, engine.realm)
    engine.agent.enqueue_job(job(engine, log, "next"), engine.realm)
    engine.agent.perform_microtask_checkpoint()
    assert log == ["in bad", "next"]
    assert [error.value for error in engine.errors] == ["oops"]


def test_endless_microtasks_are_stopped_and_dropped():
    engine = Engine(steps=1000)
    log = []

    def again():
        yield leaf()
        engine.agent.enqueue_job(again, engine.realm)

    engine.agent.enqueue_job(again, engine.realm)
    engine.agent.enqueue_job(job(engine, log, "other"), engine.realm)
    with pytest.raises(Terminated):
        engine.agent.perform_microtask_checkpoint()
    assert log == ["other"]
    engine.agent.perform_microtask_checkpoint()  # nothing left
    engine.agent.enqueue_job(job(engine, log, "new"), engine.realm)
    engine.agent.perform_microtask_checkpoint()
    assert log == ["other", "new"]
    assert engine.is_clean()


def loop(n):
    for _ in range(n):
        yield leaf()


@pytest.fixture
def every_report(monkeypatch):
    monkeypatch.setattr(progress, "_INTERVAL", 0)


def test_progress_reports(every_report):
    events = []
    Engine().run(loop(5 * REPORT_EVERY), progress=events.append, resource="x.js")
    assert [e.phase for e in events[:1] + events[-1:]] == ["start", "end"]
    assert {e.work for e in events} == {"script"}
    assert events[0].resource == "x.js"
    steps = [e.done for e in events if e.phase == "step"]
    assert len(steps) == 10  # one every REPORT_EVERY steps, of 10,000
    assert all(b - a == REPORT_EVERY for a, b in itertools.pairwise(steps))


def test_progress_is_part_of_the_outermost_run(every_report):
    events = []
    engine = Engine()

    def host(this, args, new_target):
        engine.run(loop(2 * REPORT_EVERY), progress=events.append)

    engine.run(engine.function(host).call(Undefined, []), progress=events.append)
    assert [e.phase for e in events].count("start") == 1


def cancel_at(number):
    seen = []

    def callback(event):
        seen.append(event.phase)
        if len(seen) == number:
            raise ProgressCancelled

    return callback, seen


def test_cancel_at_every_report(every_report):
    events = []
    Engine().run(loop(3 * REPORT_EVERY), progress=events.append)
    assert len(events) > 3
    for number in range(1, len(events) + 1):
        engine = Engine()
        callback, seen = cancel_at(number)
        log = []

        def script(log=log):
            try:
                yield loop(3 * REPORT_EVERY)
            finally:  # bookkeeping
                log.append("bookkeeping")

        with pytest.raises(ProgressCancelled):
            engine.run(script(), progress=callback)
        assert len(seen) == number  # nothing is sent after the cancel
        started = number > 1
        assert log == (["bookkeeping"] if started else [])
        assert engine.is_clean()
        assert engine.run(leaf()) == 1.0


def test_cancel_inside_a_nested_run_cannot_be_swallowed(every_report):
    engine = Engine()

    def host(this, args, new_target):
        try:
            engine.run(loop(3 * REPORT_EVERY))
        except BaseException:  # noqa: BLE001, S110 - a rude host function
            pass

    callback, _ = cancel_at(2)
    with pytest.raises(ProgressCancelled):
        engine.run(engine.function(host).call(Undefined, []), progress=callback)
    assert engine.is_clean()


def test_an_error_in_the_callback_is_raised_unchanged(every_report):
    engine = Engine()

    def callback(event):
        if event.phase == "step":
            raise ValueError("callback")

    def script():
        try:
            yield loop(3 * REPORT_EVERY)
        except JSThrow:
            pass

    with pytest.raises(ValueError, match="callback"):
        engine.run(script(), progress=callback)
    assert engine.is_clean()


def test_trace_hook():
    engine = Engine()
    dumps = []

    def script():
        yield leaf()

    engine.agent.trace = lambda stack: dumps.append(stack_dump(stack))
    engine.run(script())
    name = "test_trace_hook.<locals>.script"
    assert dumps == [[name], [name, "leaf"], [name]]
    engine.agent.trace = None
    engine.run(script())
    assert len(dumps) == 3


def test_a_raising_trace_hook_stops_the_run():
    engine = Engine()

    def trace(stack):
        if len(stack) > 1:
            raise KeyError("stop")

    def host(this, args, new_target):
        try:
            engine.run(loop(3))
        except KeyError:
            pass

    engine.agent.trace = trace
    with pytest.raises(KeyError):
        engine.call(engine.function(host))
    engine.agent.trace = None
    assert engine.run(leaf()) == 1.0


def test_another_agent_restores_the_surrounding_one():
    first, second = Engine(), Engine()
    seen = []

    def inner():
        yield from ()
        seen.append(surrounding.current_agent())

    def host(this, args, new_target):
        second.run(inner())
        seen.append(surrounding.current_agent())

    first.call(first.function(host))
    assert seen == [second.agent, first.agent]
    with pytest.raises(RuntimeError):
        surrounding.current_agent()


OLD_PYTHON = Path("/home/arif/.asdf/installs/python/3.11.13/bin/python")
SOURCE = Path(__file__).parents[4] / "src"
DEEP = """
import sys
sys.path.insert(0, sys.argv[1])
from fastenough.js.api.limits import Limits
from fastenough.js.api.values import Undefined
from fastenough.js.python.interpreter.agent import Agent
from fastenough.js.python.runtime.functions import create_builtin_function
from fastenough.js.python.runtime.realm import create_realm

assert sys.version_info[:2] == (3, 11)
agent = Agent(Limits(call_depth=200_000))
realm = create_realm(agent)

def behaviour(this, args, new_target):
    if args[0] == 0:
        return 0.0
    return (yield function.call(Undefined, [args[0] - 1.0])) + 1.0

function = create_builtin_function(behaviour, 1, "f", realm=realm)
print(agent.run(function.call(Undefined, [100_000.0]), realm=realm))
agent.limits = Limits(call_depth=200_000, steps=50_000)
try:
    agent.run(function.call(Undefined, [100_000.0]), realm=realm)
except BaseException as error:
    print(type(error).__name__)
"""


@pytest.mark.skipif(not os.access(OLD_PYTHON, os.X_OK), reason="needs CPython 3.11")
def test_deep_recursion_on_python_3_11():
    result = subprocess.run(
        [str(OLD_PYTHON), "-c", DEEP, str(SOURCE)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode, result.stderr) == (0, "")
    assert result.stdout.split() == ["100000.0", "Terminated"]


def test_regexp_backtracking_is_charged_to_the_run():
    """``Agent.charge`` is the regexp matcher's budget: a catastrophic pattern
    ends the run as ``Terminated``, and a JS-style catch around it never runs.
    """
    from fastenough.js.python.regexp import compile_pattern

    engine = Engine(steps=200_000)
    pattern = compile_pattern("(a+)+$", "")
    caught = []

    def body():
        try:
            pattern.exec("a" * 40 + "b", 0, budget=surrounding.local.agent)
        except JSThrow as thrown:
            caught.append(thrown)
        return Undefined
        yield  # a generator, as every engine function is

    with pytest.raises(Terminated):
        engine.run(body())
    assert not caught
    assert engine.is_clean()
    assert engine.agent._steps > 200_000
    # The agent runs again, with a fresh budget.
    assert engine.run(_value(1.0)) == 1.0


def _value(value):
    return value
    yield


# Slices


def counter(log):
    """A slice two frames deep that suspends twice and then returns."""

    def inner(first):
        sent = yield Suspend(first)
        log.append(sent)
        try:
            yield Suspend("second")
        except JSThrow as thrown:
            log.append(("caught", thrown.value))
        return "inner done"

    def body():
        return (yield inner("first"))

    return body()


def test_a_slice_is_suspended_and_resumed_in_another_run():
    engine = Engine()
    log = []
    first = engine.run(run_slice([counter(log)]))
    assert (first.value, len(first.frames)) == ("first", 2)
    assert engine.is_clean()
    second = engine.run(run_slice(first.frames, "sent"))
    assert second.value == "second"
    done = engine.run(run_slice(second.frames, error=JSThrow("boom")))
    assert done == "inner done"
    assert log == ["sent", ("caught", "boom")]
    assert engine.is_clean()


def test_a_throw_out_of_a_slice_reaches_the_resumer():
    engine = Engine()

    def body():
        yield Suspend(1.0)

    suspended = engine.run(run_slice([body()]))
    with pytest.raises(JSThrow) as caught:
        engine.run(run_slice(suspended.frames, error=JSThrow("out")))
    assert caught.value.value == "out"


def test_suspending_outside_a_slice_is_a_bug():
    def body():
        yield Suspend(None)

    with pytest.raises(RuntimeError, match="outside a slice"):
        Engine().run(body())
