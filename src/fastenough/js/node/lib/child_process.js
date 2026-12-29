// Node's `child_process` module: synchronous and asynchronous APIs.
'use strict';

const EventEmitter = require('events');
const { Buffer } = require('buffer');
const { codes } = require('internal/errors');
const { validateAbortSignal } = require('internal/validators');
const { abortError } = require('internal/fs/utils');
const processModule = require('process');
const { nextTick } = processModule;
const binding = internalBinding('child_process');
const host = internalBinding('host');

const {
  Array: GlobalArray,
  Error,
  Infinity: GlobalInfinity,
  Number,
  Object,
  Promise,
  RangeError,
  String,
  Symbol,
} = globalThis;
const { isArray: ArrayIsArray } = GlobalArray;
const { isView: ArrayBufferIsView } = ArrayBuffer;
const { includes: StringPrototypeIncludes } = String.prototype;
const { isFinite: NumberIsFinite, isInteger: NumberIsInteger, isNaN: NumberIsNaN } = Number;
const { entries: ObjectEntries, defineProperty: ObjectDefineProperty } = Object;
const { apply: ReflectApply } = Reflect;
const promisifyCustom = Symbol.for('nodejs.util.promisify.custom');

const DEFAULT_MAX_BUFFER = 1024 * 1024;
const { MAX_SAFE_INTEGER } = Number;

function validateString(value, name) {
  if (typeof value !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'string', value);
  }
  return value;
}

function validateKillSignal(killSignal) {
  if (killSignal === undefined) return binding.validateSignal(undefined);
  if (typeof killSignal !== 'string' && typeof killSignal !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE('options.killSignal', ['string', 'number'], killSignal);
  }
  if (typeof killSignal === 'number' && !NumberIsInteger(killSignal)) {
    throw new codes.ERR_UNKNOWN_SIGNAL(killSignal);
  }
  const num = binding.validateSignal(killSignal);
  if (num < 0) {
    throw new codes.ERR_UNKNOWN_SIGNAL(killSignal);
  }
  return num;
}

function validateTimeout(timeout) {
  if (timeout === undefined) return 0;
  if (typeof timeout !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE('options.timeout', 'number', timeout);
  }
  if (!NumberIsInteger(timeout) || timeout < 0) {
    throw new codes.ERR_OUT_OF_RANGE('options.timeout', 'an unsigned integer', timeout);
  }
  return timeout;
}

function validateMaxBuffer(maxBuffer, def = DEFAULT_MAX_BUFFER) {
  if (maxBuffer === undefined) return def;
  if (typeof maxBuffer !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE('options.maxBuffer', 'number', maxBuffer);
  }
  if (NumberIsNaN(maxBuffer) || maxBuffer < 0) {
    throw new codes.ERR_OUT_OF_RANGE('options.maxBuffer', '>= 0', maxBuffer);
  }
  return maxBuffer;
}

function normalizeStdio(stdio) {
  if (stdio === undefined || stdio === null) return ['pipe', 'pipe', 'pipe'];
  if (typeof stdio === 'string') {
    if (stdio === 'pipe' || stdio === 'ignore' || stdio === 'inherit') {
      return [stdio, stdio, stdio];
    }
    throw new codes.ERR_INVALID_ARG_VALUE('stdio', stdio);
  }
  if (!ArrayIsArray(stdio)) {
    throw new codes.ERR_INVALID_ARG_TYPE('stdio', ['Array', 'string'], stdio);
  }
  const out = ['pipe', 'pipe', 'pipe'];
  for (let i = 0; i < 3; i++) {
    const item = stdio[i];
    if (item === undefined || item === null || item === 'pipe' || item === 'overlapped') {
      out[i] = 'pipe';
    } else if (item === 'ignore') {
      out[i] = 'ignore';
    } else if (item === 'inherit' || item === i) {
      out[i] = 'inherit';
    } else if (
      (i === 0 && item === processModule.stdin) ||
      (i === 1 && item === processModule.stdout) ||
      (i === 2 && item === processModule.stderr)
    ) {
      out[i] = 'inherit';
    } else {
      throw new codes.ERR_INVALID_ARG_VALUE(`stdio[${i}]`, item);
    }
  }
  return out;
}

