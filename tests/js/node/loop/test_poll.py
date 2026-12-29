"""Tests for the event loop's poll phase, I/O registry, and completion queue."""

from __future__ import annotations

import json
import os
import selectors
import threading
import time
from pathlib import Path

import pytest

from fastenough.js.node.runtime import ProcessExit

ORACLE = json.loads(
    (Path(__file__).parent / "data" / "poll_order.json").read_text(encoding="utf-8")
)


def test_loop_exits_immediately_when_nothing_is_pending(make_runner):
    runner = make_runner()
    code = runner.run("console.log('empty');")
    assert code == 0
    assert runner.out.getvalue() == "empty\n"


def test_pipe_io_from_thread_triggers_js_callback(make_runner):
    runner = make_runner()
    rt = runner.runtime
    r_fd, w_fd = os.pipe()
    os.set_blocking(r_fd, False)
    received: list[str] = []

    def register_pipe(cb):
        handle = None

        def on_read(events: int) -> None:
            assert events & selectors.EVENT_READ
            chunks = []
            while True:
                try:
                    data = os.read(r_fd, 1024)
                except BlockingIOError:
                    break
                if not data:
                    break
                chunks.append(data)
            text = b"".join(chunks).decode("utf-8")
            received.append(text)
            handle.close()
            os.close(r_fd)
            rt.realm.call(cb, None, text)

        handle = rt.loop.add_io(r_fd, selectors.EVENT_READ, on_read)

    rt.realm.global_object.set(
        "watchPipe", rt.realm.host_function(register_pipe, "watchPipe", 1)
    )

    def writer() -> None:
        time.sleep(0.02)
        os.write(w_fd, b"hello from pipe")
        os.close(w_fd)

    t = threading.Thread(target=writer, daemon=True)
    t.start()
    try:
        rc = runner.run(
            """
            const safety = setTimeout(() => {
              throw new Error('pipe timed out');
            }, 5000);
            watchPipe((msg) => {
              clearTimeout(safety);
              console.log('got:', msg);
            });
            """
        )
    finally:
        t.join(timeout=2.0)

    assert rc == 0
    assert received == ["hello from pipe"]
    assert runner.out.getvalue() == "got: hello from pipe\n"


def test_job_completion_wakes_loop_before_long_timer(make_runner):
    runner = make_runner()
    rt = runner.runtime
    started = time.monotonic()

    def start_work(cb):
        job = None

        def on_done(result, error) -> None:
            assert error is None
            rt.realm.call(cb, None, result)

        job = rt.loop.start_job(on_done)

        def worker() -> None:
            time.sleep(0.02)
            job.complete("worker-ok")

        threading.Thread(target=worker, daemon=True).start()

    rt.realm.global_object.set(
        "startWork", rt.realm.host_function(start_work, "startWork", 1)
    )

    rc = runner.run(
        """
        const longTimer = setTimeout(() => {
          console.log('long timer should not fire');
        }, 5000);
        startWork((val) => {
          clearTimeout(longTimer);
          console.log('done:', val);
        });
        """
    )
    elapsed = time.monotonic() - started
    assert rc == 0
    assert runner.out.getvalue() == "done: worker-ok\n"
    assert elapsed < 2.0


def test_job_finishing_while_timers_are_due(make_runner):
    runner = make_runner()
    rt = runner.runtime
    release = threading.Event()

    def start_slow_and_fast(slow_cb, fast_cb):
        slow_job = rt.loop.start_job(lambda res, err: rt.realm.call(slow_cb, None, res))
        fast_job = rt.loop.start_job(lambda res, err: rt.realm.call(fast_cb, None, res))
        # Fast job completes before the loop waits while a 1 ms timer is due.
        fast_job.complete("fast")

        def slow_worker() -> None:
            release.wait(timeout=2.0)
            slow_job.complete("slow")

        threading.Thread(target=slow_worker, daemon=True).start()

    rt.realm.global_object.set(
        "startJobs", rt.realm.host_function(start_slow_and_fast, "startJobs", 2)
    )

    def release_slow() -> None:
        release.set()

    rt.realm.global_object.set(
        "releaseSlow", rt.realm.host_function(release_slow, "releaseSlow", 0)
    )
    rc = runner.run(
        """
        const seen = [];
        setTimeout(() => {
          seen.push('timer');
          releaseSlow();
        }, 10);
        startJobs(
          (val) => {
            seen.push(val);
            console.log(seen.join(','));
          },
          (val) => seen.push(val)
        );
        """
    )
    assert rc == 0
    lines = runner.out.getvalue().splitlines()
    assert len(lines) == 1
    parts = lines[0].split(",")
    assert parts == ["fast", "timer", "slow"]


