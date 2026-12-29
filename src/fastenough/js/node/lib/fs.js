// Node's `fs` module (synchronous calls only).
'use strict';

const { codes } = require('internal/errors');
const { Buffer } = require('buffer');
const binding = internalBinding('fs');
const host = internalBinding('host');

const { constants } = binding;
const {
  O_RDONLY = 0,
  O_WRONLY = 1,
  O_RDWR = 2,
  O_CREAT = 0,
  O_EXCL = 0,
  O_TRUNC = 0,
  O_APPEND = 0,
  O_SYNC = 0,
  F_OK = 0,
  S_IFMT = 0o170000,
  S_IFREG = 0o100000,
  S_IFDIR = 0o040000,
  S_IFCHR = 0o020000,
  S_IFBLK = 0o060000,
  S_IFIFO = 0o010000,
  S_IFLNK = 0o120000,
  S_IFSOCK = 0o140000,
  UV_DIRENT_FILE = 8,
  UV_DIRENT_DIR = 4,
  UV_DIRENT_LINK = 10,
  UV_DIRENT_FIFO = 1,
  UV_DIRENT_SOCKET = 12,
  UV_DIRENT_CHAR = 2,
  UV_DIRENT_BLOCK = 6,
} = constants;

const { isView: ArrayBufferIsView } = ArrayBuffer;
const { isInteger: NumberIsInteger, isNaN: NumberIsNaN } = Number;
const { defineProperty: ObjectDefineProperty } = Object;
const { includes: StringIncludes } = String.prototype;
const { apply: ReflectApply } = Reflect;

const FLAGS_MAP = {
  r: O_RDONLY,
  'r+': O_RDWR,
  rs: O_RDONLY | O_SYNC,
  sr: O_RDONLY | O_SYNC,
  'rs+': O_RDWR | O_SYNC,
  'sr+': O_RDWR | O_SYNC,
  w: O_TRUNC | O_CREAT | O_WRONLY,
  wx: O_TRUNC | O_CREAT | O_WRONLY | O_EXCL,
  xw: O_TRUNC | O_CREAT | O_WRONLY | O_EXCL,
  'w+': O_TRUNC | O_CREAT | O_RDWR,
  'wx+': O_TRUNC | O_CREAT | O_RDWR | O_EXCL,
  'xw+': O_TRUNC | O_CREAT | O_RDWR | O_EXCL,
  a: O_APPEND | O_CREAT | O_WRONLY,
  ax: O_APPEND | O_CREAT | O_WRONLY | O_EXCL,
  xa: O_APPEND | O_CREAT | O_WRONLY | O_EXCL,
  as: O_APPEND | O_CREAT | O_WRONLY | O_SYNC,
  sa: O_APPEND | O_CREAT | O_WRONLY | O_SYNC,
  'a+': O_APPEND | O_CREAT | O_RDWR,
  'ax+': O_APPEND | O_CREAT | O_RDWR | O_EXCL,
  'xa+': O_APPEND | O_CREAT | O_RDWR | O_EXCL,
  'as+': O_APPEND | O_CREAT | O_RDWR | O_SYNC,
  'sa+': O_APPEND | O_CREAT | O_RDWR | O_SYNC,
};

function stringToFlags(flags, def = O_RDONLY) {
  if (flags === undefined) return def;
  if (typeof flags === 'number') {
    if (!NumberIsInteger(flags)) {
      throw new codes.ERR_OUT_OF_RANGE('flags', 'an integer', flags);
    }
    return flags;
  }
  if (typeof flags !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE('flags', ['string', 'number'], flags);
  }
  if (Object.hasOwn(FLAGS_MAP, flags)) {
    return FLAGS_MAP[flags];
  }
  throw new codes.ERR_INVALID_ARG_VALUE('flags', flags);
}

