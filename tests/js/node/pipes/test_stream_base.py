"""``internal/stream_base``: a non-blocking file descriptor as a Duplex."""

from __future__ import annotations

import io
import os
import select
import subprocess
import sys
import threading
import time

import pytest

from fastenough.js.node.runtime import Runtime

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX pipes")


class Runner:
    def __init__(self) -> None:
        self.out = io.StringIO()
        self.err = io.StringIO()
        self.runtime = Runtime(stdout=self.out, stderr=self.err, env={})
        self.global_ = self.runtime.realm.global_object
        self.global_.set("internal", self.runtime.internal.get("requireBuiltin"))

    def run(self, code: str) -> int:
        self.runtime.run_script(code, url="[eval]")
        return self.runtime.run_loop()


@pytest.fixture
def runner():
    made = Runner()
    yield made
    made.runtime.loop.close()


@pytest.fixture
def pipe():
    """``(read, write)``; whichever end the test leaves open is closed."""
    read, write = os.pipe()
    yield read, write
    for fd in (read, write):
        try:
            os.close(fd)
        except OSError:
            pass


_STREAM = "const { Stream } = internal('internal/stream_base');\n"


def _reader(fd: int) -> str:
    return _STREAM + f"const s = new Stream({fd}, {{ writable: false }});\n"


def _writer(fd: int) -> str:
    return _STREAM + f"const s = new Stream({fd}, {{ readable: false }});\n"


def test_chunks_arrive_in_order_and_end(runner, pipe):
    read, write = pipe
    mine = os.dup(read)

    def produce() -> None:
        for n in range(20):
            os.write(write, f"{n},".encode())
            time.sleep(0.002)
        os.write(write, b"x" * 200_000)
        os.close(write)

    thread = threading.Thread(target=produce)
    thread.start()
    runner.run(
        _reader(mine)
        + """
        let text = '', largest = 0;
        s.on('data', (c) => { largest = Math.max(largest, c.length); text += c; });
        s.on('end', () => console.log(text.replace(/x+/, (m) => m.length),
                                      s.bytesRead, largest <= 65536));
        s.on('close', () => console.log('close'));
        """
    )
    thread.join()
    digits = "".join(f"{n}," for n in range(20))
    assert runner.out.getvalue() == (
        f"{digits}200000 {len(digits) + 200_000} true\nclose\n"
    )


def test_pause_leaves_the_descriptor_unread(runner, pipe):
    read, write = pipe
    os.write(write, b"one")
    runner.global_.set(
        "more",
        runner.runtime.realm.host_function(
            lambda: float(os.write(write, b"two")), "more", 0
        ),
    )
    runner.run(
        _reader(os.dup(read))
        + """
        s.on('data', (c) => {
          console.log(String(c));
          s.pause();
          more();
        });
        """
    )
    # The program ended with the stream paused and its second chunk unread.
    assert runner.out.getvalue() == "one\n"
    assert select.select([read], [], [], 0)[0] == [read]
    assert os.read(read, 10) == b"two"


def test_resume_and_readable_start_reading_again(runner, pipe):
    read, write = pipe
    os.write(write, b"data")
    os.close(write)
    runner.run(
        _reader(os.dup(read))
        + """
        s.pause();
        setTimeout(() => {
          s.on('readable', () => {
            const chunk = s.read();
            console.log(chunk === null ? 'null' : String(chunk));
          });
        }, 5);
        """
    )
    assert runner.out.getvalue() == "data\nnull\n"


def test_a_write_waits_until_a_slow_reader_drains(runner, pipe):
    read, write = pipe
    total = 1_000_000
    received = []
    started = threading.Event()

    def consume() -> None:
        started.wait(30)
        while chunk := os.read(read, 4096):
            received.append(len(chunk))

    thread = threading.Thread(target=consume)
    thread.start()
    runner.global_.set(
        "drain", runner.runtime.realm.host_function(started.set, "drain", 0)
    )
    runner.run(
        _writer(os.dup(write))
        + f"""
        let done = false;
        const more = s.write(Buffer.alloc({total}, 97), () => {{
          done = true;
          console.log('written', s.bytesWritten);
        }});
        console.log(more, done, s.bytesWritten);
        setTimeout(() => {{ console.log('before drain', done); drain(); s.end(); }}, 10);
        s.on('finish', () => console.log('finish'));
        """
    )
    os.close(write)
    thread.join()
    assert runner.out.getvalue() == (
        f"false false {total}\nbefore drain false\nwritten {total}\nfinish\n"
    )
    assert sum(received) == total


def test_epipe_once_the_reader_is_closed(runner, pipe):
    read, write = pipe
    mine = os.dup(write)
    os.close(read)
    runner.run(
        _writer(mine)
        + """
        s.on('error', (e) => console.log(e.message, e.code, e.errno, e.syscall));
        s.write('x', (e) => console.log('callback', e.code));
        """
    )
    assert runner.out.getvalue() == "callback EPIPE\nwrite EPIPE EPIPE -32 write\n"


def test_epipe_while_a_write_is_pending(runner, pipe):
    read, write = pipe
    runner.global_.set(
        "shut",
        runner.runtime.realm.host_function(lambda: os.close(read), "shut", 0),
    )
    runner.run(
        _writer(os.dup(write))
        + """
        s.on('error', (e) => console.log(e.code));
        s.write(Buffer.alloc(1000000), (e) => console.log('callback', e.code));
        setTimeout(shut, 5);
        """
    )
    assert runner.out.getvalue() == "callback EPIPE\nEPIPE\n"


def test_destroy_answers_a_pending_write(runner, pipe):
    _, write = pipe
    runner.run(
        _writer(os.dup(write))
        + """
        s.write(Buffer.alloc(1000000), (e) => console.log(e.code));
        s.destroy();
        """
    )
    assert runner.out.getvalue() == "ERR_STREAM_DESTROYED\n"


_UNREF = """
import os
from fastenough.js.node.runtime import Runtime

read, write = os.pipe()
runtime = Runtime()
runtime.realm.global_object.set("internal", runtime.internal.get("requireBuiltin"))
runtime.run_script(
    "const { Stream } = internal('internal/stream_base');"
    f"const s = new Stream({read}, {{ writable: false }});"
    "s.on('data', () => {}); setTimeout(() => { s.unref(); console.log('unref'); }, 5);",
    url="[eval]",
)
print("status", runtime.run_loop())
"""


def test_unref_lets_the_program_end_with_the_pipe_open():
    result = subprocess.run(
        [sys.executable, "-c", _UNREF],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert (result.stdout, result.stderr) == ("unref\nstatus 0\n", "")