function normalizeEnv(env) {
  if (env === undefined || env === null) return null;
  if (typeof env !== 'object') {
    throw new codes.ERR_INVALID_ARG_TYPE('options.env', 'Object', env);
  }
  const pairs = [];
  for (const [key, val] of ObjectEntries(env)) {
    if (val !== undefined) pairs.push([key, String(val)]);
  }
  return pairs;
}

function encodeInput(input, encoding) {
  if (input === undefined || input === null) return null;
  if (typeof input === 'string') {
    return Buffer.from(input, encoding && encoding !== 'buffer' ? encoding : 'utf8');
  }
  if (ArrayBufferIsView(input)) return input;
  throw new codes.ERR_INVALID_ARG_TYPE(
    'options.input',
    ['string', 'Buffer', 'TypedArray', 'DataView'],
    input
  );
}

function decodeOutput(ab, encoding) {
  if (ab === null || ab === undefined) return null;
  const buf = Buffer.from(ab);
  if (encoding && encoding !== 'buffer') {
    return buf.toString(encoding);
  }
  return buf;
}

function normalizeSyncArgs(file, args, options) {
  validateString(file, 'file');
  let argList = [];
  let opts = options;
  if (ArrayIsArray(args)) {
    argList = args.map((x) => String(x));
  } else if (args !== undefined && args !== null && typeof args === 'object') {
    opts = args;
  } else if (args !== undefined && args !== null) {
    throw new codes.ERR_INVALID_ARG_TYPE('args', 'Array', args);
  }
  opts = opts && typeof opts === 'object' ? opts : {};
  return { file, args: argList, options: opts };
}

function normalizeExecFileArgs(file, args, options, callback) {
  validateString(file, 'file');
  if (typeof args === 'function') {
    callback = args;
    args = [];
    options = {};
  } else if (typeof options === 'function') {
    callback = options;
    if (ArrayIsArray(args)) {
      options = {};
    } else {
      options = args || {};
      args = [];
    }
  } else if (!ArrayIsArray(args)) {
    if (args !== undefined && args !== null && typeof args === 'object') {
      callback = options;
      options = args;
      args = [];
    } else if (args === undefined || args === null) {
      args = [];
    } else {
      throw new codes.ERR_INVALID_ARG_TYPE('args', 'Array', args);
    }
  }
  if (callback !== undefined && typeof callback !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE('callback', 'function', callback);
  }
  return {
    file,
    args: args.map((x) => String(x)),
    options: options && typeof options === 'object' ? options : {},
    callback,
  };
}

function spawnSync(command, args, options) {
  const parsed = normalizeSyncArgs(command, args, options);
  const opts = parsed.options;
  const encoding = opts.encoding === undefined ? null : opts.encoding;
  const stdio = normalizeStdio(opts.stdio);
  const inputBuf = encodeInput(opts.input, encoding);
  const timeout = validateTimeout(opts.timeout);
  const maxBuffer = validateMaxBuffer(opts.maxBuffer, DEFAULT_MAX_BUFFER);
  const killSig = validateKillSignal(opts.killSignal);
  const shell = opts.shell === undefined ? false : opts.shell;
  if (typeof shell !== 'boolean' && typeof shell !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE('options.shell', ['boolean', 'string'], shell);
  }
  const cwd = opts.cwd === undefined ? null : validateString(opts.cwd, 'options.cwd');
  const envPairs = normalizeEnv(opts.env);

  const raw = binding.spawnSync(
    parsed.file,
    parsed.args,
    cwd,
    envPairs,
    inputBuf,
    stdio,
    shell,
    timeout > 0 ? timeout : null,
    NumberIsFinite(maxBuffer) ? maxBuffer : null,
    killSig
  );

  if (raw.output === null) {
    return raw;
  }

  const outVal = decodeOutput(raw.stdout, encoding);
  const errVal = decodeOutput(raw.stderr, encoding);
  raw.stdout = outVal;
  raw.stderr = errVal;
  raw.output[1] = outVal;
  raw.output[2] = errVal;
  return raw;
}

