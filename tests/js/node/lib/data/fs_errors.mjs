// Generates fs_errors.json: Node's error shapes/messages over a temp dir.
// Run: node tests/js/node/lib/data/fs_errors.mjs > tests/js/node/lib/data/fs_errors.json
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const base = fs.mkdtempSync(path.join(os.tmpdir(), 'fs-err-oracle-'));
const origCwd = process.cwd();
process.chdir(base);

fs.writeFileSync('file.txt', 'hello');
fs.mkdirSync('dir');
fs.writeFileSync('dir/child.txt', 'nested');

function capture(fn) {
  try {
    fn();
    return null;
  } catch (e) {
    return {
      code: e.code,
      errno: e.errno,
      syscall: e.syscall,
      path: e.path !== undefined ? e.path.replaceAll(base, '__ROOT__') : undefined,
      dest: e.dest !== undefined ? e.dest.replaceAll(base, '__ROOT__') : undefined,
      message: e.message.replaceAll(base, '__ROOT__'),
    };
  }
}

const cases = {
  readMissing: capture(() => fs.readFileSync('missing.txt')),
  readMissingAbs: capture(() => fs.readFileSync(path.join(base, 'missing.txt'))),
  readDir: capture(() => fs.readFileSync('dir')),
  writeDir: capture(() => fs.writeFileSync('dir', 'x')),
  openWxExists: capture(() => fs.openSync('file.txt', 'wx')),
  readdirMissing: capture(() => fs.readdirSync('missing-dir')),
  readdirFile: capture(() => fs.readdirSync('file.txt')),
  statMissing: capture(() => fs.statSync('missing.txt')),
  lstatMissing: capture(() => fs.lstatSync('missing.txt')),
  rmMissing: capture(() => fs.rmSync('missing.txt')),
  rmDirNoRec: capture(() => fs.rmSync('dir')),
  rmdirMissing: capture(() => fs.rmdirSync('missing-dir')),
  rmdirNonEmpty: capture(() => fs.rmdirSync('dir')),
  rmdirFile: capture(() => fs.rmdirSync('file.txt')),
  unlinkMissing: capture(() => fs.unlinkSync('missing.txt')),
  unlinkDir: capture(() => fs.unlinkSync('dir')),
  mkdirExists: capture(() => fs.mkdirSync('dir')),
  mkdirMissingParent: capture(() => fs.mkdirSync('no-parent/sub')),
  mkdtempMissingParent: capture(() => fs.mkdtempSync('no-parent/pre-')),
  renameMissing: capture(() => fs.renameSync('missing.txt', 'dst.txt')),
  copyMissing: capture(() => fs.copyFileSync('missing.txt', 'dst.txt')),
  copyExclExists: capture(() => fs.copyFileSync('file.txt', 'file.txt', fs.constants.COPYFILE_EXCL)),
  realpathMissing: capture(() => fs.realpathSync('missing.txt')),
  realpathNativeMissing: capture(() => fs.realpathSync.native('missing.txt')),
  readlinkMissing: capture(() => fs.readlinkSync('missing.txt')),
  readlinkFile: capture(() => fs.readlinkSync('file.txt')),
  symlinkExists: capture(() => fs.symlinkSync('file.txt', 'file.txt')),
  linkMissing: capture(() => fs.linkSync('missing.txt', 'dst.txt')),
  accessMissing: capture(() => fs.accessSync('missing.txt')),
  chmodMissing: capture(() => fs.chmodSync('missing.txt', 0o644)),
  utimesMissing: capture(() => fs.utimesSync('missing.txt', 0, 0)),
  truncateMissing: capture(() => fs.truncateSync('missing.txt', 0)),
  fstatBadFd: capture(() => fs.fstatSync(99999)),
  closeBadFd: capture(() => fs.closeSync(99999)),
  readBadFd: capture(() => fs.readSync(99999, Buffer.alloc(4), 0, 4, 0)),
  writeBadFd: capture(() => fs.writeSync(99999, Buffer.alloc(4), 0, 4, 0)),
  fsyncBadFd: capture(() => fs.fsyncSync(99999)),
  ftruncateBadFd: capture(() => fs.ftruncateSync(99999, 0)),
  badFlag: capture(() => fs.openSync('file.txt', 'bogus')),
  badSchemeUrl: capture(() => fs.readFileSync({ href: 'https://example.com/a', protocol: 'https:' })),
  badPathType: capture(() => fs.statSync(123)),
  nullBytePath: capture(() => fs.statSync('a\0b')),
};

process.chdir(origCwd);
fs.rmSync(base, { recursive: true, force: true });
console.log(JSON.stringify(cases, null, 2));