function fileURLToPath(url) {
  if (url.protocol !== 'file:') {
    throw new codes.ERR_INVALID_URL_SCHEME('file');
  }
  const href = url.href;
  const afterScheme = href.slice(7); // after "file://"
  const qIdx = afterScheme.indexOf('?');
  const hIdx = afterScheme.indexOf('#');
  let cut = afterScheme.length;
  if (qIdx !== -1 && qIdx < cut) cut = qIdx;
  if (hIdx !== -1 && hIdx < cut) cut = hIdx;
  const clean = afterScheme.slice(0, cut);
  const slashIdx = clean.indexOf('/');
  const urlHost = slashIdx === -1 ? clean : clean.slice(0, slashIdx);
  const rawPathname = slashIdx === -1 ? '/' : clean.slice(slashIdx);

  if (/%2f/i.test(rawPathname)) {
    throw new codes.ERR_INVALID_FILE_URL_PATH(
      'must not include encoded / characters'
    );
  }
  if (host.platform === 'win32') {
    if (/%5c/i.test(rawPathname)) {
      throw new codes.ERR_INVALID_FILE_URL_PATH(
        'must not include encoded \\ characters'
      );
    }
    const decoded = decodeURIComponent(rawPathname);
    if (urlHost !== '' && urlHost.toLowerCase() !== 'localhost') {
      return `\\\\${urlHost}${decoded.replace(/\//g, '\\')}`;
    }
    if (/^\/[a-zA-Z]:/.test(decoded)) {
      return decoded.slice(1).replace(/\//g, '\\');
    }
    return decoded.replace(/\//g, '\\');
  }
  if (urlHost !== '' && urlHost.toLowerCase() !== 'localhost') {
    throw new codes.ERR_INVALID_FILE_URL_HOST(host.platform);
  }
  return decodeURIComponent(rawPathname);
}

const NULL_BYTE_REASON = 'must be a string, Uint8Array, or URL without null bytes';

function validatePath(path, propName = 'path') {
  if (typeof path === 'string') {
    if (ReflectApply(StringIncludes, path, ['\0'])) {
      throw new codes.ERR_INVALID_ARG_VALUE(propName, path, NULL_BYTE_REASON);
    }
    return path;
  }
  if (path instanceof Uint8Array) {
    if (path.includes(0)) {
      throw new codes.ERR_INVALID_ARG_VALUE(propName, path, NULL_BYTE_REASON);
    }
    return path;
  }
  if (
    path !== null &&
    typeof path === 'object' &&
    typeof path.href === 'string' &&
    'protocol' in path
  ) {
    const resolved = fileURLToPath(path);
    if (ReflectApply(StringIncludes, resolved, ['\0'])) {
      throw new codes.ERR_INVALID_ARG_VALUE(
        propName,
        resolved,
        NULL_BYTE_REASON
      );
    }
    return resolved;
  }
  throw new codes.ERR_INVALID_ARG_TYPE(
    propName,
    ['string', 'Buffer', 'URL'],
    path
  );
}

function validateFd(fd) {
  if (typeof fd !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE('fd', 'number', fd);
  }
  if (!NumberIsInteger(fd) || fd < 0 || fd > 2147483647) {
    throw new codes.ERR_OUT_OF_RANGE('fd', '>= 0 && <= 2147483647', fd);
  }
  return fd;
}

function validateMode(mode, def = 0o666) {
  if (mode === undefined) return def;
  if (typeof mode === 'string') {
    const parsed = Number.parseInt(mode, 8);
    if (!NumberIsNaN(parsed)) return parsed & 0o7777;
  }
  if (typeof mode !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE('mode', 'number', mode);
  }
  if (!NumberIsInteger(mode) || mode < 0) {
    throw new codes.ERR_OUT_OF_RANGE('mode', '>= 0', mode);
  }
  return mode;
}

function getOptions(options, defaultOptions) {
  if (options === undefined || options === null) return defaultOptions;
  if (typeof options === 'string') {
    return { ...defaultOptions, encoding: options };
  }
  if (typeof options === 'object') {
    return { ...defaultOptions, ...options };
  }
  throw new codes.ERR_INVALID_ARG_TYPE(
    'options',
    ['string', 'Object'],
    options
  );
}

function Stats(vals, isBigInt) {
  this.dev = vals[0];
  this.mode = vals[1];
  this.nlink = vals[2];
  this.uid = vals[3];
  this.gid = vals[4];
  this.rdev = vals[5];
  this.blksize = vals[6];
  this.ino = vals[7];
  this.size = vals[8];
  this.blocks = vals[9];
  this.atimeMs = vals[10];
  this.mtimeMs = vals[11];
  this.ctimeMs = vals[12];
  this.birthtimeMs = vals[13];
  if (isBigInt) {
    this.atimeNs = vals[14];
    this.mtimeNs = vals[15];
    this.ctimeNs = vals[16];
    this.birthtimeNs = vals[17];
  }
}

function checkMode(stat, type) {
  return (Number(stat.mode) & S_IFMT) === type;
}

Stats.prototype.isFile = function isFile() {
  return checkMode(this, S_IFREG);
};
Stats.prototype.isDirectory = function isDirectory() {
  return checkMode(this, S_IFDIR);
};
Stats.prototype.isSymbolicLink = function isSymbolicLink() {
  return checkMode(this, S_IFLNK);
};
Stats.prototype.isFIFO = function isFIFO() {
  return checkMode(this, S_IFIFO);
};
Stats.prototype.isSocket = function isSocket() {
  return checkMode(this, S_IFSOCK);
};
Stats.prototype.isCharacterDevice = function isCharacterDevice() {
  return checkMode(this, S_IFCHR);
};
Stats.prototype.isBlockDevice = function isBlockDevice() {
  return checkMode(this, S_IFBLK);
};

for (const [prop, msProp] of [
  ['atime', 'atimeMs'],
  ['mtime', 'mtimeMs'],
  ['ctime', 'ctimeMs'],
  ['birthtime', 'birthtimeMs'],
]) {
  ObjectDefineProperty(Stats.prototype, prop, {
    configurable: true,
    get() {
      return new Date(Number(this[msProp]));
    },
  });
}

function Dirent(name, parentPath, type) {
  this.name = name;
  this.parentPath = parentPath;
  this.path = parentPath;
  this._type = type;
}

Dirent.prototype.isFile = function isFile() {
  return this._type === UV_DIRENT_FILE;
};
Dirent.prototype.isDirectory = function isDirectory() {
  return this._type === UV_DIRENT_DIR;
};
Dirent.prototype.isSymbolicLink = function isSymbolicLink() {
  return this._type === UV_DIRENT_LINK;
};
Dirent.prototype.isFIFO = function isFIFO() {
  return this._type === UV_DIRENT_FIFO;
};
Dirent.prototype.isSocket = function isSocket() {
  return this._type === UV_DIRENT_SOCKET;
};
Dirent.prototype.isCharacterDevice = function isCharacterDevice() {
  return this._type === UV_DIRENT_CHAR;
};
Dirent.prototype.isBlockDevice = function isBlockDevice() {
  return this._type === UV_DIRENT_BLOCK;
};

// Public synchronous fs API --------------------------------------------

function readFileSync(path, options) {
  const opts = getOptions(options, { encoding: null, flag: 'r' });
  const flag = stringToFlags(opts.flag, O_RDONLY);
  let target;
  if (typeof path === 'number') {
    target = validateFd(path);
  } else {
    target = validatePath(path);
  }
  const ab = binding.readFileSync(target, flag);
  const buf = Buffer.from(ab);
  if (opts.encoding !== undefined && opts.encoding !== null) {
    return buf.toString(opts.encoding);
  }
  return buf;
}

function _writeOrAppendFileSync(file, data, options, defaultFlag) {
  const opts = getOptions(options, {
    encoding: 'utf8',
    mode: 0o666,
    flag: defaultFlag,
  });
  const flag = stringToFlags(opts.flag, FLAGS_MAP[defaultFlag]);
  const mode = validateMode(opts.mode, 0o666);

  let buf;
  if (typeof data === 'string') {
    buf = Buffer.from(data, opts.encoding || 'utf8');
  } else if (ArrayBufferIsView(data)) {
    buf = data;
  } else {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'data',
      ['string', 'Buffer', 'TypedArray', 'DataView'],
      data
    );
  }

  let target;
  if (typeof file === 'number') {
    target = validateFd(file);
  } else {
    target = validatePath(file);
  }
  binding.writeFileSync(target, buf, 0, buf.byteLength, flag, mode);
}

function writeFileSync(file, data, options) {
  _writeOrAppendFileSync(file, data, options, 'w');
}

function appendFileSync(path, data, options) {
  _writeOrAppendFileSync(path, data, options, 'a');
}

function existsSync(path) {
  try {
    const valid = validatePath(path);
    return binding.existsSync(valid);
  } catch {
    return false;
  }
}

function accessSync(path, mode = F_OK) {
  const valid = validatePath(path);
  if (typeof mode !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE('mode', 'number', mode);
  }
  binding.accessSync(valid, mode);
}

function statSync(path, options) {
  const opts = getOptions(options, { bigint: false, throwIfNoEntry: true });
  const valid = validatePath(path);
  const vals = binding.statSync(
    valid,
    Boolean(opts.bigint),
    opts.throwIfNoEntry !== false
  );
  if (vals === undefined) return undefined;
  return new Stats(vals, Boolean(opts.bigint));
}

function lstatSync(path, options) {
  const opts = getOptions(options, { bigint: false, throwIfNoEntry: true });
  const valid = validatePath(path);
  const vals = binding.lstatSync(
    valid,
    Boolean(opts.bigint),
    opts.throwIfNoEntry !== false
  );
  if (vals === undefined) return undefined;
  return new Stats(vals, Boolean(opts.bigint));
}

function fstatSync(fd, options) {
  const opts = getOptions(options, { bigint: false });
  const validFd = validateFd(fd);
  const vals = binding.fstatSync(validFd, Boolean(opts.bigint));
  return new Stats(vals, Boolean(opts.bigint));
}

function readdirSync(path, options) {
  const opts = getOptions(options, {
    encoding: 'utf8',
    withFileTypes: false,
    recursive: false,
  });
  const valid = validatePath(path);
  const asBuffer = opts.encoding === 'buffer';
  const rows = binding.readdirSync(valid, Boolean(opts.recursive), asBuffer);
  const out = new Array(rows.length);
  for (let i = 0; i < rows.length; i++) {
    const [relName, entryName, parentPath, dtype] = rows[i];
    if (opts.withFileTypes) {
      const nameVal = asBuffer ? Buffer.from(entryName) : entryName;
      out[i] = new Dirent(nameVal, parentPath, dtype);
    } else if (asBuffer) {
      out[i] = Buffer.from(relName);
    } else if (opts.encoding && opts.encoding !== 'utf8' && opts.encoding !== 'utf-8') {
      out[i] = Buffer.from(relName, 'utf8').toString(opts.encoding);
    } else {
      out[i] = relName;
    }
  }
  return out;
}

function mkdirSync(path, options) {
  let recursive = false;
  let mode = 0o777;
  if (typeof options === 'number') {
    mode = validateMode(options, 0o777);
  } else if (options !== undefined && options !== null) {
    if (typeof options !== 'object') {
      throw new codes.ERR_INVALID_ARG_TYPE(
        'options',
        ['number', 'Object'],
        options
      );
    }
    recursive = Boolean(options.recursive);
    if (options.mode !== undefined) {
      mode = validateMode(options.mode, 0o777);
    }
  }
  const valid = validatePath(path);
  return binding.mkdirSync(valid, recursive, mode);
}

function mkdtempSync(prefix, options) {
  const opts = getOptions(options, { encoding: 'utf8' });
  const valid = validatePath(prefix, 'prefix');
  const created = binding.mkdtempSync(valid);
  if (opts.encoding === 'buffer') {
    return Buffer.from(created, 'utf8');
  }
  if (opts.encoding && opts.encoding !== 'utf8' && opts.encoding !== 'utf-8') {
    return Buffer.from(created, 'utf8').toString(opts.encoding);
  }
  return created;
}

function rmSync(path, options) {
  const opts = getOptions(options, { recursive: false, force: false });
  const valid = validatePath(path);
  binding.rmSync(valid, Boolean(opts.recursive), Boolean(opts.force));
}

function rmdirSync(path) {
  const valid = validatePath(path);
  binding.rmdirSync(valid);
}

function unlinkSync(path) {
  const valid = validatePath(path);
  binding.unlinkSync(valid);
}

function renameSync(oldPath, newPath) {
  const validOld = validatePath(oldPath, 'oldPath');
  const validNew = validatePath(newPath, 'newPath');
  binding.renameSync(validOld, validNew);
}

function copyFileSync(src, dest, mode = 0) {
  const validSrc = validatePath(src, 'src');
  const validDest = validatePath(dest, 'dest');
  if (typeof mode !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE('mode', 'number', mode);
  }
  binding.copyFileSync(validSrc, validDest, mode);
}

function _realpathImpl(path, options, native) {
  const opts = getOptions(options, { encoding: 'utf8' });
  const valid = validatePath(path);
  const resolved = binding.realpathSync(valid, native);
  if (opts.encoding === 'buffer') {
    return Buffer.from(resolved, 'utf8');
  }
  if (opts.encoding && opts.encoding !== 'utf8' && opts.encoding !== 'utf-8') {
    return Buffer.from(resolved, 'utf8').toString(opts.encoding);
  }
  return resolved;
}

function realpathSync(path, options) {
  return _realpathImpl(path, options, false);
}

realpathSync.native = function realpathSyncNative(path, options) {
  return _realpathImpl(path, options, true);
};

function readlinkSync(path, options) {
  const opts = getOptions(options, { encoding: 'utf8' });
  const valid = validatePath(path);
  const target = binding.readlinkSync(valid);
  if (opts.encoding === 'buffer') {
    return Buffer.from(target, 'utf8');
  }
  if (opts.encoding && opts.encoding !== 'utf8' && opts.encoding !== 'utf-8') {
    return Buffer.from(target, 'utf8').toString(opts.encoding);
  }
  return target;
}

function symlinkSync(target, path) {
  const validTarget = validatePath(target, 'target');
  const validPath = validatePath(path, 'path');
  binding.symlinkSync(validTarget, validPath);
}

function linkSync(existingPath, newPath) {
  const validExisting = validatePath(existingPath, 'existingPath');
  const validNew = validatePath(newPath, 'newPath');
  binding.linkSync(validExisting, validNew);
}

function chmodSync(path, mode) {
  const valid = validatePath(path);
  const m = validateMode(mode);
  if (m === undefined) {
    throw new codes.ERR_INVALID_ARG_TYPE('mode', 'number', mode);
  }
  binding.chmodSync(valid, m);
}

function toUnixTimestamp(time, name) {
  if (typeof time === 'number') {
    if (NumberIsNaN(time)) {
      throw new codes.ERR_INVALID_ARG_TYPE(name, ['number', 'string', 'Date'], time);
    }
    return time;
  }
  if (time instanceof Date) {
    const ms = time.getTime();
    if (NumberIsNaN(ms)) {
      throw new codes.ERR_INVALID_ARG_TYPE(name, ['number', 'string', 'Date'], time);
    }
    return ms / 1000;
  }
  if (typeof time === 'string') {
    const n = Number(time);
    if (!NumberIsNaN(n)) return n;
  }
  throw new codes.ERR_INVALID_ARG_TYPE(name, ['number', 'string', 'Date'], time);
}

function utimesSync(path, atime, mtime) {
  const valid = validatePath(path);
  const at = toUnixTimestamp(atime, 'atime');
  const mt = toUnixTimestamp(mtime, 'mtime');
  binding.utimesSync(valid, at, mt);
}

function truncateSync(path, len = 0) {
  if (typeof path === 'number') {
    return ftruncateSync(path, len);
  }
  const valid = validatePath(path);
  if (typeof len !== 'number' || !NumberIsInteger(len)) {
    throw new codes.ERR_INVALID_ARG_TYPE('len', 'number', len);
  }
  binding.truncateSync(valid, len < 0 ? 0 : len);
}

function ftruncateSync(fd, len = 0) {
  const validFd = validateFd(fd);
  if (typeof len !== 'number' || !NumberIsInteger(len)) {
    throw new codes.ERR_INVALID_ARG_TYPE('len', 'number', len);
  }
  binding.ftruncateSync(validFd, len < 0 ? 0 : len);
}

function openSync(path, flags = 'r', mode = 0o666) {
  const valid = validatePath(path);
  const f = stringToFlags(flags, O_RDONLY);
  const m = validateMode(mode, 0o666);
  return binding.openSync(valid, f, m);
}

function closeSync(fd) {
  binding.closeSync(validateFd(fd));
}

function fsyncSync(fd) {
  binding.fsyncSync(validateFd(fd));
}

function readSync(fd, buffer, offsetOrOpts, length, position) {
  const validFd = validateFd(fd);
  if (!ArrayBufferIsView(buffer)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'buffer',
      ['Buffer', 'TypedArray', 'DataView'],
      buffer
    );
  }
  let offset = 0;
  let len = buffer.byteLength;
  let pos = null;
  if (offsetOrOpts !== null && typeof offsetOrOpts === 'object') {
    offset = offsetOrOpts.offset === undefined ? 0 : offsetOrOpts.offset;
    len =
      offsetOrOpts.length === undefined
        ? buffer.byteLength - offset
        : offsetOrOpts.length;
    pos = offsetOrOpts.position === undefined ? null : offsetOrOpts.position;
  } else {
    offset = offsetOrOpts === undefined ? 0 : offsetOrOpts;
    len = length === undefined ? buffer.byteLength - offset : length;
    pos = position === undefined ? null : position;
  }
  if (typeof offset !== 'number' || !NumberIsInteger(offset) || offset < 0 || offset > buffer.byteLength) {
    throw new codes.ERR_OUT_OF_RANGE('offset', `>= 0 and <= ${buffer.byteLength}`, offset);
  }
  if (typeof len !== 'number' || !NumberIsInteger(len) || len < 0 || len > buffer.byteLength - offset) {
    throw new codes.ERR_OUT_OF_RANGE('length', `>= 0 and <= ${buffer.byteLength - offset}`, len);
  }
  if (len === 0) return 0;
  return binding.readSync(validFd, buffer, offset, len, pos);
}

