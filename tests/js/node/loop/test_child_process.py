"""Tests for ``child_process`` synchronous and buffered async APIs."""

from __future__ import annotations

import json
import os
from pathlib import Path

ORACLE = json.loads(
    (Path(__file__).parent / "data" / "child_process.json").read_text(encoding="utf-8")
)


def test_sync_child_process_matches_node_oracle(make_runner, tmp_path):
    runner = make_runner(tmp_path)
    path_env = os.environ.get("PATH", "/usr/bin:/bin")
    rc = runner.run(
        f"""
        const cp = require('child_process');
        const pathEnv = {json.dumps(path_env)};
        const cwdTarget = {json.dumps(str(tmp_path))};

        function normSyncResult(r) {{
          return {{
            status: r.status,
            signal: r.signal,
            pidOk: typeof r.pid === 'number' && (r.error ? r.pid >= 0 : r.pid > 0),
            stdout: Buffer.isBuffer(r.stdout) ? r.stdout.toString('utf8') : r.stdout,
            stderr: Buffer.isBuffer(r.stderr) ? r.stderr.toString('utf8') : r.stderr,
            outputIsNull: r.output === null,
            error: r.error
              ? {{
                  name: r.error.name,
                  message: r.error.message,
                  code: r.error.code,
                  errno: r.error.errno,
                  syscall: r.error.syscall,
                  path: r.error.path,
                  spawnargs: r.error.spawnargs,
                }}
              : null,
          }};
        }}

        function captureSyncError(fn) {{
          try {{
            fn();
            return null;
          }} catch (e) {{
            return {{
              name: e.name,
              message: e.message,
              status: e.status,
              signal: e.signal,
              code: e.code,
              errno: e.errno,
              syscall: e.syscall,
              path: e.path,
              spawnargs: e.spawnargs,
              stdout: Buffer.isBuffer(e.stdout) ? e.stdout.toString('utf8') : e.stdout,
              stderr: Buffer.isBuffer(e.stderr) ? e.stderr.toString('utf8') : e.stderr,
            }};
          }}
        }}

        const out = {{
          spawnSyncEcho: normSyncResult(cp.spawnSync('echo', ['hello', 'world'], {{ encoding: 'utf8' }})),
          spawnSyncExitCode: normSyncResult(cp.spawnSync('/bin/sh', ['-c', 'echo err >&2; exit 7'], {{ encoding: 'utf8' }})),
          spawnSyncSignal: normSyncResult(cp.spawnSync('/bin/sh', ['-c', 'kill -TERM $$'])),
          spawnSyncInput: normSyncResult(cp.spawnSync('cat', [], {{ input: 'from-input\\n', encoding: 'utf8' }})),
          spawnSyncTimeout: normSyncResult(cp.spawnSync('/bin/sh', ['-c', 'sleep 2'], {{ timeout: 30 }})),
          spawnSyncTimeoutKill: normSyncResult(cp.spawnSync('/bin/sh', ['-c', 'sleep 2'], {{ timeout: 30, killSignal: 'SIGKILL' }})),
          spawnSyncMaxBuffer: normSyncResult(cp.spawnSync('/bin/sh', ['-c', 'printf "%0100d" 0; sleep 2'], {{ maxBuffer: 40, encoding: 'utf8' }})),
          spawnSyncMissing: normSyncResult(cp.spawnSync('/nonexistent_fastenough_cmd_x', ['a', 'b'])),
          spawnSyncShell: normSyncResult(cp.spawnSync('echo $FOO', [], {{ shell: true, env: {{ FOO: 'bar-val', PATH: pathEnv }}, encoding: 'utf8' }})),
          spawnSyncCwd: normSyncResult(cp.spawnSync('pwd', [], {{ cwd: cwdTarget, encoding: 'utf8' }})),
          spawnSyncIgnore: normSyncResult(cp.spawnSync('echo', ['ignored'], {{ stdio: 'ignore' }})),
          execSyncOk: cp.execSync('echo sync-ok', {{ encoding: 'utf8' }}),
          execSyncExit: captureSyncError(() => cp.execSync('exit 4', {{ encoding: 'utf8' }})),
          execFileSyncExit: captureSyncError(() => cp.execFileSync('/bin/sh', ['-c', 'printf "bad" >&2; exit 3'], {{ encoding: 'utf8' }})),
          execFileSyncMissing: captureSyncError(() => cp.execFileSync('/nonexistent_fastenough_cmd_x', ['a'])),
          execFileSyncTimeout: captureSyncError(() => cp.execFileSync('/bin/sh', ['-c', 'sleep 2'], {{ timeout: 30 }})),
          execFileSyncMaxBuffer: captureSyncError(() => cp.execFileSync('/bin/sh', ['-c', 'printf "%0100d" 0; sleep 2'], {{ maxBuffer: 40 }})),
        }};
        console.log(JSON.stringify(out));
        """
    )
    assert rc == 0
    got = json.loads(runner.out.getvalue())

    for key in (
        "spawnSyncEcho",
        "spawnSyncExitCode",
        "spawnSyncSignal",
        "spawnSyncInput",
        "spawnSyncTimeout",
        "spawnSyncTimeoutKill",
        "spawnSyncMaxBuffer",
        "spawnSyncMissing",
        "spawnSyncShell",
        "spawnSyncIgnore",
        "execSyncOk",
        "execSyncExit",
        "execFileSyncExit",
        "execFileSyncMissing",
        "execFileSyncTimeout",
        "execFileSyncMaxBuffer",
    ):
        assert got[key] == ORACLE[key], key

    assert got["spawnSyncCwd"]["status"] == 0
    assert got["spawnSyncCwd"]["stdout"].strip() == str(tmp_path.resolve())
    assert "bad" in runner.err.getvalue()


