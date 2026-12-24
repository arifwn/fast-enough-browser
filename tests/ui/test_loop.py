"""The browser process event loop, with real pipes, timers, threads and signals."""

import os
import signal
import socket
import threading

import pytest

from fastenough.ui.loop import EventLoop


@pytest.fixture
def loop():
    with EventLoop() as loop:
        # No test may hang: a guard timer stops the loop.
        loop.call_later(5, loop.stop)
        yield loop


@pytest.fixture
def pair():
    a, b = socket.socketpair()
    yield a, b
    a.close()
    b.close()


def test_reader_and_writer(loop, pair):
    a, b = pair
    got = []

    def read():
        got.append(a.recv(100))
        loop.stop()

    def write():
        b.send(b"hi")
        loop.remove_writer(b.fileno())

    loop.add_reader(a.fileno(), read)
    loop.add_writer(b.fileno(), write)
    loop.run()
    assert got == [b"hi"]
    assert loop.remove_reader(a.fileno())
    assert not loop.remove_reader(a.fileno())


@pytest.mark.skipif(os.name != "posix", reason="select on pipes needs POSIX")
def test_reads_a_pipe(loop):
    read_fd, write_fd = os.pipe()
    try:
        got = []
        loop.add_reader(read_fd, lambda: (got.append(os.read(read_fd, 9)), loop.stop()))
        os.write(write_fd, b"x")
        loop.run()
        loop.remove_reader(read_fd)
        assert got == [b"x"]
    finally:
        os.close(read_fd)
        os.close(write_fd)


def test_reader_removed_by_an_earlier_callback_does_not_run(loop, pair):
    a, b = pair
    ran = []

    def first(me, other):
        ran.append(me)
        loop.remove_reader(other.fileno())
        loop.remove_reader(me.fileno())
        loop.call_later(0.01, loop.stop)

    loop.add_reader(a.fileno(), first, a, b)
    loop.add_reader(b.fileno(), first, b, a)
    a.send(b"1")
    b.send(b"1")
    loop.run()
    assert len(ran) == 1


def test_timers_run_in_order_and_cancel(loop):
    ran = []
    loop.call_later(0.03, ran.append, "late")
    loop.call_later(0.01, ran.append, "early")
    cancelled = loop.call_later(0.02, ran.append, "never")
    cancelled.cancel()
    cancelled.cancel()
    loop.call_later(0.05, loop.stop)
    loop.run()
    assert ran == ["early", "late"]


def test_repeating_timer(loop):
    ticks = []

    def tick():
        ticks.append(loop.time())
        if len(ticks) == 3:
            timer.cancel()
            loop.call_later(0.03, loop.stop)

    timer = loop.call_every(0.005, tick)
    loop.run()
    assert len(ticks) == 3
    with pytest.raises(ValueError, match="positive"):
        loop.call_every(0, tick)


def test_cancelled_timers_do_not_pile_up(loop):
    for _ in range(10_000):
        loop.call_later(100, loop.stop).cancel()
    assert len(loop._timers) < 200


def test_call_soon_does_not_starve_timers(loop):
    count = []

    def again():
        count.append(1)
        loop.call_soon(again)

    loop.call_soon(again)
    loop.call_later(0.02, loop.stop)
    loop.run()
    assert count


def test_call_soon_threadsafe_wakes_the_loop():
    with EventLoop() as loop:
        got = []

        def post(value):
            got.append((value, threading.current_thread()))
            loop.stop()

        thread = threading.Timer(0.02, loop.call_soon_threadsafe, (post, 7))
        thread.start()
        loop.run()  # no timers: only the wake-up can end the select
        thread.join()
        assert got == [(7, threading.main_thread())]
    assert loop.call_soon_threadsafe(post, 8).cancelled
    loop.stop()
    loop.close()


def test_stop_from_another_thread():
    with EventLoop() as loop:
        thread = threading.Timer(0.02, loop.stop)
        thread.start()
        loop.run()
        thread.join()


def test_exception_is_logged_and_the_loop_goes_on(loop, caplog):
    ran = []
    loop.call_soon(lambda: 1 / 0)
    loop.call_soon(ran.append, 1)
    loop.call_soon(loop.stop)
    loop.run()
    assert ran == [1]
    assert "ZeroDivisionError" in caplog.text


@pytest.mark.skipif(not hasattr(signal, "SIGWINCH"), reason="POSIX signals")
def test_signals_become_callbacks():
    before = {s: signal.getsignal(s) for s in (signal.SIGWINCH, signal.SIGINT)}
    with EventLoop() as loop:
        got = []

        def arrived(name):
            got.append(name)
            if len(got) == 2:
                loop.stop()

        loop.add_signal(signal.SIGWINCH, arrived, "winch")
        loop.add_signal(signal.SIGINT, arrived, "int")
        loop.call_later(0.01, signal.raise_signal, signal.SIGWINCH)
        loop.call_later(0.02, signal.raise_signal, signal.SIGINT)
        guard = loop.call_later(5, loop.stop)
        loop.run()
        guard.cancel()
        assert got == ["winch", "int"]
    assert {s: signal.getsignal(s) for s in before} == before
    assert signal.set_wakeup_fd(-1) == -1


def test_closed_loop_does_not_run():
    loop = EventLoop()
    loop.close()
    with pytest.raises(RuntimeError):
        loop.run()