function writeSync(fd, buffer, offsetOrPos, lengthOrEnc, position) {
  const validFd = validateFd(fd);
  if (typeof buffer === 'string') {
    const pos =
      offsetOrPos === undefined || offsetOrPos === null ? null : offsetOrPos;
    const enc = lengthOrEnc === undefined ? 'utf8' : lengthOrEnc;
    const encoded = Buffer.from(buffer, enc);
    if (encoded.byteLength === 0) return 0;
    return binding.writeSync(validFd, encoded, 0, encoded.byteLength, pos);
  }
  if (!ArrayBufferIsView(buffer)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'buffer',
      ['Buffer', 'TypedArray', 'DataView', 'string'],
      buffer
    );
  }
  let offset = 0;
  let len = buffer.byteLength;
  let pos = null;
  if (offsetOrPos !== null && typeof offsetOrPos === 'object') {
    offset = offsetOrPos.offset === undefined ? 0 : offsetOrPos.offset;
    len =
      offsetOrPos.length === undefined
        ? buffer.byteLength - offset
        : offsetOrPos.length;
    pos = offsetOrPos.position === undefined ? null : offsetOrPos.position;
  } else {
    offset = offsetOrPos === undefined ? 0 : offsetOrPos;
    len = lengthOrEnc === undefined ? buffer.byteLength - offset : lengthOrEnc;
    pos = position === undefined ? null : position;
  }
  if (typeof offset !== 'number' || !NumberIsInteger(offset) || offset < 0 || offset > buffer.byteLength) {
    throw new codes.ERR_OUT_OF_RANGE('offset', `>= 0 and <= ${buffer.byteLength}`, offset);
  }
  if (typeof len !== 'number' || !NumberIsInteger(len) || len < 0 || len > buffer.byteLength - offset) {
    throw new codes.ERR_OUT_OF_RANGE('length', `>= 0 and <= ${buffer.byteLength - offset}`, len);
  }
  if (len === 0) return 0;
  return binding.writeSync(validFd, buffer, offset, len, pos);
}

