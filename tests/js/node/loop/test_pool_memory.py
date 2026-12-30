"""A runtime whose worker pool has been used is freed when it is dropped."""

from __future__ import annotations

import gc
import threading
import time
import weakref

import pytest

from fastenough.js.node import Runtime


@pytest.mark.parametrize(
    "source",
    [
        "require('fs').stat('.', () => {})",
        "require('dns').lookup('localhost', () => {})",
        "require('zlib').deflate('text', () => {})",
    ],
    ids=["fs", "dns", "zlib"],
)
def test_an_idle_worker_does_not_keep_the_runtime(source: str) -> None:
    before = set(threading.enumerate())
    runtime = Runtime(env={})
    runtime.run_script(source, url="[eval]")
    assert runtime.run_loop() == 0
    workers = [t for t in threading.enumerate() if t not in before]
    assert workers
    freed = weakref.ref(runtime)
    del runtime
    # A worker may still be returning from its last job.
    deadline = time.monotonic() + 5
    while freed() is not None and time.monotonic() < deadline:
        gc.collect()
        time.sleep(0.01)
    assert freed() is None
    for worker in workers:
        worker.join(5)
        assert not worker.is_alive()
