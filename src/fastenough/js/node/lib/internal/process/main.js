// The process object: an EventEmitter, with the functions the event loop
// calls (`hooks` at the end).
'use strict';

const binding = internalBinding('process');
const stdio = internalBinding('stdio');
const EventEmitter = require('events');
const { codes } = require('internal/errors');
const registry = require('internal/process/registry');

const { apply } = Reflect;
const {
  defineProperty, defineProperties, keys: ObjectKeys, setPrototypeOf, freeze,
} = Object;
// Taken now: the program may replace them later.
const {
  Error, TypeError, String, BigInt, Proxy, Uint8Array, Symbol,
} = globalThis;
const { isInteger } = Number;
const { isArray } = Array;
const { isView } = ArrayBuffer;
const { fromCodePoint } = String;
const { captureStackTrace } = Error;

function invalid(name, expected, value) {
  return new codes.ERR_INVALID_ARG_TYPE(name, expected, value);
}

function checkCallback(callback) {
  if (typeof callback !== 'function') {
    throw invalid('callback', 'function', callback);
  }
}

// nextTick ---------------------------------------------------------------

let ticks = [];
let nextIndex = 0;

function nextTick(callback, ...args) {
  checkCallback(callback);
  ticks[ticks.length] = { callback, args };
}

// Run by the loop. A tick that throws leaves the rest queued.
function runTicks() {
  while (nextIndex < ticks.length) {
    const tick = ticks[nextIndex];
    ticks[nextIndex] = undefined;
    nextIndex++;
    apply(tick.callback, undefined, tick.args);
  }
  ticks = [];
  nextIndex = 0;
}

// process ----------------------------------------------------------------

function process() {}
setPrototypeOf(process.prototype, EventEmitter.prototype);
setPrototypeOf(process, EventEmitter);
const self = new process();
EventEmitter.call(self);

function env() {
  const target = {};
  const keys = binding.envKeys;
  for (let i = 0; i < keys.length; i++) target[keys[i]] = binding.env(keys[i]);
  const put = (key, value) => {
    if (typeof key === 'symbol' || typeof value === 'symbol') {
      throw new TypeError('Cannot convert a Symbol value to a string');
    }
    const text = String(value);
    binding.setEnv(key, text);
    return text;
  };
  return new Proxy(target, {
    set(object, key, value) {
      object[key] = put(key, value);
      return true;
    },
    defineProperty(object, key, descriptor) {
      object[key] = put(key, descriptor.value);
      return true;
    },
    deleteProperty(object, key) {
      if (typeof key === 'string') binding.deleteEnv(key);
      delete object[key];
      return true;
    },
  });
}

// An exit code as Node takes it: an integer, or a string of one.
function checkCode(code) {
  if (code === null || code === undefined) return code;
  if (typeof code === 'string' && code !== '' && isInteger(+code)) {
    return +code;
  }
  if (typeof code !== 'number') throw invalid('code', 'number', code);
  if (!isInteger(code)) {
    throw new codes.ERR_OUT_OF_RANGE('code', 'an integer', code);
  }
  return code;
}

let exitCode;
let exiting = false;

function emitExit(code) {
  if (exiting) return;
  exiting = true;
  self._exiting = true;
  self.emit('exit', code);
}

function exit(code) {
  if (arguments.length) self.exitCode = code;
  if (!exiting) {
    exiting = true;
    self._exiting = true;
    self.emit('exit', exitCode ?? 0);
  }
  binding.exit(exitCode ?? 0);
}

function hrtime(previous) {
  let seconds = binding.hrtimeSeconds();
  let nanoseconds = binding.hrtimeNanoseconds();
  if (previous !== undefined) {
    if (!isArray(previous)) throw invalid('time', 'Array', previous);
    seconds -= previous[0];
    nanoseconds -= previous[1];
    if (nanoseconds < 0) {
      seconds--;
      nanoseconds += 1e9;
    }
  }
  return [seconds, nanoseconds];
}
hrtime.bigint = () => BigInt(binding.hrtimeText());

