// Generates expected results and errors for fs callbacks and fs/promises from Node.
// Run: node tests/js/node/fs/data/fs_async.mjs > tests/js/node/fs/data/fs_async.json
import fs from 'node:fs';
import fsp from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';

const base = fs.mkdtempSync(path.join(os.tmpdir(), 'fs-async-oracle-'));
const origCwd = process.cwd();
process.chdir(base);

fs.writeFileSync('file.txt', 'hello');
fs.mkdirSync('dir');
fs.writeFileSync('dir/child.txt', 'nested');

function p(fn) {
  return new Promise((resolve) => {
    fn((...args) => resolve(args));
  });
}

function normErr(e) {
  if (!e) return null;
  return {
    name: e.name,
    code: e.code,
    errno: e.errno,
    syscall: e.syscall,
    path: e.path !== undefined ? String(e.path).replaceAll(base, '__ROOT__') : undefined,
    dest: e.dest !== undefined ? String(e.dest).replaceAll(base, '__ROOT__') : undefined,
    message: String(e.message).replaceAll(base, '__ROOT__'),
  };
}

async function captureAsync(promise) {
  try {
    const val = await promise;
    return { ok: true, value: val };
  } catch (e) {
    return { ok: false, error: normErr(e) };
  }
}

function captureSync(fn) {
  try {
    fn();
    return null;
  } catch (e) {
    return normErr(e);
  }
}

const results = {};

// Callback errors on missing/bad targets
results.cbErrors = {
  readFileMissing: normErr((await p((cb) => fs.readFile('missing.txt', cb)))[0]),
  readFileDir: normErr((await p((cb) => fs.readFile('dir', cb)))[0]),
  writeFileDir: normErr((await p((cb) => fs.writeFile('dir', 'x', cb)))[0]),
  statMissing: normErr((await p((cb) => fs.stat('missing.txt', cb)))[0]),
  lstatMissing: normErr((await p((cb) => fs.lstat('missing.txt', cb)))[0]),
  fstatBadFd: normErr((await p((cb) => fs.fstat(99999, cb)))[0]),
  readdirMissing: normErr((await p((cb) => fs.readdir('missing-dir', cb)))[0]),
  readdirFile: normErr((await p((cb) => fs.readdir('file.txt', cb)))[0]),
  mkdirExists: normErr((await p((cb) => fs.mkdir('dir', cb)))[0]),
  mkdtempMissingParent: normErr((await p((cb) => fs.mkdtemp('no-parent/pre-', cb)))[0]),
  rmMissing: normErr((await p((cb) => fs.rm('missing.txt', cb)))[0]),
  rmDirNoRec: normErr((await p((cb) => fs.rm('dir', cb)))[0]),
  rmdirMissing: normErr((await p((cb) => fs.rmdir('missing-dir', cb)))[0]),
  rmdirNonEmpty: normErr((await p((cb) => fs.rmdir('dir', cb)))[0]),
  unlinkMissing: normErr((await p((cb) => fs.unlink('missing.txt', cb)))[0]),
  unlinkDir: normErr((await p((cb) => fs.unlink('dir', cb)))[0]),
  renameMissing: normErr((await p((cb) => fs.rename('missing.txt', 'dst.txt', cb)))[0]),
  copyFileMissing: normErr((await p((cb) => fs.copyFile('missing.txt', 'dst.txt', cb)))[0]),
  copyFileExcl: normErr((await p((cb) => fs.copyFile('file.txt', 'file.txt', fs.constants.COPYFILE_EXCL, cb)))[0]),
  accessMissing: normErr((await p((cb) => fs.access('missing.txt', cb)))[0]),
  realpathMissing: normErr((await p((cb) => fs.realpath('missing.txt', cb)))[0]),
  realpathNativeMissing: normErr((await p((cb) => fs.realpath.native('missing.txt', cb)))[0]),
  readlinkMissing: normErr((await p((cb) => fs.readlink('missing.txt', cb)))[0]),
  readlinkFile: normErr((await p((cb) => fs.readlink('file.txt', cb)))[0]),
  symlinkExists: normErr((await p((cb) => fs.symlink('file.txt', 'file.txt', cb)))[0]),
  linkMissing: normErr((await p((cb) => fs.link('missing.txt', 'dst.txt', cb)))[0]),
  chmodMissing: normErr((await p((cb) => fs.chmod('missing.txt', 0o644, cb)))[0]),
  utimesMissing: normErr((await p((cb) => fs.utimes('missing.txt', 0, 0, cb)))[0]),
  truncateMissing: normErr((await p((cb) => fs.truncate('missing.txt', 0, cb)))[0]),
  ftruncateBadFd: normErr((await p((cb) => fs.ftruncate(99999, 0, cb)))[0]),
  openMissing: normErr((await p((cb) => fs.open('missing.txt', 'r', cb)))[0]),
  closeBadFd: normErr((await p((cb) => fs.close(99999, cb)))[0]),
  fsyncBadFd: normErr((await p((cb) => fs.fsync(99999, cb)))[0]),
  readBadFd: normErr((await p((cb) => fs.read(99999, Buffer.alloc(4), 0, 4, 0, cb)))[0]),
  writeBadFd: normErr((await p((cb) => fs.write(99999, Buffer.alloc(4), 0, 4, 0, cb)))[0]),
};