// Public asynchronous fs API -------------------------------------------

const {
  parseReadArgs,
  parseWriteArgs,
  schedule,
  scheduleAbortable,
  validateCallback,
  validateSymlinkType,
} = require('internal/fs/utils');
const { setImmediate: fsSetImmediate } = require('internal/timers/main');
const { Promise: GlobalPromise, Symbol: GlobalSymbol } = globalThis;
const SymbolFor = GlobalSymbol.for;

function _validateFileData(data) {
  if (typeof data !== 'string' && !ArrayBufferIsView(data)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'data',
      ['string', 'Buffer', 'TypedArray', 'DataView'],
      data
    );
  }
}

function readFile(path, options, callback) {
  if (typeof options === 'function') {
    callback = options;
    options = undefined;
  } else {
    callback = callback || options;
  }
  validateCallback(callback);
  const opts = getOptions(options, { encoding: null, flag: 'r' });
  stringToFlags(opts.flag, O_RDONLY);
  if (typeof path === 'number') validateFd(path);
  else validatePath(path);
  scheduleAbortable(() => readFileSync(path, options), options, callback);
}

function writeFile(file, data, options, callback) {
  if (typeof options === 'function') {
    callback = options;
    options = undefined;
  } else {
    callback = callback || options;
  }
  validateCallback(callback);
  const opts = getOptions(options, { encoding: 'utf8', mode: 0o666, flag: 'w' });
  stringToFlags(opts.flag, FLAGS_MAP.w);
  validateMode(opts.mode, 0o666);
  _validateFileData(data);
  if (typeof file === 'number') validateFd(file);
  else validatePath(file);
  scheduleAbortable(() => writeFileSync(file, data, options), options, callback);
}