def test_io_handle_unref_and_ref(make_runner):
    # Unref'd I/O handle does not keep the loop alive.
    runner1 = make_runner()
    r_fd, w_fd = os.pipe()
    os.set_blocking(r_fd, False)
    try:
        handle = runner1.runtime.loop.add_io(
            r_fd, selectors.EVENT_READ, lambda _events: None, ref=False
        )
        assert handle.has_ref() is False
        rc = runner1.run("console.log('exited');")
        assert rc == 0
        assert runner1.out.getvalue() == "exited\n"
        handle.close()
    finally:
        os.close(r_fd)
        os.close(w_fd)

    # Calling .ref() keeps it alive, then .unref() lets it exit.
    runner2 = make_runner()
    r_fd2, w_fd2 = os.pipe()
    os.set_blocking(r_fd2, False)
    try:
        handle2 = runner2.runtime.loop.add_io(
            r_fd2, selectors.EVENT_READ, lambda _events: None, ref=False
        )
        handle2.ref()
        assert handle2.has_ref() is True

        def drop_ref() -> None:
            handle2.unref()

        runner2.runtime.realm.global_object.set(
            "dropRef",
            runner2.runtime.realm.host_function(drop_ref, "dropRef", 0),
        )
        rc = runner2.run(
            """
            setTimeout(() => {
              console.log('timer ran while handle refd');
              dropRef();
            }, 15);
            """
        )
        assert rc == 0
        assert runner2.out.getvalue() == "timer ran while handle refd\n"
        handle2.close()
    finally:
        os.close(r_fd2)
        os.close(w_fd2)


def test_job_handle_unref_and_still_delivers_when_alive(make_runner):
    # Unref'd job alone does not block loop exit.
    runner1 = make_runner()
    release = threading.Event()
    job1 = runner1.runtime.loop.start_job(lambda _res, _err: None, ref=False)
    assert job1.has_ref() is False

    def worker1() -> None:
        release.wait(timeout=2.0)
        job1.complete("never-seen")

    t1 = threading.Thread(target=worker1, daemon=True)
    t1.start()
    try:
        rc = runner1.run("console.log('done');")
        assert rc == 0
        assert runner1.out.getvalue() == "done\n"
    finally:
        release.set()
        t1.join(timeout=2.0)

    # Unref'd job still delivers its callback if another ref'd handle keeps loop alive.
    runner2 = make_runner()
    rt2 = runner2.runtime

    def spawn_unref_job(cb):
        job = rt2.loop.start_job(
            lambda res, _err: rt2.realm.call(cb, None, res), ref=False
        )

        def worker() -> None:
            time.sleep(0.01)
            job.complete("unref-delivered")

        threading.Thread(target=worker, daemon=True).start()

    rt2.realm.global_object.set(
        "spawnUnref", rt2.realm.host_function(spawn_unref_job, "spawnUnref", 1)
    )
    rc = runner2.run(
        """
        const keeper = setTimeout(() => console.log('keeper'), 200);
        spawnUnref((res) => {
          console.log(res);
          clearTimeout(keeper);
        });
        """
    )
    assert rc == 0
    assert runner2.out.getvalue() == "unref-delivered\n"


def test_zero_timeout_poll_when_immediates_are_queued(make_runner):
    # Case 1: Immediate queued with an unready pipe and a long timer does NOT block.
    runner1 = make_runner()
    r_fd1, w_fd1 = os.pipe()
    os.set_blocking(r_fd1, False)
    try:
        handle1 = runner1.runtime.loop.add_io(
            r_fd1, selectors.EVENT_READ, lambda _events: None
        )
        runner1.runtime.realm.global_object.set(
            "closePipe",
            runner1.runtime.realm.host_function(
                lambda: handle1.close(), "closePipe", 0
            ),
        )
        started = time.monotonic()
        rc = runner1.run(
            """
            const longTimer = setTimeout(() => console.log('late'), 5000);
            setImmediate(() => {
              console.log('immediate-fast');
              clearTimeout(longTimer);
              closePipe();
            });
            """
        )
        assert rc == 0
        assert runner1.out.getvalue() == "immediate-fast\n"
        assert time.monotonic() - started < 2.0
    finally:
        os.close(r_fd1)
        os.close(w_fd1)

    # Case 2: Pipe is ALREADY readable when immediate is queued: 0-timeout poll
    # dispatches the ready pipe in poll BEFORE the check (setImmediate) phase.
    runner2 = make_runner()
    rt2 = runner2.runtime
    r_fd2, w_fd2 = os.pipe()
    os.set_blocking(r_fd2, False)
    os.write(w_fd2, b"ready")
    os.close(w_fd2)
    try:
        handle2 = None

        def setup_ready_pipe(cb):
            nonlocal handle2

            def on_read(_events: int) -> None:
                os.read(r_fd2, 64)
                handle2.close()
                os.close(r_fd2)
                rt2.realm.call(cb, None)

            handle2 = rt2.loop.add_io(r_fd2, selectors.EVENT_READ, on_read)

        rt2.realm.global_object.set(
            "watchReady", rt2.realm.host_function(setup_ready_pipe, "watchReady", 1)
        )
        rc = runner2.run(
            """
            const order = [];
            watchReady(() => order.push('poll-io'));
            setImmediate(() => {
              order.push('immediate');
              console.log(order.join(','));
            });
            """
        )
        assert rc == 0
        assert runner2.out.getvalue() == "poll-io,immediate\n"
    except Exception:
        try:
            os.close(r_fd2)
        except OSError:
            pass
        raise


