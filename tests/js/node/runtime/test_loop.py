"""The event loop. The expected orders are Node 26.15.0's."""

from __future__ import annotations

import textwrap

import pytest

from fastenough.js.node.runtime import ProcessExit


class Clock:
    """Time that only passes when the loop sleeps."""

    def __init__(self):
        self.now = 1000.0
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, milliseconds):
        self.slept.append(milliseconds)
        self.now += milliseconds


def start(node):
    program = node()
    clock = program.runtime.loop.clock = Clock()
    program.runtime.loop.sleep = clock.sleep
    return program, clock


def lines(node, code):
    program, _ = start(node)
    program.run(textwrap.dedent(code))
    return program.out.getvalue().splitlines()


def test_next_ticks_then_promises_then_timers_then_immediates(node):
    assert lines(
        node,
        """
        setTimeout(() => {
          console.log('timeout');
          Promise.resolve().then(() => console.log('promise in timeout'));
          process.nextTick(() => console.log('tick in timeout'));
        }, 0);
        setImmediate(() => {
          console.log('immediate');
          setImmediate(() => console.log('next immediate'));
          process.nextTick(() => console.log('tick in immediate'));
        });
        setImmediate(() => console.log('second immediate'));
        process.nextTick(() => {
          console.log('tick');
          process.nextTick(() => console.log('tick from tick'));
        });
        Promise.resolve().then(() => {
          console.log('promise');
          process.nextTick(() => console.log('tick from promise'));
        }).then(() => console.log('then'));
        queueMicrotask(() => console.log('microtask'));
        console.log('main');
        """,
    ) == [
        "main",
        "tick",
        "tick from tick",
        "promise",
        "microtask",
        "then",
        "tick from promise",
        # The fake clock stands still, so the timer of 1 ms is not due yet.
        "immediate",
        "tick in immediate",
        "second immediate",
        "next immediate",
        "timeout",
        "tick in timeout",
        "promise in timeout",
    ]


def test_timers_run_in_order_of_their_time(node):
    program, clock = start(node)
    program.run(
        "for (const [name, after] of [['c', 30], ['a', 10], ['b', 10]])"
        " setTimeout(() => console.log(name), after)"
    )
    assert program.out.getvalue() == "a\nb\nc\n"
    assert clock.now == 1030


def test_set_interval_until_cleared(node):
    program, clock = start(node)
    program.run(
        "let n = 0; const t = setInterval(() => { if (++n === 50) {"
        " clearInterval(t); console.log(n) } }, 20)"
    )
    assert program.out.getvalue() == "50\n"
    assert clock.now == 1000 + 50 * 20


def test_an_unrefed_timer_does_not_keep_the_loop(node):
    assert lines(
        node,
        """
            const timer = setTimeout(() => console.log('no'), 1000);
            timer.unref();
            console.log(timer.hasRef(), timer.refresh() === timer);
            setImmediate(() => console.log('no either')).unref();
            """,
    ) == ["false true"]


def test_clear_by_number_and_arguments(node):
    assert lines(
        node,
        """
            const a = setTimeout(() => console.log('cleared'), 5);
            clearTimeout(+a);
            clearImmediate(setImmediate(() => console.log('cleared')));
            clearTimeout(undefined);
            setTimeout((x, y) => console.log(x, y), 1, 'two', 'args');
            const b = setTimeout(() => {}, 5);
            console.log(typeof b.ref, b.constructor.name, b.close() === b);
            """,
    ) == ["function Timeout true", "two args"]


@pytest.mark.parametrize(
    ("after", "name"),
    [
        ("-1", "TimeoutNegativeWarning: -1 is a negative number."),
        (
            "2 ** 31",
            (
                "TimeoutOverflowWarning: 2147483648 does not fit into a 32-bit "
                "signed integer."
            ),
        ),
        ("'abc'", "TimeoutNaNWarning: NaN is not a number."),
    ],
)
def test_a_bad_delay_becomes_one(node, after, name):
    program, clock = start(node)
    program.run(f"setTimeout(() => console.log('ran'), {after})")
    assert program.out.getvalue() == "ran\n"
    assert f"{name}\nTimeout duration was set to 1." in program.err.getvalue()
    assert clock.now == 1001


