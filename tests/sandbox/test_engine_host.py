"""The engine host, spoken to with bare messages."""

import subprocess
import sys

import pytest

from fastenough.sandbox._client import _engine_command
from fastenough.sandbox._messages import (
    FROM_ENGINE,
    TO_ENGINE,
    MessageReader,
    encode,
)

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(sys.platform != "linux", reason="the engine host needs poll"),
]


class Engine:
    def __init__(self):
        self.process = subprocess.Popen(
            _engine_command(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={},
            cwd="/",
        )
        self.reader = MessageReader(FROM_ENGINE)
        self.queue = []

    def send(self, **message):
        self.process.stdin.write(encode(TO_ENGINE, message))
        self.process.stdin.flush()

    def receive(self):
        while not self.queue:
            data = self.process.stdout.read1(65536)
            assert data, "the engine ended"
            self.queue.extend(self.reader.feed(data))
        return self.queue.pop(0)

    def result(self):
        while True:
            message = self.receive()
            if message["type"] != "progress":
                return message


@pytest.fixture
def engine():
    engine = Engine()
    try:
        yield engine
    finally:
        engine.process.kill()
        engine.process.wait()
        # Not communicate(): before 3.14 it flushes stdin, which raises
        # when a test has closed it, and the pipes then stay open.
        for pipe in (
            engine.process.stdin,
            engine.process.stdout,
            engine.process.stderr,
        ):
            pipe.close()


def test_a_page_in_a_locked_process(engine):
    engine.send(type="init", fonts=None, memory_limit=2**31)
    report = engine.receive()["report"]
    if not report["sufficient"]:
        pytest.skip("no sufficient lock here")
    engine.send(
        type="open",
        id=1,
        url="http://h/",
        status=200,
        headers=[["Content-Type", "text/html"]],
        width=800.0,
        height=600.0,
        color_scheme="light",
    )
    engine.send(type="body", data=b"<link rel=stylesheet href=a.css><p>he")
    engine.send(type="body", data=b"llo")
    engine.send(type="body_end")
    opened = engine.result()
    assert opened["ok"], opened
    engine.send(type="call", id=2, method="frame_cells", args={"columns": 20})
    fetch = engine.result()
    assert (fetch["type"], fetch["url"]) == ("fetch", "http://h/a.css")
    engine.send(
        type="response",
        id=fetch["id"],
        kind="bytes",
        data=b"p::after { content: ' world' }",
        content_type=None,
        error=None,
    )
    frame = engine.result()["value"]
    text = "".join(c[0] for row in frame["rows"] for c in row)
    assert "hello world" in text
    engine.send(type="quit")
    assert engine.process.wait(10) == 0


def test_cancel_ends_the_call_and_not_the_engine(engine):
    engine.send(type="init", fonts=None, memory_limit=None)
    engine.receive()
    engine.send(
        type="open",
        id=1,
        url="http://h/",
        status=200,
        headers=[],
        width=800.0,
        height=600.0,
        color_scheme="light",
    )
    engine.send(type="body", data=b"<p>x</p>" * 20000)
    engine.send(type="body_end")
    assert engine.result()["ok"]
    engine.send(type="call", id=2, method="frame_cells", args={"columns": 20})
    assert engine.receive()["type"] == "progress"
    engine.send(type="cancel", id=2)
    answer = engine.result()
    assert (answer["ok"], answer["cancelled"]) == (False, True)
    engine.send(type="call", id=3, method="info", args={})
    assert engine.result()["value"]["url"] == "http://h/"


def test_the_end_of_input_ends_the_engine(engine):
    engine.process.stdin.close()
    assert engine.process.wait(30) == 0