function appendFile(path, data, options, callback) {
  if (typeof options === 'function') {
    callback = options;
    options = undefined;
  } else {
    callback = callback || options;
  }
  validateCallback(callback);
  const opts = getOptions(options, { encoding: 'utf8', mode: 0o666, flag: 'a' });
  stringToFlags(opts.flag, FLAGS_MAP.a);
  validateMode(opts.mode, 0o666);
  _validateFileData(data);
  if (typeof path === 'number') validateFd(path);
  else validatePath(path);
  scheduleAbortable(() => appendFileSync(path, data, options), options, callback);
}

function exists(path, callback) {
  validateCallback(callback);
  fsSetImmediate(() => {
    callback(existsSync(path));
  });
}

ObjectDefineProperty(exists, SymbolFor('nodejs.util.promisify.custom'), {
  value: (path) =>
    new GlobalPromise((resolve) => {
      exists(path, resolve);
    }),
});

function access(path, mode, callback) {
  if (typeof mode === 'function') {
    callback = mode;
    mode = F_OK;
  }
  validateCallback(callback);
  validatePath(path);
  if (mode === undefined) mode = F_OK;
  if (typeof mode !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE('mode', 'number', mode);
  }
  schedule(() => accessSync(path, mode), callback);
}

function stat(path, options, callback) {
  if (typeof options === 'function') {
    callback = options;
    options = undefined;
  }
  validateCallback(callback);
  getOptions(options, { bigint: false, throwIfNoEntry: true });
  validatePath(path);
  schedule(() => statSync(path, options), callback);
}