def test_async_exec_and_execfile_match_node_oracle(make_runner):
    runner = make_runner()
    rc = runner.run(
        """
        const cp = require('child_process');
        const util = require('util');

        function runAsyncExec(fn) {
          return new Promise((resolve) => {
            fn((err, stdout, stderr) => {
              resolve({
                err: err
                  ? {
                      name: err.name,
                      message: err.message,
                      code: err.code,
                      errno: err.errno,
                      syscall: err.syscall,
                      path: err.path,
                      spawnargs: err.spawnargs,
                      killed: err.killed,
                      signal: err.signal,
                      cmd: err.cmd,
                      timedOut: err.timedOut,
                    }
                  : null,
                stdout,
                stderr,
              });
            });
          });
        }

        (async () => {
          const execP = util.promisify(cp.exec);
          const out = {
            execAsyncOk: await runAsyncExec((cb) => cp.exec('echo async-out && echo async-err >&2', cb)),
            execAsyncExit: await runAsyncExec((cb) => cp.exec('exit 5', cb)),
            execFileAsyncMissing: await runAsyncExec((cb) => cp.execFile('/nonexistent_fastenough_cmd_x', ['a'], cb)),
            execFileAsyncTimeout: await runAsyncExec((cb) => cp.execFile('/bin/sh', ['-c', 'sleep 2'], { timeout: 30 }, cb)),
            execFileAsyncMaxBuffer: await runAsyncExec((cb) => cp.execFile('/bin/sh', ['-c', 'printf "%0100d" 0; sleep 2'], { maxBuffer: 40 }, cb)),
            promisifyExecOk: await execP('echo prom-ok && echo prom-err >&2'),
          };
          console.log(JSON.stringify(out));
        })();
        """
    )
    assert rc == 0
    got = json.loads(runner.out.getvalue())
    for key in (
        "execAsyncOk",
        "execAsyncExit",
        "execFileAsyncMissing",
        "execFileAsyncTimeout",
        "execFileAsyncMaxBuffer",
        "promisifyExecOk",
    ):
        assert got[key] == ORACLE[key], key