results.missingCbErrors = {
  readFile: captureSync(() => fs.readFile('file.txt')),
  readFileOpts: captureSync(() => fs.readFile('file.txt', 'utf8')),
  writeFile: captureSync(() => fs.writeFile('file.txt', 'x')),
  appendFile: captureSync(() => fs.appendFile('file.txt', 'x')),
  stat: captureSync(() => fs.stat('file.txt')),
  lstat: captureSync(() => fs.lstat('file.txt')),
  fstat: captureSync(() => fs.fstat(0)),
  readdir: captureSync(() => fs.readdir('dir')),
  mkdir: captureSync(() => fs.mkdir('x')),
  mkdtemp: captureSync(() => fs.mkdtemp('x')),
  rmdir: captureSync(() => fs.rmdir('dir')),
  unlink: captureSync(() => fs.unlink('file.txt')),
  rename: captureSync(() => fs.rename('file.txt', 'b.txt')),
  copyFile: captureSync(() => fs.copyFile('file.txt', 'b.txt')),
  access: captureSync(() => fs.access('file.txt')),
  exists: captureSync(() => fs.exists('file.txt')),
  realpath: captureSync(() => fs.realpath('file.txt')),
  readlink: captureSync(() => fs.readlink('file.txt')),
  symlink: captureSync(() => fs.symlink('file.txt', 's.txt')),
  link: captureSync(() => fs.link('file.txt', 'l.txt')),
  chmod: captureSync(() => fs.chmod('file.txt', 0o644)),
  utimes: captureSync(() => fs.utimes('file.txt', 0, 0)),
  truncate: captureSync(() => fs.truncate('file.txt', 0)),
  ftruncate: captureSync(() => fs.ftruncate(0, 0)),
  open: captureSync(() => fs.open('file.txt', 'r')),
  close: captureSync(() => fs.close(99999, 123)),
  fsync: captureSync(() => fs.fsync(0)),
  read: captureSync(() => fs.read(0, Buffer.alloc(1), 0, 1, 0)),
  write: captureSync(() => fs.write(0, Buffer.alloc(1), 0, 1, 0)),
};

// Promises errors
results.promiseErrors = {
  readFileMissing: await captureAsync(fsp.readFile('missing.txt')),
  statMissing: await captureAsync(fsp.stat('missing.txt')),
  lstatMissing: await captureAsync(fsp.lstat('missing.txt')),
  readdirMissing: await captureAsync(fsp.readdir('missing-dir')),
  mkdirExists: await captureAsync(fsp.mkdir('dir')),
  rmMissing: await captureAsync(fsp.rm('missing.txt')),
  rmDirNoRec: await captureAsync(fsp.rm('dir')),
  unlinkMissing: await captureAsync(fsp.unlink('missing.txt')),
  renameMissing: await captureAsync(fsp.rename('missing.txt', 'dst.txt')),
  copyFileMissing: await captureAsync(fsp.copyFile('missing.txt', 'dst.txt')),
  accessMissing: await captureAsync(fsp.access('missing.txt')),
  realpathMissing: await captureAsync(fsp.realpath('missing.txt')),
  openMissing: await captureAsync(fsp.open('missing.txt', 'r')),
};

// Order relative to nextTick, microtasks, timers
const order = [];
await new Promise((done) => {
  fs.stat('file.txt', () => {
    order.push('fs.stat cb');
    process.nextTick(() => order.push('stat cb -> nextTick'));
    Promise.resolve().then(() => order.push('stat cb -> microtask'));
  });
  fsp.stat('file.txt').then(() => {
    order.push('fsp.stat then');
    process.nextTick(() => order.push('fsp then -> nextTick'));
    Promise.resolve().then(() => order.push('fsp then -> microtask'));
  });
  process.nextTick(() => order.push('top nextTick'));
  Promise.resolve().then(() => order.push('top microtask'));
  setTimeout(() => order.push('top setTimeout 0'), 0);
  setTimeout(() => done(), 50);
});
results.order = order;

process.chdir(origCwd);
fs.rmSync(base, { recursive: true, force: true });
process.stdout.write(JSON.stringify(results, null, 2) + '\n');