function lstat(path, options, callback) {
  if (typeof options === 'function') {
    callback = options;
    options = undefined;
  }
  validateCallback(callback);
  getOptions(options, { bigint: false, throwIfNoEntry: true });
  validatePath(path);
  schedule(() => lstatSync(path, options), callback);
}

function fstat(fd, options, callback) {
  if (typeof options === 'function') {
    callback = options;
    options = undefined;
  }
  validateCallback(callback);
  getOptions(options, { bigint: false });
  validateFd(fd);
  schedule(() => fstatSync(fd, options), callback);
}

function readdir(path, options, callback) {
  if (typeof options === 'function') {
    callback = options;
    options = undefined;
  }
  validateCallback(callback);
  getOptions(options, { encoding: 'utf8', withFileTypes: false, recursive: false });
  validatePath(path);
  schedule(() => readdirSync(path, options), callback);
}

function mkdir(path, options, callback) {
  if (typeof options === 'function') {
    callback = options;
    options = undefined;
  }
  validateCallback(callback);
  if (typeof options === 'number') {
    validateMode(options, 0o777);
  } else if (options !== undefined && options !== null) {
    if (typeof options !== 'object') {
      throw new codes.ERR_INVALID_ARG_TYPE('options', ['number', 'Object'], options);
    }
    if (options.mode !== undefined) validateMode(options.mode, 0o777);
  }
  validatePath(path);
  schedule(() => mkdirSync(path, options), callback);
}

