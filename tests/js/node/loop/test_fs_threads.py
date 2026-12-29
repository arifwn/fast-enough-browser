"""Tests for ``fs`` callbacks and ``fs/promises`` on the worker thread pool."""

from __future__ import annotations

import io
import json
import os
import threading

from fastenough.js.node.runtime import Runtime


def test_timers_run_while_slow_fifo_read_in_flight(make_runner, tmp_path):
    fifo_path = tmp_path / "slow.fifo"
    os.mkfifo(fifo_path)

    runner = make_runner(tmp_path)
    rt = runner.runtime
    allow_finish = threading.Event()
    writer_errors: list[OSError] = []

    def fifo_writer() -> None:
        try:
            with open(fifo_path, "wb", buffering=0) as f:
                f.write(b"part1-")
                allow_finish.wait(timeout=5.0)
                f.write(b"part2")
        except OSError as exc:  # pragma: no cover
            writer_errors.append(exc)

    thread = threading.Thread(target=fifo_writer, daemon=True)
    thread.start()

    def release_writer() -> None:
        allow_finish.set()

    rt.realm.global_object.set(
        "releaseWriter", rt.realm.host_function(release_writer, "releaseWriter", 0)
    )

    try:
        rc = runner.run(
            """
            const fs = require('fs');
            let ticks = 0;
            const timer = setInterval(() => {
              ticks += 1;
              if (ticks === 3) {
                clearInterval(timer);
                releaseWriter();
              }
            }, 10);

            fs.readFile('slow.fifo', 'utf8', (err, data) => {
              if (err) throw err;
              clearInterval(timer);
              console.log(JSON.stringify({ ticks, data }));
            });
            """
        )
    finally:
        allow_finish.set()
        thread.join(timeout=2.0)

    assert rc == 0
    assert not writer_errors
    result = json.loads(runner.out.getvalue())
    assert result["ticks"] >= 3
    assert result["data"] == "part1-part2"


def test_promises_run_while_timers_tick(make_runner, tmp_path):
    fifo_path = tmp_path / "promise.fifo"
    os.mkfifo(fifo_path)

    runner = make_runner(tmp_path)
    rt = runner.runtime
    allow_finish = threading.Event()

    def fifo_writer() -> None:
        with open(fifo_path, "wb", buffering=0) as f:
            f.write(b"async-")
            allow_finish.wait(timeout=5.0)
            f.write(b"promise")

    thread = threading.Thread(target=fifo_writer, daemon=True)
    thread.start()

    def release_writer() -> None:
        allow_finish.set()

    rt.realm.global_object.set(
        "releaseWriter", rt.realm.host_function(release_writer, "releaseWriter", 0)
    )

    try:
        rc = runner.run(
            """
            const fsp = require('fs/promises');
            let ticks = 0;
            const timer = setInterval(() => {
              ticks += 1;
              if (ticks === 2) {
                clearInterval(timer);
                releaseWriter();
              }
            }, 10);

            (async () => {
              const data = await fsp.readFile('promise.fifo', 'utf8');
              clearInterval(timer);
              console.log(JSON.stringify({ ticks, data }));
            })();
            """
        )
    finally:
        allow_finish.set()
        thread.join(timeout=2.0)

    assert rc == 0
    result = json.loads(runner.out.getvalue())
    assert result["ticks"] >= 2
    assert result["data"] == "async-promise"


def test_many_parallel_jobs_finish_in_any_order_with_own_results(make_runner, tmp_path):
    for i in range(40):
        (tmp_path / f"item_{i}.txt").write_text(f"payload-{i}", encoding="utf-8")

    # Also test two FIFOs that complete in reverse submission order.
    fifo_first = tmp_path / "first.fifo"
    fifo_second = tmp_path / "second.fifo"
    os.mkfifo(fifo_first)
    os.mkfifo(fifo_second)

    second_done = threading.Event()

    def write_second_then_first() -> None:
        with open(fifo_second, "wb", buffering=0) as f2:
            f2.write(b"second-finished-first")
        second_done.wait(timeout=5.0)
        with open(fifo_first, "wb", buffering=0) as f1:
            f1.write(b"first-finished-second")

    thread = threading.Thread(target=write_second_then_first, daemon=True)
    thread.start()

    runner = make_runner(tmp_path)
    runner.runtime.realm.global_object.set(
        "markSecondDone",
        runner.runtime.realm.host_function(
            lambda: second_done.set(), "markSecondDone", 0
        ),
    )

    try:
        rc = runner.run(
            """
            const fs = require('fs');
            const fsp = require('fs/promises');

            (async () => {
              const cbPromises = [];
              for (let i = 0; i < 40; i++) {
                cbPromises.push(new Promise((resolve) => {
                  fs.readFile(`item_${i}.txt`, 'utf8', (err, text) => {
                    resolve({ i, err: err ? err.code : null, text });
                  });
                }));
              }
              const missing = new Promise((resolve) => {
                fs.readFile('does-not-exist.txt', 'utf8', (err) => {
                  resolve(err ? err.code : null);
                });
              });
              const fifoOrder = [];
              const p1 = fsp.readFile('first.fifo', 'utf8').then((val) => {
                fifoOrder.push(['first', val]);
              });
              const p2 = fsp.readFile('second.fifo', 'utf8').then((val) => {
                fifoOrder.push(['second', val]);
                markSecondDone();
              });

              const items = await Promise.all(cbPromises);
              const missingCode = await missing;
              await Promise.all([p1, p2]);
              console.log(JSON.stringify({ items, missingCode, fifoOrder }));
            })();
            """
        )
    finally:
        second_done.set()
        thread.join(timeout=2.0)

    assert rc == 0
    data = json.loads(runner.out.getvalue())
    assert data["missingCode"] == "ENOENT"
    assert len(data["items"]) == 40
    for idx, entry in enumerate(data["items"]):
        assert entry == {"i": idx, "err": None, "text": f"payload-{idx}"}
    assert data["fifoOrder"] == [
        ["second", "second-finished-first"],
        ["first", "first-finished-second"],
    ]