function memoryUsage() {
  return {
    rss: binding.rss(), heapTotal: 0, heapUsed: 0, external: 0,
    arrayBuffers: 0,
  };
}
memoryUsage.rss = () => binding.rss();

// Warnings ---------------------------------------------------------------

let hinted = false;

function printWarning(warning) {
  if (binding.env('NODE_NO_WARNINGS') === '1') return;
  const deprecation = warning.name === 'DeprecationWarning';
  if (deprecation && self.noDeprecation) return;
  let text = `(node:${binding.pid}) `;
  if (warning.code) text += `[${warning.code}] `;
  text += warning.toString();
  if (typeof warning.detail === 'string') text += `\n${warning.detail}`;
  if (!hinted) {
    hinted = true;
    const flag = deprecation ? '--trace-deprecation' : '--trace-warnings';
    text += `\n(Use \`node ${flag} ...\` to show where the warning was created)`;
  }
  self.stderr.write(`${text}\n`);
}

function emitWarning(warning, type, code, constructor) {
  let detail;
  if (type !== null && typeof type === 'object' && !isArray(type)) {
    ({ type, code, detail } = type);
  } else {
    if (typeof type === 'function') {
      constructor = type;
      type = undefined;
      code = undefined;
    }
    if (typeof code === 'function') {
      constructor = code;
      code = undefined;
    }
  }
  if (type !== undefined && typeof type !== 'string') {
    throw invalid('type', 'string', type);
  }
  if (code !== undefined && typeof code !== 'string') {
    throw invalid('code', 'string', code);
  }
  if (typeof warning === 'string') {
    const error = new Error(warning);
    error.name = String(type || 'Warning');
    if (code !== undefined) error.code = code;
    if (detail !== undefined) error.detail = detail;
    captureStackTrace(error, constructor || emitWarning);
    warning = error;
  } else if (!(warning instanceof Error)) {
    throw invalid('warning', ['Error', 'string'], warning);
  }
  if (warning.name === 'DeprecationWarning' && self.noDeprecation) return;
  nextTick(() => self.emit('warning', warning));
}

// Streams ----------------------------------------------------------------

// Hook for reading stdin in chunks: today reads fd 0 via fs.read in a
// setImmediate turn; replace with loop I/O once the loop's I/O phase lands.
function readStdinChunk(fd, size, callback) {
  const fs = require('fs');
  const { Buffer } = require('buffer');
  const buf = Buffer.allocUnsafe(size);
  fs.read(fd, buf, 0, size, null, (err, bytesRead) => {
    callback(err, bytesRead, buf);
  });
}

function attachStdioFields(object, fd) {
  defineProperty(object, 'fd', { value: fd, enumerable: true, writable: true, configurable: true });
  defineProperty(object, 'isTTY', {
    get: () => stdio.isTTY(fd) || undefined,
    enumerable: true,
    configurable: true,
  });
  if (stdio.isTTY(fd)) {
    defineProperty(object, 'columns', {
      get: () => stdio.columns(fd),
      enumerable: true,
      configurable: true,
    });
  }
  return object;
}