@pytest.mark.slow
def test_a_long_chain_of_next_ticks(node):
    assert lines(
        node,
        """
        let n = 0;
        function again() {
          if (++n < 100000) process.nextTick(again);
          else console.log(n);
        }
        process.nextTick(again);
        """,
    ) == ["100000"]


def test_timers_promises(node):
    assert lines(
        node,
        """
        const { setTimeout: sleep, setImmediate: soon, setInterval: every } =
          require('timers/promises');
        console.log(require('timers').setTimeout === setTimeout);
        (async () => {
          console.log(await sleep(4, 'slept'), await soon('soon'));
          let k = 0;
          for await (const value of every(1, 'every')) {
            console.log(value);
            if (++k === 2) break;
          }
          // js.node has no AbortController yet: a signal made by hand.
          let listener;
          const signal = {
            aborted: false,
            addEventListener: (type, call) => { listener = call; },
            removeEventListener: () => {},
          };
          const waiting = sleep(1000, 1, { signal });
          signal.aborted = true;
          listener();
          await waiting.catch((e) => console.log(e.name, e.code, e.message));
        })();
        """,
    ) == [
        "true",
        "slept soon",
        "every",
        "every",
        "AbortError ABORT_ERR The operation was aborted",
    ]


def test_promisify_uses_the_timers_promises(node):
    assert lines(
        node,
        """
        const { promisify } = require('util');
        promisify(setTimeout)(3, 'x').then(console.log);
        """,
    ) == ["x"]


def test_an_exception_in_a_timer_with_a_listener(node):
    assert lines(
        node,
        """
        process.on('uncaughtException', (e, origin) =>
          console.log(e.message, origin));
        let n = 0;
        const t = setInterval(() => {
          if (++n === 3) clearInterval(t);
          throw new Error(`boom ${n}`);
        }, 2);
        """,
    ) == [f"boom {n} uncaughtException" for n in (1, 2, 3)]


def test_an_exception_without_a_listener_ends_the_program(node):
    program, _ = start(node)
    with pytest.raises(ProcessExit) as error:
        program.run(
            "process.on('exit', (code) => console.log('exit', code));\n"
            "setTimeout(() => { throw new Error('boom') });\n"
            "setTimeout(() => console.log('not run'), 5)"
        )
    assert error.value.code == 1
    assert program.out.getvalue() == "exit 1\n"
    text = program.err.getvalue()
    assert text.startswith("[eval]:") is False
    assert "Error: boom\n    at " in text
    assert text.endswith("\n\nNode.js v26.15.0\n")


def test_before_exit_may_add_work(node):
    assert lines(
        node,
        """
        let n = 0;
        process.on('beforeExit', (code) => {
          console.log('before', n, code);
          if (n++ < 2) setTimeout(() => console.log('again'), 1);
        });
        process.on('exit', () => console.log('exit'));
        """,
    ) == ["before 0 0", "again", "before 1 0", "again", "before 2 0", "exit"]


def test_unhandled_rejections(node):
    assert lines(
        node,
        """
        process.on('unhandledRejection', (reason, promise) =>
          console.log('unhandled', reason, promise instanceof Promise));
        const late = Promise.reject(1);
        process.nextTick(() => late.catch(() => console.log('caught')));
        Promise.reject(2);
        """,
    ) == ["caught", "unhandled 2 true"]


def test_an_interval_counts_from_the_start_of_its_callback(node):
    program, clock = start(node)
    program.runtime.realm.global_object.set(
        "busy", program.runtime.realm.host_function(lambda: clock.sleep(15), "busy", 0)
    )
    program.run(
        "let n = 0; const t = setInterval(() => {"
        " busy(); if (++n === 5) clearInterval(t) }, 20)"
    )
    assert clock.now == 1000 + 5 * 20 + 15


def test_replaced_intrinsics(node):
    assert lines(
        node,
        """
        const { setTimeout: sleep } = require('timers/promises');
        process.nextTick(() => {});
        clearTimeout(setTimeout(() => {}));
        console.log('start');  // console takes its intrinsics when loaded
        Array.prototype.push = Map.prototype.get = Map.prototype.delete = () => {
          throw new Error('replaced');
        };
        globalThis.Promise = globalThis.Error = globalThis.String = 5;
        process.nextTick(() => console.log('tick'));
        const timer = setTimeout(() => console.log('cleared'), 1);
        clearTimeout(+timer);
        sleep(2, 'slept').then((value) => console.log(value));
        """,
    ) == ["start", "tick", "slept"]