def test_process_waits_for_pending_fs_jobs_before_exiting(make_runner, tmp_path):
    fifo_path = tmp_path / "wait.fifo"
    os.mkfifo(fifo_path)

    def delayed_writer() -> None:
        with open(fifo_path, "wb", buffering=0) as f:
            f.write(b"waited-for-me")

    thread = threading.Thread(target=delayed_writer, daemon=True)
    thread.start()

    runner = make_runner(tmp_path)
    try:
        rc = runner.run(
            """
            const fs = require('fs');
            const events = [];
            process.on('beforeExit', () => events.push('beforeExit'));
            process.on('exit', () => {
              events.push('exit');
              console.log(JSON.stringify(events));
            });
            fs.readFile('wait.fifo', 'utf8', (err, data) => {
              if (err) throw err;
              events.push('read:' + data);
            });
            """
        )
    finally:
        thread.join(timeout=2.0)

    assert rc == 0
    assert json.loads(runner.out.getvalue()) == [
        "read:waited-for-me",
        "beforeExit",
        "exit",
    ]


def test_large_file_read_in_chunks_on_worker(make_runner, tmp_path):
    payload = b"0123456789abcdef" * (320 * 1024)  # 5 MiB (> 1 MiB chunk size)
    big_file = tmp_path / "five_mib.bin"
    big_file.write_bytes(payload)

    runner = make_runner(tmp_path)
    rc = runner.run(
        """
        const fs = require('fs');
        const fsp = require('fs/promises');
        (async () => {
          const cbBuf = await new Promise((resolve, reject) => {
            fs.readFile('five_mib.bin', (err, buf) => (err ? reject(err) : resolve(buf)));
          });
          const pBuf = await fsp.readFile('five_mib.bin');
          console.log(JSON.stringify({
            cbLen: cbBuf.length,
            pLen: pBuf.length,
            eq: cbBuf.equals(pBuf),
            head: cbBuf.subarray(0, 16).toString(),
            tail: cbBuf.subarray(cbBuf.length - 16).toString(),
          }));
        })();
        """
    )
    assert rc == 0
    assert json.loads(runner.out.getvalue()) == {
        "cbLen": len(payload),
        "pLen": len(payload),
        "eq": True,
        "head": "0123456789abcdef",
        "tail": "0123456789abcdef",
    }


def test_uv_threadpool_size_controls_worker_concurrency(tmp_path):
    fifo_a = tmp_path / "pool_a.fifo"
    fifo_b = tmp_path / "pool_b.fifo"
    os.mkfifo(fifo_a)
    os.mkfifo(fifo_b)

    b_done = threading.Event()

    def writer() -> None:
        # Open fifo_b AFTER fifo_a was submitted: requires >= 2 worker threads
        # so fifo_a blocking on open() does not starve fifo_b.
        with open(fifo_b, "wb", buffering=0) as fb:
            fb.write(b"b-ok")
        b_done.wait(timeout=5.0)
        with open(fifo_a, "wb", buffering=0) as fa:
            fa.write(b"a-ok")

    thread = threading.Thread(target=writer, daemon=True)
    thread.start()

    out = io.StringIO()
    err = io.StringIO()
    rt = Runtime(
        cwd=str(tmp_path), stdout=out, stderr=err, env={"UV_THREADPOOL_SIZE": "2"}
    )
    rt.realm.global_object.set(
        "signalB", rt.realm.host_function(lambda: b_done.set(), "signalB", 0)
    )
    try:
        rt.run_script(
            """
            const fs = require('fs');
            const got = {};
            fs.readFile('pool_a.fifo', 'utf8', (err, val) => {
              if (err) throw err;
              got.a = val;
              if (got.b) console.log(JSON.stringify(got));
            });
            fs.readFile('pool_b.fifo', 'utf8', (err, val) => {
              if (err) throw err;
              got.b = val;
              signalB();
              if (got.a) console.log(JSON.stringify(got));
            });
            """,
            url="[eval]",
        )
        rc = rt.run_loop()
    finally:
        b_done.set()
        thread.join(timeout=2.0)
        rt.loop.close()

    assert rc == 0
    assert err.getvalue() == ""
    assert json.loads(out.getvalue()) == {"b": "b-ok", "a": "a-ok"}
