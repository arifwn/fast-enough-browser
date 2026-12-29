// Node's `tty` module: isatty, ReadStream, WriteStream, color depth, and cursor helpers.
'use strict';

const Readable = require('internal/streams/readable');
const Writable = require('internal/streams/writable');
const { codes } = require('internal/errors');
const ttyBinding = internalBinding('tty');
const host = internalBinding('host');

const {
  Error, Number, Object, String, Symbol, Uint8Array,
} = globalThis;
const { isInteger: NumberIsInteger, isNaN: NumberIsNaN, MAX_SAFE_INTEGER } = Number;
const { hasOwn, setPrototypeOf: ObjectSetPrototypeOf } = Object;
const { isView: ArrayBufferIsView } = ArrayBuffer;
const { fromCodePoint } = String;

const kFd = Symbol('kFd');

const COLORS_2 = 1;
const COLORS_16 = 4;
const COLORS_256 = 8;
const COLORS_16m = 24;

const TERM_ENVS = {
  eterm: COLORS_16,
  cons25: COLORS_16,
  console: COLORS_16,
  cygwin: COLORS_16,
  dtterm: COLORS_16,
  gnome: COLORS_16,
  interix: COLORS_2,
  jfbterm: COLORS_16,
  konsole: COLORS_16,
  putty: COLORS_16,
  st: COLORS_16,
  'xterm-kitty': COLORS_16m,
};

const TERM_ENVS_REG_EXP = [
  /^ansi/,
  /^linux/,
  /^rxvt/,
  /^screen/,
  /^vt100/,
  /^vt220/,
  /^xterm/,
  /color/,
  /ansi/,
];

const CI_ENVS_MAP = [
  ['TRAVIS', COLORS_256],
  ['CIRCLECI', COLORS_16m],
  ['APPVEYOR', COLORS_256],
  ['GITLAB_CI', COLORS_256],
  ['GITHUB_ACTIONS', COLORS_16m],
  ['BUILDKITE', COLORS_256],
  ['DRONE', COLORS_256],
  ['GITEA_ACTIONS', COLORS_16m],
];

let osRelease;
let warned = false;
let exitHookRegistered = false;

function warnOnDeactivatedColors(env) {
  if (warned) return;
  let reason = '';
  if (env.NODE_DISABLE_COLORS !== undefined && env.NODE_DISABLE_COLORS !== '') {
    reason = "The 'NODE_DISABLE_COLORS'";
  }
  if (env.NO_COLOR !== undefined && env.NO_COLOR !== '') {
    reason = reason ? `${reason} and 'NO_COLOR'` : "The 'NO_COLOR'";
  }
  if (reason) {
    warned = true;
    require('process').emitWarning(
      `${reason} env is ignored due to the 'FORCE_COLOR' env being set.`
    );
  }
}

function getColorDepth(env) {
  if (env === undefined) {
    env = require('process').env;
  }

  if (env.FORCE_COLOR !== undefined) {
    switch (env.FORCE_COLOR) {
      case '':
      case '1':
      case 'true':
        warnOnDeactivatedColors(env);
        return COLORS_16;
      case '2':
        warnOnDeactivatedColors(env);
        return COLORS_256;
      case '3':
        warnOnDeactivatedColors(env);
        return COLORS_16m;
      default:
        return COLORS_2;
    }
  }

  if (
    (env.NODE_DISABLE_COLORS !== undefined && env.NODE_DISABLE_COLORS !== '') ||
    (env.NO_COLOR !== undefined && env.NO_COLOR !== '') ||
    env.TERM === 'dumb'
  ) {
    return COLORS_2;
  }

  if (host.platform === 'win32') {
    if (osRelease === undefined) {
      osRelease = require('os').release().split('.', 3);
    }
    if (+osRelease[0] >= 10) {
      const build = +osRelease[2];
      if (build >= 14931) return COLORS_16m;
      if (build >= 10586) return COLORS_256;
    }
    return COLORS_16;
  }

  if (env.TMUX) {
    return COLORS_16m;
  }

  if (hasOwn(env, 'TF_BUILD') && hasOwn(env, 'AGENT_NAME')) {
    return COLORS_16;
  }

  if (hasOwn(env, 'CI')) {
    for (let i = 0; i < CI_ENVS_MAP.length; i++) {
      const [envName, colors] = CI_ENVS_MAP[i];
      if (hasOwn(env, envName)) return colors;
    }
    if (env.CI_NAME === 'codeship') return COLORS_256;
    return COLORS_2;
  }

  if ('TEAMCITY_VERSION' in env) {
    return /^(9\.(0*[1-9]\d*)\.|\d{2,}\.)/.test(env.TEAMCITY_VERSION)
      ? COLORS_16
      : COLORS_2;
  }

  switch (env.TERM_PROGRAM) {
    case 'iTerm.app':
      if (!env.TERM_PROGRAM_VERSION || /^[0-2]\./.test(env.TERM_PROGRAM_VERSION)) {
        return COLORS_256;
      }
      return COLORS_16m;
    case 'HyperTerm':
    case 'MacTerm':
      return COLORS_16m;
    case 'Apple_Terminal':
      return COLORS_256;
  }

  if (env.COLORTERM === 'truecolor' || env.COLORTERM === '24bit') {
    return COLORS_16m;
  }

  if (env.TERM) {
    if (/truecolor/.test(env.TERM)) {
      return COLORS_16m;
    }
    if (/^xterm-256/.test(env.TERM)) {
      return COLORS_256;
    }
    const termEnv = env.TERM.toLowerCase();
    if (hasOwn(TERM_ENVS, termEnv)) {
      return TERM_ENVS[termEnv];
    }
    for (let i = 0; i < TERM_ENVS_REG_EXP.length; i++) {
      if (TERM_ENVS_REG_EXP[i].test(termEnv)) {
        return COLORS_16;
      }
    }
  }

  if (env.COLORTERM) {
    return COLORS_16;
  }
  return COLORS_2;
}