function mkdtemp(prefix, options, callback) {
  if (typeof options === 'function') {
    callback = options;
    options = undefined;
  }
  validateCallback(callback);
  getOptions(options, { encoding: 'utf8' });
  validatePath(prefix, 'prefix');
  schedule(() => mkdtempSync(prefix, options), callback);
}

function rm(path, options, callback) {
  if (typeof options === 'function') {
    callback = options;
    options = undefined;
  }
  validateCallback(callback);
  getOptions(options, { recursive: false, force: false });
  validatePath(path);
  schedule(() => rmSync(path, options), callback);
}

function rmdir(path, options, callback) {
  if (typeof options === 'function') {
    callback = options;
    options = undefined;
  }
  validateCallback(callback);
  validatePath(path);
  schedule(() => rmdirSync(path), callback);
}

function unlink(path, callback) {
  validateCallback(callback);
  validatePath(path);
  schedule(() => unlinkSync(path), callback);
}

function rename(oldPath, newPath, callback) {
  validateCallback(callback);
  validatePath(oldPath, 'oldPath');
  validatePath(newPath, 'newPath');
  schedule(() => renameSync(oldPath, newPath), callback);
}

function copyFile(src, dest, mode, callback) {
  if (typeof mode === 'function') {
    callback = mode;
    mode = 0;
  }
  validateCallback(callback);
  validatePath(src, 'src');
  validatePath(dest, 'dest');
  if (mode === undefined) mode = 0;
  if (typeof mode !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE('mode', 'number', mode);
  }
  schedule(() => copyFileSync(src, dest, mode), callback);
}

function realpath(path, options, callback) {
  if (typeof options === 'function') {
    callback = options;
    options = undefined;
  }
  validateCallback(callback);
  getOptions(options, { encoding: 'utf8' });
  validatePath(path);
  schedule(() => realpathSync(path, options), callback);
}

realpath.native = function realpathNative(path, options, callback) {
  if (typeof options === 'function') {
    callback = options;
    options = undefined;
  }
  validateCallback(callback);
  getOptions(options, { encoding: 'utf8' });
  validatePath(path);
  schedule(() => realpathSync.native(path, options), callback);
};

function readlink(path, options, callback) {
  if (typeof options === 'function') {
    callback = options;
    options = undefined;
  }
  validateCallback(callback);
  getOptions(options, { encoding: 'utf8' });
  validatePath(path);
  schedule(() => readlinkSync(path, options), callback);
}

function symlink(target, path, type, callback) {
  if (typeof type === 'function') {
    callback = type;
    type = undefined;
  }
  validateCallback(callback);
  validateSymlinkType(type);
  validatePath(target, 'target');
  validatePath(path, 'path');
  schedule(() => symlinkSync(target, path), callback);
}

function link(existingPath, newPath, callback) {
  validateCallback(callback);
  validatePath(existingPath, 'existingPath');
  validatePath(newPath, 'newPath');
  schedule(() => linkSync(existingPath, newPath), callback);
}

function chmod(path, mode, callback) {
  validateCallback(callback);
  validatePath(path);
  const m = validateMode(mode);
  if (m === undefined) {
    throw new codes.ERR_INVALID_ARG_TYPE('mode', 'number', mode);
  }
  schedule(() => chmodSync(path, mode), callback);
}

function utimes(path, atime, mtime, callback) {
  validateCallback(callback);
  validatePath(path);
  toUnixTimestamp(atime, 'atime');
  toUnixTimestamp(mtime, 'mtime');
  schedule(() => utimesSync(path, atime, mtime), callback);
}

function truncate(path, len, callback) {
  if (typeof len === 'function') {
    callback = len;
    len = 0;
  }
  validateCallback(callback);
  if (typeof path === 'number') {
    validateFd(path);
  } else {
    validatePath(path);
  }
  if (len === undefined) len = 0;
  if (typeof len !== 'number' || !NumberIsInteger(len)) {
    throw new codes.ERR_INVALID_ARG_TYPE('len', 'number', len);
  }
  schedule(() => truncateSync(path, len), callback);
}

