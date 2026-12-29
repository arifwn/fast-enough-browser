// Node's `child_process` module: synchronous and buffered async APIs.
'use strict';

const EventEmitter = require('events');
const { Buffer } = require('buffer');
const { codes } = require('internal/errors');
const { validateAbortSignal } = require('internal/validators');
const { abortError } = require('internal/fs/utils');
const { nextTick } = require('process');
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
const { isFinite: NumberIsFinite, isInteger: NumberIsInteger, isNaN: NumberIsNaN } = Number;
const { entries: ObjectEntries, defineProperty: ObjectDefineProperty } = Object;
const { apply: ReflectApply } = Reflect;
const promisifyCustom = Symbol.for('nodejs.util.promisify.custom');

const DEFAULT_MAX_BUFFER = 1024 * 1024;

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
      (i === 0 && item === globalThis.process?.stdin) ||
      (i === 1 && item === globalThis.process?.stdout) ||
      (i === 2 && item === globalThis.process?.stderr)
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
    if (stdioNorm[2] === 'pipe' && stderrText.length > 0 && globalThis.process?.stderr) {
      globalThis.process.stderr.write(stderrText);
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

class ChildProcess extends EventEmitter {
  constructor() {
    super();
    this.pid = undefined;
    this.exitCode = null;
    this.signalCode = null;
    this.killed = false;
    this.spawnfile = '';
    this.spawnargs = [];
    this._handleId = 0;
  }

  kill(signal = 'SIGTERM') {
    const sigNum = validateKillSignal(signal);
    if (!this._handleId || this.exitCode !== null || this.signalCode !== null) {
      return false;
    }
    const ok = binding.killProcess(this._handleId, sigNum);
    if (ok) this.killed = true;
    return ok;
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

function _startBuffered(file, args, options, callback, cmdString, shellDefault) {
  const encoding = options.encoding === undefined ? 'utf8' : options.encoding;
  const timeout = validateTimeout(options.timeout);
  const maxBuffer = validateMaxBuffer(options.maxBuffer, DEFAULT_MAX_BUFFER);
  const killSig = validateKillSignal(options.killSignal);
  const shell = options.shell === undefined ? shellDefault : options.shell;
  if (typeof shell !== 'boolean' && typeof shell !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE('options.shell', ['boolean', 'string'], shell);
  }
  const cwd = options.cwd === undefined ? null : validateString(options.cwd, 'options.cwd');
  const envPairs = normalizeEnv(options.env);
  const abortSignal = options.signal;
  validateAbortSignal(abortSignal, 'options.signal');

  const child = new ChildProcess();
  // Once the callback has had an error (an abort), the exit gives it no more.
  let called = false;
  child.spawnfile = file;
  child.spawnargs = [file, ...args];

  const started = binding.spawnBuffered(
    file,
    args,
    cwd,
    envPairs,
    shell,
    timeout > 0 ? timeout : null,
    NumberIsFinite(maxBuffer) ? maxBuffer : null,
    killSig,
    (spawnErr, status, signal, stdoutAb, stderrAb, timedOut, maxBufWhich, killedByUser) => {
      if (abortSignal !== undefined) abortSignal.removeEventListener('abort', onAbort);
      const stdout = decodeOutput(stdoutAb, encoding);
      const stderr = decodeOutput(stderrAb, encoding);

      if (spawnErr !== null) {
        spawnErr.cmd = cmdString;
        spawnErr.timedOut = false;
        if (callback && !called) {
          callback(spawnErr, stdout, stderr);
        } else {
          child.emit('error', spawnErr);
        }
        child.emit('close', status, null);
        return;
      }

      child.exitCode = status;
      child.signalCode = signal;
      if (timedOut || maxBufWhich !== null || killedByUser) {
        child.killed = true;
      }
      child._handleId = 0;

      child.emit('exit', status, signal);

      let err = null;
      if (maxBufWhich !== null) {
        err = new codes.ERR_CHILD_PROCESS_STDIO_MAXBUFFER(maxBufWhich);
        err.cmd = cmdString;
        err.timedOut = false;
      } else if (status !== 0 || signal !== null) {
        const stderrStr = typeof stderr === 'string'
          ? stderr
          : (stderr ? stderr.toString('utf8') : '');
        err = new Error(`Command failed: ${cmdString}\n${stderrStr}`);
        err.code = status;
        err.killed = child.killed;
        err.signal = signal;
        err.cmd = cmdString;
        err.timedOut = Boolean(timedOut);
      }

      if (callback && !called) {
        callback(err, stdout, stderr);
      }
      child.emit('close', status, signal);
    }
  );

  child._handleId = started.handleId;
  if (started.pid !== undefined) {
    child.pid = started.pid;
  }

  // As Node: an abort kills the child, gives the callback an AbortError with
  // the output so far (none: it is buffered until the exit), then emits
  // 'error'. An already aborted signal does this on the next tick.
  function onAbort() {
    if (!child.kill(killSig)) return;
    const err = abortError(abortSignal);
    if (callback && !called) {
      called = true;
      const empty = new ArrayBuffer(0);
      callback(err, decodeOutput(empty, encoding), decodeOutput(empty, encoding));
    }
    if (child.listenerCount('error') > 0) child.emit('error', err);
  }
  if (abortSignal !== undefined) {
    if (abortSignal.aborted) nextTick(onAbort);
    else abortSignal.addEventListener('abort', onAbort, { once: true });
  }
  return child;
}

function execFile(file, args, options, callback) {
  const parsed = normalizeExecFileArgs(file, args, options, callback);
  const cmd = parsed.args.length > 0
    ? `${parsed.file} ${parsed.args.join(' ')}`
    : parsed.file;
  return _startBuffered(
    parsed.file,
    parsed.args,
    parsed.options,
    parsed.callback,
    cmd,
    false
  );
}

function exec(command, options, callback) {
  validateString(command, 'command');
  if (typeof options === 'function') {
    callback = options;
    options = {};
  } else if (callback !== undefined && typeof callback !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE('callback', 'function', callback);
  }
  const opts = options && typeof options === 'object' ? options : {};
  return _startBuffered(command, [], opts, callback, command, true);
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

function spawn() {
  throw new codes.ERR_NOT_SUPPORTED_YET('child_process.spawn()');
}

function fork() {
  throw new codes.ERR_NOT_SUPPORTED_YET('child_process.fork()');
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