function _checkExecSyncError(ret, cmd, rawStdio) {
  if (ret.error !== undefined) {
    const err = ret.error;
    Object.assign(err, ret);
    return err;
  }
  let stderrText = '';
  if (ret.stderr !== null && ret.stderr !== undefined) {
    stderrText = typeof ret.stderr === 'string'
      ? ret.stderr
      : ret.stderr.toString('utf8');
    const stdioNorm = rawStdio === undefined ? ['pipe', 'pipe', 'pipe'] : normalizeStdio(rawStdio);
    if (stdioNorm[2] === 'pipe' && stderrText.length > 0 && processModule.stderr) {
      processModule.stderr.write(stderrText);
    }
  }
  const msg = stderrText.length > 0
    ? `Command failed: ${cmd}\n${stderrText}`
    : `Command failed: ${cmd}`;
  const err = new Error(msg);
  err.status = ret.status;
  err.signal = ret.signal;
  err.output = ret.output;
  err.pid = ret.pid;
  err.stdout = ret.stdout;
  err.stderr = ret.stderr;
  return err;
}

function execFileSync(file, args, options) {
  const parsed = normalizeSyncArgs(file, args, options);
  const ret = spawnSync(parsed.file, parsed.args, parsed.options);
  if (ret.error !== undefined || ret.status !== 0 || ret.signal !== null) {
    const cmd = parsed.args.length > 0
      ? `${parsed.file} ${parsed.args.join(' ')}`
      : parsed.file;
    throw _checkExecSyncError(ret, cmd, parsed.options.stdio);
  }
  return ret.stdout;
}

function execSync(command, options) {
  validateString(command, 'command');
  const opts = options && typeof options === 'object' ? { ...options } : {};
  if (opts.shell === undefined) opts.shell = true;
  const ret = spawnSync(command, [], opts);
  if (ret.error !== undefined || ret.status !== 0 || ret.signal !== null) {
    throw _checkExecSyncError(ret, command, opts.stdio);
  }
  return ret.stdout;
}

// Asynchronous children (js-node-pipes) -------------------------------------

// The errors of a failed spawn that are reported by an 'error' event; the
// others are thrown.
const SPAWN_EVENT_ERRORS = ['EACCES', 'EAGAIN', 'EMFILE', 'ENFILE', 'ENOENT'];

function spawnError(errno, code, syscall) {
  const err = new Error(`${syscall} ${code}`);
  err.errno = errno;
  err.code = code;
  err.syscall = syscall;
  return err;
}

function validateNoNull(value, name) {
  if (StringPrototypeIncludes.call(value, '\0')) {
    throw new codes.ERR_INVALID_ARG_VALUE(name, value, 'must be a string without null bytes');
  }
}

function validateId(value, name) {
  if (value === undefined || value === null) return null;
  if (typeof value !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'int32', value);
  }
  if (!NumberIsInteger(value)) {
    throw new codes.ERR_OUT_OF_RANGE(name, 'an integer', value);
  }
  return value;
}