function ftruncate(fd, len, callback) {
  if (typeof len === 'function') {
    callback = len;
    len = 0;
  }
  validateCallback(callback);
  validateFd(fd);
  if (len === undefined) len = 0;
  if (typeof len !== 'number' || !NumberIsInteger(len)) {
    throw new codes.ERR_INVALID_ARG_TYPE('len', 'number', len);
  }
  schedule(() => ftruncateSync(fd, len), callback);
}

function open(path, flags, mode, callback) {
  if (arguments.length < 3) {
    callback = flags;
    flags = 'r';
    mode = 0o666;
  } else if (typeof mode === 'function') {
    callback = mode;
    mode = 0o666;
  }
  validateCallback(callback);
  validatePath(path);
  if (flags === undefined) flags = 'r';
  if (mode === undefined) mode = 0o666;
  stringToFlags(flags, O_RDONLY);
  validateMode(mode, 0o666);
  schedule(() => openSync(path, flags, mode), callback);
}

function defaultCloseCallback(err) {
  if (err != null) throw err;
}

function close(fd, callback) {
  if (callback === undefined) {
    callback = defaultCloseCallback;
  } else {
    validateCallback(callback);
  }
  validateFd(fd);
  schedule(() => closeSync(fd), callback);
}

function fsync(fd, callback) {
  validateCallback(callback);
  validateFd(fd);
  schedule(() => fsyncSync(fd), callback);
}

function read(fd, bufferOrOpts, offsetOrOpts, length, position, callback) {
  const validFd = validateFd(fd);
  const parsed = parseReadArgs(
    bufferOrOpts,
    offsetOrOpts,
    length,
    position,
    callback,
    true
  );
  fsSetImmediate(() => {
    let bytesRead;
    try {
      bytesRead = readSync(
        validFd,
        parsed.buffer,
        parsed.offset,
        parsed.length,
        parsed.position
      );
    } catch (err) {
      parsed.callback(err, 0, parsed.buffer);
      return;
    }
    parsed.callback(null, bytesRead, parsed.buffer);
  });
}

function write(fd, data, offsetOrPosOrOpts, lengthOrEnc, position, callback) {
  const validFd = validateFd(fd);
  const parsed = parseWriteArgs(
    data,
    offsetOrPosOrOpts,
    lengthOrEnc,
    position,
    callback,
    true
  );
  fsSetImmediate(() => {
    let written;
    try {
      if (parsed.isString) {
        written = writeSync(
          validFd,
          parsed.data,
          parsed.position,
          parsed.encoding
        );
      } else {
        written = writeSync(
          validFd,
          parsed.data,
          parsed.offset,
          parsed.length,
          parsed.position
        );
      }
    } catch (err) {
      parsed.callback(err, 0, parsed.data);
      return;
    }
    parsed.callback(null, written, parsed.data);
  });
}

module.exports = {
  Dirent,
  Stats,
  access,
  accessSync,
  appendFile,
  appendFileSync,
  chmod,
  chmodSync,
  close,
  closeSync,
  constants,
  copyFile,
  copyFileSync,
  exists,
  existsSync,
  fstat,
  fstatSync,
  fsync,
  fsyncSync,
  ftruncate,
  ftruncateSync,
  link,
  linkSync,
  lstat,
  lstatSync,
  mkdir,
  mkdirSync,
  mkdtemp,
  mkdtempSync,
  open,
  openSync,
  read,
  readFile,
  readFileSync,
  readSync,
  readdir,
  readdirSync,
  readlink,
  readlinkSync,
  realpath,
  realpathSync,
  rename,
  renameSync,
  rm,
  rmSync,
  rmdir,
  rmdirSync,
  stat,
  statSync,
  symlink,
  symlinkSync,
  truncate,
  truncateSync,
  unlink,
  unlinkSync,
  utimes,
  utimesSync,
  write,
  writeFile,
  writeFileSync,
  writeSync,
};

ObjectDefineProperty(module.exports, 'promises', {
  configurable: true,
  enumerable: true,
  get() {
    return require('fs/promises');
  },
});

// js-node-streams.
module.exports._validatePath = validatePath;

function lazyStreams() {
  return require('internal/fs/streams');
}

module.exports.createReadStream = function createReadStream(path, options) {
  return lazyStreams().createReadStream(path, options);
};

module.exports.createWriteStream = function createWriteStream(path, options) {
  return lazyStreams().createWriteStream(path, options);
};

ObjectDefineProperty(module.exports, 'ReadStream', {
  configurable: true,
  enumerable: true,
  get() {
    return lazyStreams().ReadStream;
  },
});

ObjectDefineProperty(module.exports, 'WriteStream', {
  configurable: true,
  enumerable: true,
  get() {
    return lazyStreams().WriteStream;
  },
});