function validateFd(fd) {
  if (typeof fd !== 'number' || !NumberIsInteger(fd) || fd < 0 || fd > 2147483647) {
    throw new codes.ERR_INVALID_FD(fd);
  }
}

function ttyInitFailed() {
  const err = new codes.ERR_TTY_INIT_FAILED(
    'uv_tty_init returned EINVAL (invalid argument)'
  );
  err.name = 'SystemError';
  err.errno = -22;
  err.syscall = 'uv_tty_init';
  err.info = {
    errno: -22,
    code: 'EINVAL',
    message: 'invalid argument',
    syscall: 'uv_tty_init',
  };
  return err;
}

function checkCallback(callback) {
  if (callback !== undefined && typeof callback !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE('callback', 'function', callback);
  }
}

function decodeUtf8(bytes) {
  let text = '';
  for (let i = 0; i < bytes.length; i++) {
    const first = bytes[i];
    let need = first < 0x80 ? 0 : first < 0xc2 ? -1 : first < 0xe0 ? 1
      : first < 0xf0 ? 2 : first < 0xf5 ? 3 : -1;
    let code = need <= 0 ? first : first & (0x3f >> need);
    if (need < 0) code = 0xfffd;
    for (; need > 0; need--) {
      const next = bytes[i + 1];
      if (next === undefined || (next & 0xc0) !== 0x80) {
        code = 0xfffd;
        break;
      }
      code = (code << 6) | (next & 0x3f);
      i++;
    }
    text += fromCodePoint(code > 0x10ffff ? 0xfffd : code);
  }
  return text;
}

function isatty(fd) {
  return NumberIsInteger(fd) && fd >= 0 && fd <= 2147483647 && ttyBinding.isatty(fd);
}

// Hook for reading a TTY fd on demand (uses fs.read in a setImmediate turn
// until the loop's I/O phase lands).
function readTtyFd(fd, size, callback) {
  const fs = require('fs');
  const { Buffer } = require('buffer');
  const buf = Buffer.allocUnsafe(size);
  fs.read(fd, buf, 0, size, null, (err, bytesRead) => {
    callback(err, bytesRead, buf);
  });
}

class ReadStream extends Readable {
  constructor(fd, options) {
    validateFd(fd);
    if (!ttyBinding.isatty(fd)) {
      throw ttyInitFailed();
    }
    super({ autoDestroy: false, ...options });
    this[kFd] = fd;
    this.isTTY = true;
    this.isRaw = false;
    this.rawMode = false;
  }

  _read(size) {
    readTtyFd(this[kFd], size, (err, bytesRead, buf) => {
      if (err) {
        if (err.code === 'EAGAIN' || err.code === 'EWOULDBLOCK') {
          require('internal/timers/main').setImmediate(() => this._read(size));
          return;
        }
        this.destroy(err);
        return;
      }
      if (bytesRead === 0) {
        this.push(null);
      } else {
        this.push(buf.subarray(0, bytesRead));
      }
    });
  }