// The command, argument vector and options of `spawn(file, args, options)`.
function normalizeSpawnArgs(file, args, options) {
  validateString(file, 'file');
  validateNoNull(file, 'file');
  if (file.length === 0) throw new codes.ERR_INVALID_ARG_VALUE('file', file, 'cannot be empty');
  if (ArrayIsArray(args)) {
    args = args.map((x) => String(x));
  } else if (args === undefined || args === null) {
    args = [];
  } else if (typeof args !== 'object') {
    throw new codes.ERR_INVALID_ARG_TYPE('args', 'object', args);
  } else {
    options = args;
    args = [];
  }
  for (let i = 0; i < args.length; i++) validateNoNull(args[i], `args[${i}]`);
  if (options !== undefined && (options === null || typeof options !== 'object')) {
    throw new codes.ERR_INVALID_ARG_TYPE('options', 'object', options);
  }
  options = { __proto__: null, ...options };
  let { cwd } = options;
  if (cwd !== undefined && cwd !== null) {
    if (typeof cwd === 'object' && cwd.protocol === 'file:') cwd = require('url').fileURLToPath(cwd);
    if (typeof cwd !== 'string') {
      throw new codes.ERR_INVALID_ARG_TYPE('options.cwd', ['string', 'Buffer', 'URL'], cwd);
    }
    validateNoNull(cwd, 'options.cwd');
  }
  if (options.detached !== undefined && typeof options.detached !== 'boolean') {
    throw new codes.ERR_INVALID_ARG_TYPE('options.detached', 'boolean', options.detached);
  }
  if (options.argv0 !== undefined) validateString(options.argv0, 'options.argv0');
  const shell = options.shell ?? false;
  if (typeof shell !== 'boolean' && typeof shell !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE('options.shell', ['boolean', 'string'], shell);
  }
  if (shell) {
    const command = args.length > 0 ? `${file} ${args.join(' ')}` : file;
    file = typeof shell === 'string' ? shell : '/bin/sh';
    args = ['-c', command];
  }
  const envPairs = normalizeEnv(options.env);
  for (const pair of envPairs ?? []) {
    validateNoNull(pair[0], `options.env['${pair[0]}']`);
    validateNoNull(pair[1], `options.env['${pair[0]}']`);
  }
  return {
    file,
    argv: [options.argv0 ?? file, ...args],
    cwd: cwd ?? null,
    envPairs,
    stdio: options.stdio,
    detached: options.detached === true,
    uid: validateId(options.uid, 'options.uid'),
    gid: validateId(options.gid, 'options.gid'),
    serialization: options.serialization,
  };
}

// One entry of `stdio` for each of the child's descriptors: 'pipe', 'ignore',
// 'ipc' or a descriptor of this process.
function spawnStdio(stdio) {
  let list = stdio ?? 'pipe';
  if (typeof list === 'string') {
    if (list !== 'pipe' && list !== 'ignore' && list !== 'inherit' && list !== 'overlapped') {
      throw new codes.ERR_INVALID_ARG_VALUE('stdio', list);
    }
    list = [list, list, list];
  } else if (!ArrayIsArray(list)) {
    throw new codes.ERR_INVALID_ARG_VALUE('stdio', list);
  }
  const out = [];
  let ipc = false;
  for (let i = 0; i < list.length || i < 3; i++) {
    // Past the standard three, a gap is nothing.
    const item = list[i] ?? (i < 3 ? 'pipe' : 'ignore');
    if (item === 'ignore') {
      out[i] = 'ignore';
    } else if (item === 'pipe' || item === 'overlapped') {
      out[i] = 'pipe';
    } else if (item === 'ipc') {
      if (ipc) throw new codes.ERR_IPC_ONE_PIPE();
      ipc = true;
      out[i] = 'ipc';
    } else if (item === 'inherit') {
      out[i] = i;
    } else if (typeof item === 'number' && NumberIsInteger(item) && item >= 0) {
      out[i] = item;
    } else if (typeof item === 'object' && typeof item._fileno === 'number' && item._fileno >= 0) {
      out[i] = item._fileno;
    } else if (typeof item === 'object' && typeof item.fd === 'number' && item.fd >= 0) {
      out[i] = item.fd;
    } else if (typeof item === 'string' || ArrayBufferIsView(item)) {
      throw new codes.ERR_INVALID_SYNC_FORK_INPUT(require('util').inspect(item));
    } else {
      throw new codes.ERR_INVALID_ARG_VALUE('stdio', item);
    }
  }
  return out;
}

class ChildProcess extends EventEmitter {
  constructor() {
    super();
    this.pid = undefined;
    this.exitCode = null;
    this.signalCode = null;
    this.killed = false;
    this.spawnfile = null;
    this.spawnargs = [];
    this.stdin = null;
    this.stdout = null;
    this.stderr = null;
    this.stdio = [];
    this.connected = false;
    this._handleId = 0;
    this._closesNeeded = 1;
    this._closesGot = 0;
  }

