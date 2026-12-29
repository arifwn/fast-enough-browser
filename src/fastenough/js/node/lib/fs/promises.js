// Node's `fs/promises` (`fs.promises`) API and `FileHandle`.
'use strict';

const fs = require('fs');
const {
  fileClosedError,
  parseReadArgs,
  parseWriteArgs,
  runAsync,
  runAbortable,
  validateSymlinkType,
} = require('internal/fs/utils');

const { Symbol } = globalThis;
const kFd = Symbol('kFd');
const kAsyncDispose = Symbol.asyncDispose ?? Symbol.for('nodejs.asyncDispose');

class FileHandle {
  constructor(fd) {
    this[kFd] = fd;
  }

  get fd() {
    return this[kFd];
  }

  read(bufferOrOpts, offset, length, position) {
    return runAsync(() => {
      if (this[kFd] === -1) throw fileClosedError('read');
      const parsed = parseReadArgs(
        bufferOrOpts,
        offset,
        length,
        position,
        undefined,
        false
      );
      const bytesRead = fs.readSync(
        this[kFd],
        parsed.buffer,
        parsed.offset,
        parsed.length,
        parsed.position
      );
      return { __proto__: null, bytesRead, buffer: parsed.buffer };
    });
  }

  write(data, offsetOrPosOrOpts, lengthOrEnc, position) {
    return runAsync(() => {
      if (this[kFd] === -1) throw fileClosedError('write');
      const parsed = parseWriteArgs(
        data,
        offsetOrPosOrOpts,
        lengthOrEnc,
        position,
        undefined,
        false
      );
      const bytesWritten = parsed.isString
        ? fs.writeSync(this[kFd], parsed.data, parsed.position, parsed.encoding)
        : fs.writeSync(
            this[kFd],
            parsed.data,
            parsed.offset,
            parsed.length,
            parsed.position
          );
      return { __proto__: null, bytesWritten, buffer: parsed.data };
    });
  }

  readFile(options) {
    return runAsync(() => {
      if (this[kFd] === -1) throw fileClosedError('readFile');
      return fs.readFileSync(this[kFd], options);
    });
  }

  writeFile(data, options) {
    return runAsync(() => {
      if (this[kFd] === -1) throw fileClosedError('writeFile');
      fs.writeFileSync(this[kFd], data, options);
    });
  }

  stat(options) {
    return runAsync(() => {
      if (this[kFd] === -1) throw fileClosedError('fstat');
      return fs.fstatSync(this[kFd], options);
    });
  }

  close() {
    return runAsync(() => {
      const fd = this[kFd];
      if (fd === -1) return undefined;
      this[kFd] = -1;
      fs.closeSync(fd);
      return undefined;
    });
  }

  [kAsyncDispose]() {
    return this.close();
  }
}

function open(path, flags = 'r', mode = 0o666) {
  return runAsync(() => new FileHandle(fs.openSync(path, flags, mode)));
}

function readFile(path, options) {
  if (path instanceof FileHandle) return path.readFile(options);
  return runAbortable(() => fs.readFileSync(path, options), options);
}

function writeFile(file, data, options) {
  if (file instanceof FileHandle) return file.writeFile(data, options);
  return runAbortable(() => fs.writeFileSync(file, data, options), options);
}

function appendFile(path, data, options) {
  if (path instanceof FileHandle) return path.writeFile(data, options);
  return runAbortable(() => fs.appendFileSync(path, data, options), options);
}

function access(path, mode) {
  return runAsync(() => fs.accessSync(path, mode));
}

function stat(path, options) {
  return runAsync(() => fs.statSync(path, options));
}

function lstat(path, options) {
  return runAsync(() => fs.lstatSync(path, options));
}

function readdir(path, options) {
  return runAsync(() => fs.readdirSync(path, options));
}

function mkdir(path, options) {
  return runAsync(() => fs.mkdirSync(path, options));
}

function mkdtemp(prefix, options) {
  return runAsync(() => fs.mkdtempSync(prefix, options));
}

function rm(path, options) {
  return runAsync(() => fs.rmSync(path, options));
}

function rmdir(path) {
  return runAsync(() => fs.rmdirSync(path));
}

function unlink(path) {
  return runAsync(() => fs.unlinkSync(path));
}

function rename(oldPath, newPath) {
  return runAsync(() => fs.renameSync(oldPath, newPath));
}

function copyFile(src, dest, mode) {
  return runAsync(() => fs.copyFileSync(src, dest, mode));
}

function realpath(path, options) {
  return runAsync(() => fs.realpathSync.native(path, options));
}

function readlink(path, options) {
  return runAsync(() => fs.readlinkSync(path, options));
}

function symlink(target, path, type) {
  return runAsync(() => {
    validateSymlinkType(type);
    fs.symlinkSync(target, path);
  });
}

function link(existingPath, newPath) {
  return runAsync(() => fs.linkSync(existingPath, newPath));
}

function chmod(path, mode) {
  return runAsync(() => fs.chmodSync(path, mode));
}

function utimes(path, atime, mtime) {
  return runAsync(() => fs.utimesSync(path, atime, mtime));
}

function truncate(path, len) {
  return runAsync(() => fs.truncateSync(path, len));
}

module.exports = {
  access,
  appendFile,
  chmod,
  constants: fs.constants,
  copyFile,
  link,
  lstat,
  mkdir,
  mkdtemp,
  open,
  readFile,
  readdir,
  readlink,
  realpath,
  rename,
  rm,
  rmdir,
  stat,
  symlink,
  truncate,
  unlink,
  utimes,
  writeFile,
};