@pytest.mark.parametrize(
    "case_name",
    ["immediateBeforeTimerInIo", "nextTickAndMicrotaskInIo", "nestedImmediateInIo"],
)
def test_node_poll_order_guarantees(make_runner, case_name):
    runner = make_runner()
    rt = runner.runtime

    def run_io(cb):
        job = rt.loop.start_job(lambda _res, _err: rt.realm.call(cb, None))
        threading.Thread(target=lambda: job.complete(None), daemon=True).start()

    rt.realm.global_object.set("runIO", rt.realm.host_function(run_io, "runIO", 1))

    cases = {
        "immediateBeforeTimerInIo": """
            const log = [];
            runIO(() => {
              log.push('io');
              setTimeout(() => {
                log.push('timeout');
                console.log(JSON.stringify(log));
              }, 0);
              setImmediate(() => {
                log.push('immediate');
              });
            });
        """,
        "nextTickAndMicrotaskInIo": """
            const log = [];
            runIO(() => {
              log.push('io');
              Promise.resolve().then(() => {
                log.push('micro1');
                process.nextTick(() => log.push('tickFromMicro'));
              }).then(() => log.push('micro2'));
              process.nextTick(() => {
                log.push('tick1');
                process.nextTick(() => log.push('tick2'));
              });
              setImmediate(() => {
                log.push('immediate');
                process.nextTick(() => log.push('tickInImmediate'));
              });
              setTimeout(() => {
                log.push('timeout');
                console.log(JSON.stringify(log));
              }, 0);
            });
        """,
        "nestedImmediateInIo": """
            const log = [];
            runIO(() => {
              log.push('io');
              setImmediate(() => {
                log.push('imm1');
                process.nextTick(() => log.push('tickInImm1'));
                setImmediate(() => {
                  log.push('imm2');
                  console.log(JSON.stringify(log));
                });
              });
            });
        """,
    }
    rc = runner.run(cases[case_name])
    assert rc == 0
    assert json.loads(runner.out.getvalue()) == ORACLE[case_name]


def test_next_tick_and_microtasks_between_poll_callbacks(make_runner):
    runner = make_runner()
    rt = runner.runtime

    def enqueue_two(cb1, cb2):
        job1 = rt.loop.start_job(lambda _r, _e: rt.realm.call(cb1, None))
        job2 = rt.loop.start_job(lambda _r, _e: rt.realm.call(cb2, None))
        job1.complete(None)
        job2.complete(None)

    rt.realm.global_object.set(
        "enqueueTwo", rt.realm.host_function(enqueue_two, "enqueueTwo", 2)
    )
    rc = runner.run(
        """
        const log = [];
        enqueueTwo(
          () => {
            log.push('cb1');
            process.nextTick(() => log.push('cb1-tick'));
            Promise.resolve().then(() => log.push('cb1-micro'));
          },
          () => {
            log.push('cb2');
            process.nextTick(() => log.push('cb2-tick'));
            Promise.resolve().then(() => log.push('cb2-micro'));
            setImmediate(() => console.log(JSON.stringify(log)));
          }
        );
        """
    )
    assert rc == 0
    assert json.loads(runner.out.getvalue()) == [
        "cb1",
        "cb1-tick",
        "cb1-micro",
        "cb2",
        "cb2-tick",
        "cb2-micro",
    ]


def test_uncaught_error_in_io_callback_exits_or_hits_listener(make_runner):
    runner1 = make_runner()
    rt1 = runner1.runtime
    rt1.realm.global_object.set(
        "failInPoll",
        rt1.realm.host_function(
            lambda cb: rt1.loop.start_job(
                lambda _r, _e: rt1.realm.call(cb, None)
            ).complete(None),
            "failInPoll",
            1,
        ),
    )
    with pytest.raises(ProcessExit) as exc:
        runner1.run("failInPoll(() => { throw new Error('poll boom'); });")
    assert exc.value.code == 1
    assert "Error: poll boom" in runner1.err.getvalue()

    runner2 = make_runner()
    rt2 = runner2.runtime
    rt2.realm.global_object.set(
        "failInPoll",
        rt2.realm.host_function(
            lambda cb: rt2.loop.start_job(
                lambda _r, _e: rt2.realm.call(cb, None)
            ).complete(None),
            "failInPoll",
            1,
        ),
    )
    rc = runner2.run(
        """
        process.on('uncaughtException', (e) => console.log('caught:', e.message));
        failInPoll(() => { throw new Error('handled boom'); });
        """
    )
    assert rc == 0
    assert runner2.out.getvalue() == "caught: handled boom\n"