  _spawn(options) {
    const { file, argv, cwd, envPairs, detached, uid, gid } = options;
    const stdio = spawnStdio(options.stdio);
    this.spawnfile = file;
    this.spawnargs = argv;
    const started = binding.spawn(file, argv, cwd, envPairs, stdio, detached, uid, gid,
                                  (code, signal) => this._onExit(code, signal));
    const failed = started.code !== undefined;
    if (failed && !SPAWN_EVENT_ERRORS.includes(started.code)) {
      for (const fd of started.fds) if (fd >= 0) binding.closeFd(fd);
      throw spawnError(started.errno, started.code, 'spawn');
    }
    if (!failed) {
      this._handleId = started.handle;
      this.pid = started.pid;
    }
    const { Stream } = require('internal/stream_base');
    let channel = -1;
    for (let i = 0; i < stdio.length; i++) {
      const fd = started.fds[i];
      this.stdio[i] = null;
      if (fd < 0) continue;
      if (stdio[i] === 'ipc') {
        channel = fd;
        continue;
      }
      // The child's input is only written here; the others can be both, as
      // Node's are, and end when the child's side does.
      const stream = new Stream(fd, i === 0 ? { readable: false } : {});
      this.stdio[i] = stream;
      if (i > 0) {
        this._closesNeeded++;
        stream.once('close', () => this._maybeClose());
        stream.read(0);
      }
    }
    this.stdin = this.stdio[0];
    this.stdout = this.stdio[1];
    this.stderr = this.stdio[2];
    if (channel >= 0) {
      if (failed) {
        binding.closeFd(channel);
      } else {
        this._closesNeeded++;
        this.once('disconnect', () => this._maybeClose());
        require('internal/child_process/ipc').setupParent(this, channel, nextTick);
      }
    }
    if (failed) {
      const err = spawnError(started.errno, started.code, `spawn ${file}`);
      err.path = file;
      err.spawnargs = argv.slice(1);
      nextTick(() => {
        this.exitCode = started.errno;
        this.emit('error', err);
        this._flushStdio();
        this._maybeClose();
      });
    } else {
      nextTick(() => this.emit('spawn'));
    }
  }

  _onExit(code, signal) {
    this.exitCode = code;
    this.signalCode = signal;
    this._handleId = 0;
    if (this.stdin) this.stdin.destroy();
    this.emit('exit', code, signal);
    nextTick(() => this._flushStdio());
    this._maybeClose();
  }

  // Output nobody took is read away, so that the streams can close.
  _flushStdio() {
    for (let i = 1; i < this.stdio.length; i++) {
      const stream = this.stdio[i];
      if (stream && stream.readableFlowing === null && stream.listenerCount('readable') === 0) {
        stream.resume();
      }
    }
  }

  _maybeClose() {
    this._closesGot++;
    if (this._closesGot === this._closesNeeded) {
      this.emit('close', this.exitCode, this.signalCode);
    }
  }

  kill(signal) {
    const number = signal === 0 ? 0 : validateKillSignal(signal);
    if (!this._handleId) return false;
    if (binding.killProcess(this._handleId, number) !== 0) return false;
    this.killed = true;
    return true;
  }

  ref() {
    if (this._handleId) binding.setRef(this._handleId, true);
    return this;
  }

  unref() {
    if (this._handleId) binding.setRef(this._handleId, false);
    return this;
  }
}

// Kill `child` when `signal` aborts, and `timeout` milliseconds on.
function watchChild(child, signal, timeout, killSignal) {
  if (timeout > 0) {
    const { setTimeout, clearTimeout } = require('timers');
    const timer = setTimeout(() => {
      try {
        child.kill(killSignal);
      } catch (error) {
        child.emit('error', error);
      }
    }, timeout);
    child.once('exit', () => clearTimeout(timer));
  }
  if (signal !== undefined) {
    const onAbort = () => {
      try {
        if (child.kill(killSignal)) child.emit('error', abortError(signal));
      } catch (error) {
        child.emit('error', error);
      }
    };
    if (signal.aborted) {
      nextTick(onAbort);
    } else {
      signal.addEventListener('abort', onAbort, { once: true });
      child.once('exit', () => signal.removeEventListener('abort', onAbort));
    }
  }
}

