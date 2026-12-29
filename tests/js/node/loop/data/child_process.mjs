// Generates expected child_process outputs and errors from Node.
// Run: node tests/js/node/loop/data/child_process.mjs > tests/js/node/loop/data/child_process.json
import cp from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import util from 'node:util';

const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'cp-oracle-'));

function normSyncResult(r) {
  return {
    status: r.status,
    signal: r.signal,
    pidOk: typeof r.pid === 'number' && (r.error ? r.pid >= 0 : r.pid > 0),
    stdout: Buffer.isBuffer(r.stdout) ? r.stdout.toString('utf8') : r.stdout,
    stderr: Buffer.isBuffer(r.stderr) ? r.stderr.toString('utf8') : r.stderr,
    outputIsNull: r.output === null,
    error: r.error
      ? {
          name: r.error.name,
          message: r.error.message,
          code: r.error.code,
          errno: r.error.errno,
          syscall: r.error.syscall,
          path: r.error.path,
          spawnargs: r.error.spawnargs,
        }
      : null,
  };
}

function captureSyncError(fn) {
  try {
    fn();
    return null;
  } catch (e) {
    return {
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
    };
  }
}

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

const results = {};

results.spawnSyncEcho = normSyncResult(cp.spawnSync('echo', ['hello', 'world'], { encoding: 'utf8' }));
results.spawnSyncExitCode = normSyncResult(cp.spawnSync('/bin/sh', ['-c', 'echo err >&2; exit 7'], { encoding: 'utf8' }));
results.spawnSyncSignal = normSyncResult(cp.spawnSync('/bin/sh', ['-c', 'kill -TERM $$']));
results.spawnSyncInput = normSyncResult(cp.spawnSync('cat', [], { input: 'from-input\n', encoding: 'utf8' }));
results.spawnSyncTimeout = normSyncResult(cp.spawnSync('/bin/sh', ['-c', 'sleep 2'], { timeout: 30 }));
results.spawnSyncTimeoutKill = normSyncResult(cp.spawnSync('/bin/sh', ['-c', 'sleep 2'], { timeout: 30, killSignal: 'SIGKILL' }));
results.spawnSyncMaxBuffer = normSyncResult(cp.spawnSync('/bin/sh', ['-c', 'printf "%0100d" 0; sleep 2'], { maxBuffer: 40, encoding: 'utf8' }));
results.spawnSyncMissing = normSyncResult(cp.spawnSync('/nonexistent_fastenough_cmd_x', ['a', 'b']));
results.spawnSyncShell = normSyncResult(cp.spawnSync('echo $FOO', [], { shell: true, env: { FOO: 'bar-val', PATH: process.env.PATH }, encoding: 'utf8' }));
results.spawnSyncCwd = normSyncResult(cp.spawnSync('pwd', [], { cwd: tmpDir, encoding: 'utf8' }));
results.spawnSyncIgnore = normSyncResult(cp.spawnSync('echo', ['ignored'], { stdio: 'ignore' }));

results.execSyncOk = cp.execSync('echo sync-ok', { encoding: 'utf8' });
results.execSyncExit = captureSyncError(() => cp.execSync('exit 4', { encoding: 'utf8' }));
results.execFileSyncExit = captureSyncError(() => cp.execFileSync('/bin/sh', ['-c', 'printf "bad" >&2; exit 3'], { encoding: 'utf8' }));
results.execFileSyncMissing = captureSyncError(() => cp.execFileSync('/nonexistent_fastenough_cmd_x', ['a']));
results.execFileSyncTimeout = captureSyncError(() => cp.execFileSync('/bin/sh', ['-c', 'sleep 2'], { timeout: 30 }));
results.execFileSyncMaxBuffer = captureSyncError(() => cp.execFileSync('/bin/sh', ['-c', 'printf "%0100d" 0; sleep 2'], { maxBuffer: 40 }));

results.execAsyncOk = await runAsyncExec((cb) => cp.exec('echo async-out && echo async-err >&2', cb));
results.execAsyncExit = await runAsyncExec((cb) => cp.exec('exit 5', cb));
results.execFileAsyncMissing = await runAsyncExec((cb) => cp.execFile('/nonexistent_fastenough_cmd_x', ['a'], cb));
results.execFileAsyncTimeout = await runAsyncExec((cb) => cp.execFile('/bin/sh', ['-c', 'sleep 2'], { timeout: 30 }, cb));
results.execFileAsyncMaxBuffer = await runAsyncExec((cb) => cp.execFile('/bin/sh', ['-c', 'printf "%0100d" 0; sleep 2'], { maxBuffer: 40 }, cb));

const execP = util.promisify(cp.exec);
results.promisifyExecOk = await execP('echo prom-ok && echo prom-err >&2');

fs.rmSync(tmpDir, { recursive: true, force: true });
process.stdout.write(JSON.stringify(results, null, 2) + '\n');