def test_stdio_inherit_and_promisify_execfile(make_runner):
    runner = make_runner()
    rc = runner.run(
        """
        const cp = require('child_process');
        const util = require('util');

        const inherited = cp.spawnSync('echo', ['inherited-line'], { stdio: 'inherit' });
        const execFileP = util.promisify(cp.execFile);
        const p = execFileP('echo', ['file-prom']);
        const hasChild = typeof p.child === 'object' && p.child.pid > 0;
        p.then((res) => {
          console.log(JSON.stringify({
            inheritedNull: inherited.stdout === null && inherited.stderr === null,
            status: inherited.status,
            hasChild,
            res,
          }));
        });
        """
    )
    assert rc == 0
    lines = runner.out.getvalue().splitlines()
    assert lines[0] == "inherited-line"
    assert json.loads(lines[1]) == {
        "inheritedNull": True,
        "status": 0,
        "hasChild": True,
        "res": {"stdout": "file-prom\n", "stderr": ""},
    }


def test_child_process_events_kill_and_timers_run_while_waiting(make_runner):
    runner = make_runner()
    rc = runner.run(
        """
        const cp = require('child_process');
        const events = [];

        // 1. Timer runs while child process sleeps, and kill() terminates child.
        let ticks = 0;
        const killer = cp.execFile('/bin/sh', ['-c', 'sleep 2'], (err) => {
          events.push(['killed-cb', err.code, err.killed, err.signal]);
        });
        const pidOk = typeof killer.pid === 'number' && killer.pid > 0;
        const initState = [killer.exitCode, killer.signalCode, killer.killed];
        killer.on('exit', (code, sig) => events.push(['killer-exit', code, sig, killer.exitCode]));
        killer.on('close', (code, sig) => events.push(['killer-close', code, sig]));

        const iv = setInterval(() => {
          ticks += 1;
          if (ticks === 2) {
            clearInterval(iv);
            events.push(['kill-ret', killer.kill('SIGTERM'), killer.killed]);
          }
        }, 10);

        // 2. Normal exit emits exit then close and updates exitCode.
        const normal = cp.exec('echo done');
        normal.on('exit', (code, sig) => events.push(['normal-exit', code, sig, normal.exitCode]));
        normal.on('close', (code, sig) => {
          events.push(['normal-close', code, sig]);
        });

        killer.on('close', () => {
          console.log(JSON.stringify({ pidOk, initState, ticks, events }));
        });
        """
    )
    assert rc == 0
    data = json.loads(runner.out.getvalue())
    assert data["pidOk"] is True
    assert data["initState"] == [None, None, False]
    assert data["ticks"] >= 2
    assert ["kill-ret", True, True] in data["events"]
    assert ["killer-exit", None, "SIGTERM", None] in data["events"]
    assert ["killed-cb", None, True, "SIGTERM"] in data["events"]
    assert ["killer-close", None, "SIGTERM"] in data["events"]
    assert ["normal-exit", 0, None, 0] in data["events"]
    assert ["normal-close", 0, None] in data["events"]


def test_spawn_and_fork_throw_not_supported_yet(make_runner):
    runner = make_runner()
    rc = runner.run(
        """
        const cp = require('child_process');
        const results = [];
        for (const [name, fn] of [
          ['spawn', () => cp.spawn('echo', ['hi'])],
          ['fork', () => cp.fork('worker.js')],
        ]) {
          try {
            fn();
          } catch (e) {
            results.push([name, e.code, e.message]);
          }
        }
        console.log(JSON.stringify(results));
        """
    )
    assert rc == 0
    got = json.loads(runner.out.getvalue())
    assert got == [
        [
            "spawn",
            "ERR_NOT_SUPPORTED_YET",
            "child_process.spawn() is not supported yet by fastenough.js",
        ],
        [
            "fork",
            "ERR_NOT_SUPPORTED_YET",
            "child_process.fork() is not supported yet by fastenough.js",
        ],
    ]