function inputStream(fd) {
  const Readable = require('internal/streams/readable');
  const object = new Readable({
    autoDestroy: false,
    read(size) {
      readStdinChunk(fd, size, (err, bytesRead, buf) => {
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
    },
  });
  return attachStdioFields(object, fd);
}

function outputStream(fd) {
  const Writable = require('internal/streams/writable');
  const object = new Writable({
    decodeStrings: false,
    autoDestroy: false,
    write(chunk, encoding, callback) {
      let text = chunk;
      if (typeof chunk !== 'string') {
        if (!isView(chunk)) {
          callback(invalid('chunk', ['string', 'Buffer', 'TypedArray', 'DataView'], chunk));
          return;
        }
        text = decodeUtf8(new Uint8Array(chunk.buffer, chunk.byteOffset, chunk.byteLength));
      }
      stdio.write(fd, text);
      callback();
    },
    final(callback) {
      stdio.flush(fd);
      callback();
    },
  });
  object._isStdio = true;
  return attachStdioFields(object, fd);
}

// Bytes a program writes, as UTF-8 (a bad one is U+FFFD).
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

function createStdioStream(fd) {
  if (stdio.isTTY(fd)) {
    const tty = require('tty');
    const ttyStream = fd === 0 ? new tty.ReadStream(fd) : new tty.WriteStream(fd);
    defineProperty(ttyStream, 'fd', {
      value: fd, enumerable: true, writable: true, configurable: true,
    });
    if (fd !== 0) ttyStream._isStdio = true;
    return ttyStream;
  }
  return fd === 0 ? inputStream(fd) : outputStream(fd);
}

let stdoutStream;
let stderrStream;
let stdinStream;

function getStdout() {
  if (stdoutStream === undefined) {
    stdoutStream = createStdioStream(1);
    registry.streams[1] = stdoutStream;
  }
  return stdoutStream;
}

function getStderr() {
  if (stderrStream === undefined) {
    stderrStream = createStdioStream(2);
    registry.streams[2] = stderrStream;
  }
  return stderrStream;
}

function getStdin() {
  if (stdinStream === undefined) {
    stdinStream = createStdioStream(0);
  }
  return stdinStream;
}

let title = 'node';

defineProperties(self, {
  title: {
    get: () => title,
    set: (value) => { title = `${value}`; },
    enumerable: true, configurable: true,
  },
  exitCode: {
    get: () => exitCode,
    set: (code) => { exitCode = checkCode(code); },
    enumerable: true, configurable: false,
  },
  stdout: { get: getStdout, enumerable: true, configurable: true },
  stderr: { get: getStderr, enumerable: true, configurable: true },
  stdin: { get: getStdin, enumerable: true, configurable: true },
  [Symbol.toStringTag]: { value: 'process', configurable: true },
});

const versions = { node: binding.nodeVersion, unicode: '17.0' };
if (binding.fastenoughVersion) versions.fastenough = binding.fastenoughVersion;

const fields = {
  version: `v${binding.nodeVersion}`,
  versions: freeze(versions),
  release: { name: 'node', lts: 'Lithium' },
  arch: binding.arch,
  platform: binding.platform,
  pid: binding.pid,
  ppid: binding.ppid,
  execPath: binding.execPath,
  argv0: binding.execPath,
  argv: binding.argv,
  execArgv: binding.execArgv,
  env: env(),
  features: {
    inspector: false, debug: false, uv: false, ipv6: false, tls: false,
    require_module: false,
  },
  config: { target_defaults: {}, variables: {} },
  noDeprecation: false,
  nextTick,
  exit,
  emitWarning,
  hrtime,
  memoryUsage,
  uptime: () => binding.uptime(),
  cwd: () => binding.cwd(),
  chdir(directory) {
    if (typeof directory !== 'string') {
      throw invalid('directory', 'string', directory);
    }
    binding.chdir(directory);
  },
};
for (const key of ObjectKeys(fields)) self[key] = fields[key];

self.on('warning', printWarning);

// The loop's side --------------------------------------------------------

binding.setHooks({
  runTicks,
  hasTicks: () => nextIndex < ticks.length,
  beforeExit() {
    if (!exiting) self.emit('beforeExit', exitCode ?? 0);
  },
  exit() {
    emitExit(exitCode ?? 0);
    return exitCode ?? 0;
  },
  // Whether a listener took the exception.
  uncaughtException(error, origin) {
    self.emit('uncaughtExceptionMonitor', error, origin);
    return self.emit('uncaughtException', error, origin);
  },
  // No listener did: the program ends, after `exit`, with this code.
  fatal() {
    if (!exiting) {
      exitCode = 1;
      try {
        emitExit(1);
      } catch {
        // As Node: the exception that ends the program is the one reported.
      }
    }
    return exitCode || 1;
  },
  unhandledRejection: (reason, promise) =>
    self.emit('unhandledRejection', reason, promise),
});

module.exports = self;