function spawn(command, args, options) {
  const normalized = normalizeSpawnArgs(command, args, options);
  const opts = (ArrayIsArray(args) || args === undefined || args === null ? options : args) ?? {};
  const timeout = opts.timeout ?? 0;
  if (typeof timeout !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE('timeout', 'number', timeout);
  }
  if (!NumberIsInteger(timeout) || timeout < 0 || timeout > MAX_SAFE_INTEGER) {
    throw new codes.ERR_OUT_OF_RANGE('timeout', `>= 0 && <= ${MAX_SAFE_INTEGER}`, timeout);
  }
  const killSignal = validateKillSignal(opts.killSignal);
  validateAbortSignal(opts.signal, 'options.signal');
  const child = new ChildProcess();
  child._spawn(normalized);
  watchChild(child, opts.signal, timeout, killSignal);
  return child;
}

// `execFile` and `exec`: a child whose output is kept for the callback.
function runBuffered(file, args, options, callback, command) {
  const encoding = options.encoding === undefined ? 'utf8' : options.encoding;
  const timeout = validateTimeout(options.timeout);
  const maxBuffer = validateMaxBuffer(options.maxBuffer, DEFAULT_MAX_BUFFER);
  const killSignal = validateKillSignal(options.killSignal);
  validateAbortSignal(options.signal, 'options.signal');
  const text = encoding !== 'buffer' && encoding && Buffer.isEncoding(encoding);

  const child = spawn(file, args, {
    cwd: options.cwd,
    env: options.env,
    uid: options.uid,
    gid: options.gid,
    shell: options.shell,
    signal: options.signal,
  });

  const output = { stdout: [], stderr: [] };
  const length = { stdout: 0, stderr: 0 };
  let failure = null;
  let timedOut = false;
  let killed = false;
  let done = false;
  let timer = null;

  function join(name) {
    return text ? output[name].join('') : Buffer.concat(output[name]);
  }

  function finish(code, signal) {
    if (done) return;
    done = true;
    if (timer !== null) require('timers').clearTimeout(timer);
    if (!callback) return;
    const stdout = join('stdout');
    const stderr = join('stderr');
    if (failure === null && code === 0 && signal === null) {
      callback(null, stdout, stderr);
      return;
    }
    if (failure === null) {
      failure = new Error(`Command failed: ${command}\n${stderr.toString()}`);
      failure.code = code;
      failure.killed = child.killed || killed;
      failure.signal = signal;
      failure.cmd = command;
      failure.timedOut = timedOut;
    } else {
      failure.cmd = command;
      if (failure.name !== 'AbortError') failure.timedOut = false;
    }
    callback(failure, stdout, stderr);
  }

  function stopReading() {
    if (child.stdout) child.stdout.destroy();
    if (child.stderr) child.stderr.destroy();
  }

  function kill() {
    stopReading();
    killed = true;
    try {
      child.kill(killSignal);
    } catch (error) {
      failure = error;
      finish(null, null);
    }
  }

  for (const name of ['stdout', 'stderr']) {
    const stream = child[name];
    if (!stream) continue;
    if (text) stream.setEncoding(encoding);
    stream.on('data', (chunk) => {
      const size = text ? Buffer.byteLength(chunk, encoding) : chunk.length;
      const room = maxBuffer - length[name];
      length[name] += size;
      if (size <= room) {
        output[name].push(chunk);
        return;
      }
      output[name].push(text
        ? Buffer.from(chunk, encoding).toString(encoding, 0, room)
        : chunk.subarray(0, room));
      failure = new codes.ERR_CHILD_PROCESS_STDIO_MAXBUFFER(name);
      kill();
    });
  }

  if (timeout > 0) {
    timer = require('timers').setTimeout(() => {
      timer = null;
      timedOut = true;
      kill();
    }, timeout);
  }
  child.on('close', finish);
  child.on('error', (error) => {
    failure = error;
    stopReading();
    finish(null, null);
  });
  return child;
}

function execFile(file, args, options, callback) {
  const parsed = normalizeExecFileArgs(file, args, options, callback);
  const cmd = parsed.args.length > 0
    ? `${parsed.file} ${parsed.args.join(' ')}`
    : parsed.file;
  return runBuffered(parsed.file, parsed.args, parsed.options, parsed.callback, cmd);
}

function exec(command, options, callback) {
  validateString(command, 'command');
  if (typeof options === 'function') {
    callback = options;
    options = {};
  } else if (callback !== undefined && typeof callback !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE('callback', 'function', callback);
  }
  const opts = options && typeof options === 'object' ? { ...options } : {};
  opts.shell = typeof opts.shell === 'string' ? opts.shell : true;
  return runBuffered(command, [], opts, callback, command);
}

