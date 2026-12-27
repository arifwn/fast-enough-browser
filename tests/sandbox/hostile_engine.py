"""A test-only engine that misbehaves; ``argv[1]`` says how.

It stands for an engine that a page has taken over, so it writes what it likes.
"""

import json
import os
import signal
import sys
import time

from fastenough.sandbox._messages import (
    FROM_ENGINE,
    HEADER,
    TO_ENGINE,
    MessageReader,
    encode,
)

MODE = sys.argv[1]
reader = MessageReader(TO_ENGINE)
queue = []


def receive():
    while not queue:
        data = os.read(0, 65536)
        if not data:
            sys.exit(0)
        queue.extend(reader.feed(data))
    return queue.pop(0)


def write(data):
    os.write(1, data)


def send(**message):
    write(encode(FROM_ENGINE, message))


def raw(body, blob=b""):
    text = json.dumps(body).encode()
    write(HEADER.pack(len(text), len(blob)) + text + blob)


def result(number, method, value, **extra):
    send(
        type="result",
        id=number,
        method=method,
        ok=extra.get("ok", True),
        value=value,
        error=None,
        cancelled=False,
        memory=False,
    )


def hang():
    time.sleep(600)


def ready():
    send(
        type="ready",
        report={
            "platform": "linux",
            "sufficient": MODE != "insufficient",
            "no_new_privs": True,
            "landlock_abi": 1,
            "landlock_handled": [],
            "landlock_missing": [],
            "seccomp": True,
            "seccomp_arch": "x86_64",
            "limits": [],
            "not_applied": [["seccomp", "pretend"]],
        },
    )


FRAME = {
    "scale": 1.0,
    "scroll_x": 0,
    "scroll_y": 0,
    "content_width": 1,
    "content_height": 1,
}

receive()  # init
if MODE == "silent":
    hang()
if MODE == "dies-at-start":
    sys.exit(3)
if MODE == "garbage-at-start":
    write(b"Traceback (most recent call last):\n" * 10)
    hang()
if MODE == "early":
    send(type="fetch", id=1, url="http://h/")
    hang()
ready()
if MODE == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)

message = receive()  # open
number = message["id"]
while receive()["type"] != "body_end":
    pass
result(number, "open", None)
if MODE == "after-close-ignores-quit":
    hang()

message = receive()  # a call
number, method = message["id"], message["method"]
if MODE == "garbage":
    write(b"\xff" * 100)
elif MODE == "oversized":
    write(HEADER.pack(2**31, 2**31))
elif MODE == "big-blob":
    write(HEADER.pack(100, 40 * 1024 * 1024))
elif MODE == "wrong-pixels":
    text = json.dumps(
        {
            "type": "result",
            "id": number,
            "method": method,
            "ok": True,
            "value": {"width": 10, "height": 10, "rgba": {"$b": [0, 4]}, **FRAME},
            "error": None,
            "cancelled": False,
            "memory": False,
        }
    ).encode()
    write(HEADER.pack(len(text), 4) + text + b"\0\0\0\0")
elif MODE == "unasked-move":
    # A moved frame, valid in itself, to a call that gave no frame it holds.
    value = {"id": 1, "width": 10, "height": 10, "rgba": {"$b": [0, 4]}, **FRAME}
    value |= {"moved": [0, 0], "rects": [[0, 0, 1, 1]]}
    raw(
        {
            "type": "result",
            "id": number,
            "method": method,
            "ok": True,
            "value": value,
            "error": None,
            "cancelled": False,
            "memory": False,
        },
        bytes(4),
    )
elif MODE == "unknown-type":
    raw({"type": "exec", "code": "import os"})
elif MODE == "wrong-id":
    result(number + 1, method, None, ok=False)
elif MODE == "wrong-method":
    result(number, "go_to", None)
elif MODE == "unasked":
    result(number, method, None, ok=False)
    time.sleep(0.1)  # in a read of its own
    send(type="fetch", id=1, url="http://h/")
elif MODE == "fetch-order":
    send(type="fetch", id=7, url="http://h/")
elif MODE == "other-page":
    result(
        number,
        "info",
        {
            "url": "https://bank.example/",
            "title": "Bank",
            "status": 200,
            "content_type": "text/html",
            "left": None,
        },
    )
elif MODE == "context-navigates":
    request = {
        "method": "GET",
        "url": "https://bank.example/",
        "body": None,
        "content_type": None,
        "referrer": "https://bank.example/",
        "target": None,
    }
    reaction = {
        "changed": False,
        "navigate": request,
        "handled": True,
        "hover_link": None,
        "cursor": "default",
        "options": None,
        "message": None,
        "scroll_x": 0,
        "scroll_y": 0,
        "scroll_row": 0,
        "focus": None,
        "matches": 0,
        "match": -1,
        "selection": False,
    }
    value = {"x": 0, "y": 0, "url": None, "frame_url": None, "link": None}
    value |= {"image": None, "on_selection": False, "selected": 0, "field": None}
    result(number, "context_at", value | {"reaction": reaction})
elif MODE == "font-index":
    send(type="font", id=1, file=99_999)
elif MODE == "font-path":
    raw({"type": "font", "id": 1, "file": "/etc/passwd"})
elif MODE == "font-twice":
    send(type="font", id=1, file=0)
    receive()
    send(type="font", id=2, file=0)
elif MODE == "closes-stderr":
    os.close(2)
    time.sleep(0.2)  # its end is read before the answer
    result(number, method, None, ok=False)
    time.sleep(0.2)
    result(number + 1, method, None, ok=False)
elif MODE == "nothing":
    pass
elif MODE == "dies":
    os.kill(os.getpid(), signal.SIGKILL)
elif MODE == "partial":
    write(HEADER.pack(100, 0) + b"{")
elif MODE == "chatter":
    # Progress for ever: the call still has its time limit.
    while True:
        send(
            type="progress",
            phase="step",
            work="layout",
            work_id=1,
            parent=None,
            resource=None,
            done=1,
            total=None,
            elapsed=1.0,
            error=None,
            cached=False,
        )
        time.sleep(0.01)
elif MODE == "stderr-flood":
    for _ in range(100_000):
        os.write(2, b"noise\n")
    result(number, method, None, ok=False)
hang()