  setRawMode(mode) {
    let rawMode;
    if (mode === 'io' || mode === 'raw') {
      rawMode = mode;
    } else if (typeof mode === 'string') {
      throw new codes.ERR_INVALID_ARG_VALUE(
        'mode', mode, "must be true, false, 'raw', or 'io'"
      );
    } else {
      rawMode = mode ? 'raw' : false;
    }
    const ttyMode = rawMode === 'io' ? 2 : rawMode === 'raw' ? 1 : 0;
    if (ttyMode !== 0 && !exitHookRegistered) {
      exitHookRegistered = true;
      require('process').on('exit', () => ttyBinding.restoreAll());
    }
    const errCode = ttyBinding.setRawMode(this[kFd], ttyMode);
    if (errCode) {
      const err = new Error(`setRawMode failed with errno ${errCode}`);
      err.errno = -errCode;
      err.syscall = 'setRawMode';
      this.emit('error', err);
      return this;
    }
    this.isRaw = rawMode !== false;
    this.rawMode = rawMode;
    return this;
  }
}

class WriteStream extends Writable {
  constructor(fd, options) {
    validateFd(fd);
    if (!ttyBinding.isatty(fd)) {
      throw ttyInitFailed();
    }
    super({ decodeStrings: false, autoDestroy: false, ...options });
    this[kFd] = fd;
    this._refreshSize();
  }

  _refreshSize() {
    const size = ttyBinding.getWindowSize(this[kFd]);
    this.columns = size[0];
    this.rows = size[1];
  }

  getWindowSize() {
    return [this.columns, this.rows];
  }

  getColorDepth(env) {
    return getColorDepth(env);
  }

  hasColors(count, env) {
    if (
      env === undefined &&
      (count === undefined || (typeof count === 'object' && count !== null))
    ) {
      env = count;
      count = 16;
    } else {
      if (typeof count !== 'number') {
        throw new codes.ERR_INVALID_ARG_TYPE('count', 'number', count);
      }
      if (!NumberIsInteger(count)) {
        throw new codes.ERR_OUT_OF_RANGE('count', 'an integer', count);
      }
      if (count < 2 || count > MAX_SAFE_INTEGER) {
        throw new codes.ERR_OUT_OF_RANGE(
          'count', `>= 2 && <= ${MAX_SAFE_INTEGER}`, count
        );
      }
    }
    return count <= 2 ** getColorDepth(env);
  }

  _write(chunk, encoding, callback) {
    let text = chunk;
    if (typeof chunk !== 'string') {
      if (!ArrayBufferIsView(chunk)) {
        callback(new codes.ERR_INVALID_ARG_TYPE(
          'chunk', ['string', 'Buffer', 'TypedArray', 'DataView'], chunk
        ));
        return;
      }
      text = decodeUtf8(new Uint8Array(chunk.buffer, chunk.byteOffset, chunk.byteLength));
    }
    ttyBinding.write(this[kFd], text);
    callback();
  }

  _final(callback) {
    ttyBinding.flush(this[kFd]);
    callback();
  }

  clearLine(dir, callback) {
    checkCallback(callback);
    if (this === null || this === undefined) {
      if (typeof callback === 'function') require('process').nextTick(callback, null);
      return true;
    }
    const seq = dir < 0 ? '\x1b[1K' : dir > 0 ? '\x1b[0K' : '\x1b[2K';
    return this.write(seq, callback);
  }

  clearScreenDown(callback) {
    checkCallback(callback);
    if (this === null || this === undefined) {
      if (typeof callback === 'function') require('process').nextTick(callback, null);
      return true;
    }
    return this.write('\x1b[0J', callback);
  }

  cursorTo(x, y, callback) {
    checkCallback(callback);
    if (typeof y === 'function') {
      callback = y;
      y = undefined;
    }
    if (NumberIsNaN(x)) throw new codes.ERR_INVALID_ARG_VALUE('x', x);
    if (NumberIsNaN(y)) throw new codes.ERR_INVALID_ARG_VALUE('y', y);
    if (this == null || (typeof x !== 'number' && typeof y !== 'number')) {
      if (typeof callback === 'function') require('process').nextTick(callback, null);
      return true;
    }
    if (typeof x !== 'number') {
      throw new codes.ERR_INVALID_CURSOR_POS();
    }
    const seq = typeof y !== 'number' ? `\x1b[${x + 1}G` : `\x1b[${y + 1};${x + 1}H`;
    return this.write(seq, callback);
  }

  moveCursor(dx, dy, callback) {
    checkCallback(callback);
    if (this == null || !(dx || dy)) {
      if (typeof callback === 'function') require('process').nextTick(callback, null);
      return true;
    }
    let data = '';
    if (dx < 0) data += `\x1b[${-dx}D`;
    else if (dx > 0) data += `\x1b[${dx}C`;
    if (dy < 0) data += `\x1b[${-dy}A`;
    else if (dy > 0) data += `\x1b[${dy}B`;
    return this.write(data, callback);
  }
}

WriteStream.prototype.isTTY = true;

module.exports = {
  isatty,
  ReadStream,
  WriteStream,
};