ObjectDefineProperty(exec, promisifyCustom, {
  value: function execPromisified(command, options) {
    let child;
    const promise = new Promise((resolve, reject) => {
      child = exec(command, options, (err, stdout, stderr) => {
        if (err) {
          err.stdout = stdout;
          err.stderr = stderr;
          reject(err);
        } else {
          resolve({ stdout, stderr });
        }
      });
    });
    promise.child = child;
    return promise;
  },
  configurable: true,
});

ObjectDefineProperty(execFile, promisifyCustom, {
  value: function execFilePromisified(file, args, options) {
    let child;
    const promise = new Promise((resolve, reject) => {
      child = execFile(file, args, options, (err, stdout, stderr) => {
        if (err) {
          err.stdout = stdout;
          err.stderr = stderr;
          reject(err);
        } else {
          resolve({ stdout, stderr });
        }
      });
    });
    promise.child = child;
    return promise;
  },
  configurable: true,
});

// `process.execArgv` without what ran this program's own code.
function inheritedExecArgv() {
  const own = require('process').execArgv;
  const out = [];
  for (let i = 0; i < own.length; i++) {
    const name = own[i].split('=')[0];
    if (name === '-e' || name === '--eval' || name === '-p' || name === '--print' ||
        name === '--input-type') {
      if (name === own[i]) i++;
    } else if (name !== '-i' && name !== '--interactive') {
      out.push(own[i]);
    }
  }
  return out;
}

// Another `fastenough.js` running `modulePath`, with an IPC channel.
function fork(modulePath, args, options) {
  if (typeof modulePath === 'object' && modulePath?.protocol === 'file:') {
    modulePath = require('url').fileURLToPath(modulePath);
  }
  if (typeof modulePath !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE('modulePath', ['string', 'Buffer', 'URL'], modulePath);
  }
  validateNoNull(modulePath, 'modulePath');
  if (args === undefined || args === null) {
    args = [];
  } else if (!ArrayIsArray(args)) {
    if (typeof args !== 'object') throw new codes.ERR_INVALID_ARG_TYPE('args', 'Array', args);
    options = args;
    args = [];
  }
  if (options !== undefined && (options === null || typeof options !== 'object')) {
    throw new codes.ERR_INVALID_ARG_TYPE('options', 'object', options);
  }
  options = { __proto__: null, ...options, shell: false };

  const { serialization } = options;
  if (serialization === 'advanced') {
    throw new codes.ERR_NOT_SUPPORTED_YET("child_process.fork() with serialization 'advanced'");
  }
  if (serialization !== undefined && serialization !== 'json') {
    throw new codes.ERR_INVALID_ARG_VALUE(
      'options.serialization', serialization, "must be one of: undefined, 'json', 'advanced'"
    );
  }

  const { execPath: ownExecPath } = require('process');
  const execPath = options.execPath ?? ownExecPath;
  validateString(execPath, 'options.execPath');
  const argv = [...(options.execArgv ?? inheritedExecArgv()), modulePath, ...args];
  // This interpreter needs telling to run JavaScript: unbuffered, so that
  // output is seen as it is written, and without the working directory on
  // Python's import path.
  if (execPath === ownExecPath) argv.unshift('-u', '-P', '-m', 'fastenough.js');

  let { stdio } = options;
  if (typeof stdio === 'string') {
    stdio = [...spawnStdio(stdio).map(() => stdio), 'ipc'];
  } else if (!ArrayIsArray(stdio)) {
    const item = options.silent ? 'pipe' : 'inherit';
    stdio = [item, item, item, 'ipc'];
  } else if (!stdio.includes('ipc')) {
    throw new codes.ERR_CHILD_PROCESS_IPC_REQUIRED('options.stdio');
  }
  options.stdio = stdio;
  return spawn(execPath, argv, options);
}

module.exports = {
  ChildProcess,
  exec,
  execFile,
  execFileSync,
  execSync,
  fork,
  spawn,
  spawnSync,
};
