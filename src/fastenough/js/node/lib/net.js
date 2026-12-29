// require('net'): TCP and Unix stream sockets.
'use strict';

const Duplex = require('internal/streams/duplex');
const EventEmitter = require('events');
const { Buffer } = require('buffer');
const { codes } = require('internal/errors');
const { nextTick } = require('process');
const { setImmediate, setTimeout, clearTimeout } = require('timers');
const {
  errnoException, hostPortException, invalidOptions, missingOneOf,
  uvException,
} = require('internal/net/errors');
const { isIP, isIPv4, isIPv6 } = require('internal/net/ip');
const {
  timerDuration, validateBoolean, validateFunction, validateNumber,
  validatePort, validateString,
} = require('internal/net/validate');
const { validateAbortSignal } = require('internal/validators');
const binding = internalBinding('tcp');
const timedOut = binding.status('ETIMEDOUT');

const {
  AggregateError, Array, Boolean, Math, Number, Object, Promise, Reflect,
  Symbol, Error,
} = globalThis;

const kTimeout = Symbol('kTimeout');
const kNoDelay = Symbol('kNoDelay');
const kKeepAlive = Symbol('kKeepAlive');
const kKeepAliveDelay = Symbol('kKeepAliveDelay');
const kRef = Symbol('kRef');
const kWrite = Symbol('kWrite');
const kBytesRead = Symbol('kBytesRead');
const kBytesDispatched = Symbol('kBytesDispatched');
const kPeerName = Symbol('kPeerName');
const kSockName = Symbol('kSockName');
const kQueued = Symbol('kQueued');
const kNormalized = Symbol('normalizedArgs');
const kAttempt = Symbol('kAttempt');

let defaultAutoSelectFamily = true;
let defaultAttemptTimeout = 250;

function validateAttemptTimeout(value, name) {
  validateNumber(value, name);
  if (!Number.isInteger(value)) {
    throw new codes.ERR_OUT_OF_RANGE(name, 'an integer', value);
  }
  if (value < 1) throw new codes.ERR_OUT_OF_RANGE(name, '>= 1', value);
}

// The socket's end of the binding.
class Handle {
  constructor(socket, accepted) {
    this.reading = false;
    const onEvent = (kind, value, status) => {
      if (socket._handle !== this) return;
      if (kind === 'read') onRead(socket, value, status);
      else if (kind === 'wrote') onWrote(socket, status);
      else if (kind === 'connect') socket._connected(status);
    };
    if (accepted === undefined) {
      this.id = binding.create(onEvent);
    } else {
      this.id = accepted;
      binding.setHandler(accepted, onEvent);
    }
    if (socket[kRef] === false) binding.ref(this.id, false);
  }
}

function toNumber(value) {
  const number = Number(value);
  return number >= 0 ? number : false;
}

function isPipeName(value) {
  return typeof value === 'string' && toNumber(value) === false;
}

// `(options[, cb])`, `(port[, host][, cb])` or `(path[, cb])` as
// `[options, cb]`.
function normalizeArgs(args) {
  let options = {};
  let callback = null;
  if (args.length > 0) {
    const first = args[0];
    if (typeof first === 'object' && first !== null) {
      options = first;
    } else if (isPipeName(first)) {
      options.path = first;
    } else {
      options.port = first;
      if (args.length > 1 && typeof args[1] === 'string') options.host = args[1];
    }
    const last = args[args.length - 1];
    if (typeof last === 'function') callback = last;
  }
  const result = [options, callback];
  result[kNormalized] = true;
  return result;
}

function Socket(options) {
  if (!(this instanceof Socket)) return new Socket(options);
  if (typeof options === 'number') options = { fd: options };
  else options = { ...options };
  if (options.objectMode || options.readableObjectMode ||
      options.writableObjectMode) {
    const name = options.objectMode ? 'options.objectMode'
      : options.readableObjectMode ? 'options.readableObjectMode'
        : 'options.writableObjectMode';
    throw new codes.ERR_INVALID_ARG_VALUE(name, true, 'is not supported');
  }
  const allowHalfOpen = Boolean(options.allowHalfOpen);

  this.connecting = false;
  this._hadError = false;
  this._handle = null;
  this._host = null;
  this._server = null;
  this.server = null;
  this[kTimeout] = null;
  this[kAttempt] = null;
  this[kRef] = true;
  this[kWrite] = null;
  this[kBytesRead] = 0;
  this[kBytesDispatched] = 0;
  this[kPeerName] = null;
  this[kSockName] = null;
  this[kQueued] = 0;
  this[kNoDelay] = Boolean(options.noDelay);
  this[kKeepAlive] = Boolean(options.keepAlive);
  this[kKeepAliveDelay] = ~~(options.keepAliveInitialDelay / 1000);
  this._pendingData = null;
  this._pendingEncoding = '';

  options.allowHalfOpen = true;
  options.emitClose = false;
  options.autoDestroy = true;
  options.decodeStrings = false;
  Reflect.apply(Duplex, this, [options]);
  // An own property: Duplex's setter would add an `end` listener of its own.
  Object.defineProperty(this, 'allowHalfOpen', {
    configurable: true, enumerable: true, writable: true, value: allowHalfOpen,
  });
  this.on('end', onReadableStreamEnd);

  if (options.accepted !== undefined) {
    this._handle = new Handle(this, options.accepted);
    if (this[kNoDelay]) binding.setNoDelay(this._handle.id, true);
    if (this[kKeepAlive]) {
      binding.setKeepAlive(this._handle.id, true, this[kKeepAliveDelay]);
    }
    if (options.pauseOnCreate) this._readableState.flowing = false;
    else this.read(0);
  } else if (options.fd !== undefined) {
    validateNumber(options.fd, 'options.fd');
    this._handle = new Handle(this);
    const status = binding.open(this._handle.id, options.fd);
    if (status < 0) {
      binding.close(this._handle.id);
      this._handle = null;
      throw errnoException(status, 'open');
    }
  }
}

Object.setPrototypeOf(Socket.prototype, Duplex.prototype);
Object.setPrototypeOf(Socket, Duplex);

function endAfterEnd(socket) {
  if (socket.writable) socket.end();
  else if (socket.writableLength === 0) socket.destroy();
}

function onReadableStreamEnd() {
  if (!this.allowHalfOpen) {
    this.write = writeAfterEnd;
    // After the program's own `end` listeners, as Node.
    nextTick(endAfterEnd, this);
  } else if (!this.destroyed && !this.writable && !this.writableLength) {
    this.destroy();
  }
}

// `write` on a socket that the other side ended and we did too.
function writeAfterEnd(chunk, encoding, callback) {
  if (!this.writableEnded) {
    return Reflect.apply(Duplex.prototype.write, this,
                         [chunk, encoding, callback]);
  }
  if (typeof encoding === 'function') callback = encoding;
  const error = new Error('This socket has been ended by the other party');
  error.code = 'EPIPE';
  if (typeof callback === 'function') nextTick(callback, error);
  this.destroy(error);
  return false;
}

// Events from the binding ----------------------------------------------

function onRead(socket, buffer, status) {
  socket._unrefTimer();
  if (status < 0) {
    socket._handle.reading = false;
    socket.destroy(errnoException(status, 'read'));
    return;
  }
  if (buffer === undefined) {
    socket._handle.reading = false;
    socket.push(null);
    if (socket.readableLength === 0) socket.read(0);
    return;
  }
  const chunk = Buffer.from(buffer);
  socket[kBytesRead] += chunk.length;
  if (!socket.push(chunk) && socket._handle && socket._handle.reading) {
    socket._handle.reading = false;
    binding.readStop(socket._handle.id);
  }
}

function onWrote(socket, status) {
  const callback = socket[kWrite];
  socket[kWrite] = null;
  socket._unrefTimer();
  if (callback === null) return;
  if (status < 0) callback(errnoException(status, 'write'));
  else callback();
}

function tryReadStart(socket) {
  socket._handle.reading = true;
  binding.readStart(socket._handle.id);
}

// Connecting -----------------------------------------------------------

Socket.prototype.connect = function connect(...args) {
  const [options, callback] = Array.isArray(args[0]) && args[0][kNormalized]
    ? args[0] : normalizeArgs(args);
  const path = options.path;
  if (options.port === undefined && path == null) {
    throw missingOneOf('options', 'port', 'path');
  }
  if (this.destroyed) {
    this._handle = null;
    this[kPeerName] = null;
    this[kSockName] = null;
    // Both sides are open again (`_undestroy` keeps a finished one shut).
    delete this.write;
    this._writableState.writable = true;
    this._readableState.readable = true;
    this._undestroy();
  }
  if (callback !== null) this.once('connect', callback);
  this._unrefTimer();
  this.connecting = true;
  if (path) validateString(path, 'options.path');
  // Made before any lookup, so that `close` says whether it failed.
  if (!this._handle) this._handle = new Handle(this);
  if (path) {
    connectPipe(this, path);
  } else {
    lookupAndConnect(this, options);
  }
  return this;
};

function connectPipe(socket, path) {
  socket._connected = (status) => afterConnect(socket, status, path, undefined);
  const status = binding.connect(socket._handle.id, 0, path, 0);
  if (status < 0) socket.destroy(hostPortException(status, 'connect', path));
}

function lookupAndConnect(socket, options) {
  const { localAddress, localPort } = options;
  const host = options.host || 'localhost';
  let { port, autoSelectFamily, autoSelectFamilyAttemptTimeout } = options;
  if (localAddress && !isIP(localAddress)) {
    throw new codes.ERR_INVALID_IP_ADDRESS(localAddress);
  }
  if (localPort) validateNumber(localPort, 'options.localPort');
  if (port !== undefined) {
    if (typeof port !== 'number' && typeof port !== 'string') {
      throw new codes.ERR_INVALID_ARG_TYPE('options.port',
                                           ['number', 'string'], port);
    }
    validatePort(port);
  }
  port |= 0;
  if (autoSelectFamily != null) {
    validateBoolean(autoSelectFamily, 'options.autoSelectFamily');
  } else {
    autoSelectFamily = defaultAutoSelectFamily;
  }
  if (autoSelectFamilyAttemptTimeout != null) {
    validateAttemptTimeout(autoSelectFamilyAttemptTimeout,
                           'options.autoSelectFamilyAttemptTimeout');
    autoSelectFamilyAttemptTimeout =
      Math.max(autoSelectFamilyAttemptTimeout, 10);
  } else {
    autoSelectFamilyAttemptTimeout = defaultAttemptTimeout;
  }
  socket._host = host;
  const literal = isIP(host);
  if (literal) {
    internalConnect(socket, host, port, literal, localAddress, localPort);
    return;
  }
  validateString(host, 'options.host');
  if (options.lookup !== undefined) {
    validateFunction(options.lookup, 'options.lookup');
  }
  const dns = require('dns');
  const dnsOptions = {
    family: options.family,
    hints: options.hints || 0,
  };
  const anyFamily = dnsOptions.family !== 4 && dnsOptions.family !== 6;
  if (anyFamily && dnsOptions.hints === 0) dnsOptions.hints = dns.ADDRCONFIG;
  const lookup = options.lookup || dns.lookup;
  if (anyFamily && !localAddress && autoSelectFamily) {
    dnsOptions.all = true;
    lookup(host, dnsOptions, (error, addresses) => {
      connectToSome(socket, host, port, options, error, addresses,
                    autoSelectFamilyAttemptTimeout);
    });
    return;
  }
  lookup(host, dnsOptions, (error, address, family) => {
    socket.emit('lookup', error, address, family, host);
    // A listener, or an earlier `destroy`, ended it.
    if (!socket.connecting) return;
    const bad = error || addressError(address, family, host, port);
    if (bad) {
      nextTick(destroyConnecting, socket, bad);
    } else {
      socket._unrefTimer();
      internalConnect(socket, address, port, family === 4 ? 4 : 6,
                      localAddress, localPort);
    }
  });
}

// What is wrong with what a lookup gave, if anything.
function addressError(address, family, host, port) {
  if (!isIP(address)) return new codes.ERR_INVALID_IP_ADDRESS(address);
  if (family !== 4 && family !== 6 && family !== 'IPv4' && family !== 'IPv6') {
    return new codes.ERR_INVALID_ADDRESS_FAMILY(family, host, port);
  }
  return null;
}

function destroyConnecting(socket, error) {
  if (socket.connecting) socket.destroy(error);
}

// Several addresses (`autoSelectFamily`): the two families take turns,
// starting with the family of the first, and each has a time to connect.
function connectToSome(socket, host, port, options, error, addresses,
                       timeout) {
  if (!socket.connecting) return;
  if (error) {
    socket.emit('lookup', error, undefined, undefined, host);
    nextTick(destroyConnecting, socket, error);
    return;
  }
  const families = { 4: [], 6: [] };
  let first = 0;
  let bad = null;
  for (const { address, family } of addresses) {
    socket.emit('lookup', error, address, family, host);
    if (!socket.connecting) return;
    const wrong = addressError(address, family, host, port);
    if (wrong) {
      bad ??= wrong;
      continue;
    }
    const number = family === 4 || family === 'IPv4' ? 4 : 6;
    first ||= number;
    families[number].push({ address, family: number });
  }
  if (first === 0) {
    bad ??= new codes.ERR_INVALID_IP_ADDRESS(undefined);
    nextTick(destroyConnecting, socket, bad);
    return;
  }
  const one = families[first];
  const other = families[first === 4 ? 6 : 4];
  const turns = [];
  for (let i = 0; i < one.length || i < other.length; i++) {
    if (i < one.length) turns.push(one[i]);
    if (i < other.length) turns.push(other[i]);
  }
  socket._unrefTimer();
  if (turns.length === 1) {
    internalConnect(socket, turns[0].address, port, turns[0].family,
                    undefined, options.localPort);
    return;
  }
  socket.autoSelectFamilyAttemptedAddresses = [];
  attempt({
    socket, turns, port, timeout, localPort: options.localPort,
    next: 0, errors: [],
  });
}

// The next address of `connectToSome`.
function attempt(context) {
  const { socket, turns, port, localPort, errors } = context;
  clearTimeout(socket[kAttempt]);
  if (!socket.connecting) return;
  if (context.next === turns.length) {
    if (errors.length === 1) {
      socket.destroy(errors[0]);
    } else {
      const all = new AggregateError(errors);
      all.code = errors[0].code;
      socket.destroy(all);
    }
    return;
  }
  if (context.next > 0) {
    binding.close(socket._handle.id);
    socket._handle = new Handle(socket);
  }
  const { address, family } = turns[context.next++];
  const last = context.next === turns.length;
  const { id } = socket._handle;
  const failed = (error) => {
    errors.push(error);
    socket.emit('connectionAttemptFailed', address, port, family, error);
    attempt(context);
  };
  socket._connected = (status) => {
    clearTimeout(socket[kAttempt]);
    if (status < 0) {
      failed(hostPortException(status, 'connect', address, port));
    } else {
      afterConnect(socket, status, address, port);
    }
  };
  socket.autoSelectFamilyAttemptedAddresses.push(`${address}:${port}`);
  socket.emit('connectionAttempt', address, port, family);
  if (!socket.connecting) return;
  let status = 0;
  if (localPort) {
    status = binding.bind(id, family, family === 4 ? '0.0.0.0' : '::',
                          localPort);
  }
  if (status === 0) status = binding.connect(id, family, address, port);
  if (status < 0) {
    failed(hostPortException(status, 'connect', address, port));
  } else if (!last) {
    socket[kAttempt] = setTimeout(() => {
      socket.emit('connectionAttemptTimeout', address, port, family);
      errors.push(hostPortException(timedOut, 'connect', address, port));
      attempt(context);
    }, context.timeout);
  }
}

// One attempt at one address.
function internalConnect(socket, address, port, family, localAddress,
                         localPort) {
  if (socket._handle === null) socket._handle = new Handle(socket);
  const { id } = socket._handle;
  socket._connected =
    (status) => afterConnect(socket, status, address, port);
  if (localAddress || localPort) {
    const from = localAddress || (family === 4 ? '0.0.0.0' : '::');
    const status = binding.bind(id, family, from, localPort || 0);
    if (status < 0) {
      socket.destroy(hostPortException(status, 'bind', from, localPort));
      return;
    }
  }
  const status = binding.connect(id, family, address, port);
  if (status < 0) {
    const name = binding.name(id, false);
    const local = name === undefined ? undefined : `${name[0]}:${name[2]}`;
    socket.destroy(
      hostPortException(status, 'connect', address, port, local));
  }
}

function afterConnect(socket, status, address, port) {
  if (socket.destroyed) return;
  socket.connecting = false;
  socket[kSockName] = null;
  if (status < 0) {
    socket.destroy(hostPortException(status, 'connect', address, port));
    return;
  }
  const { id } = socket._handle;
  if (socket[kNoDelay]) binding.setNoDelay(id, true);
  if (socket[kKeepAlive]) {
    binding.setKeepAlive(id, true, socket[kKeepAliveDelay]);
  }
  socket._unrefTimer();
  socket.emit('connect');
  socket.emit('ready');
  if (socket.readable && !socket.isPaused()) socket.read(0);
}

// Reading and writing --------------------------------------------------

Socket.prototype._read = function _read(size) {
  if (this.connecting || !this._handle) {
    this.once('connect', () => this._read(size));
  } else if (!this._handle.reading) {
    tryReadStart(this);
  }
};

Socket.prototype.pause = function pause() {
  if (this._handle && this._handle.reading) {
    this._handle.reading = false;
    binding.readStop(this._handle.id);
  }
  return Reflect.apply(Duplex.prototype.pause, this, []);
};

Socket.prototype.resume = function resume() {
  if (this._handle && !this._handle.reading && !this.connecting &&
      !this._readableState.ended) {
    tryReadStart(this);
  }
  return Reflect.apply(Duplex.prototype.resume, this, []);
};

function toBuffer(chunk, encoding) {
  return typeof chunk === 'string' ? Buffer.from(chunk, encoding) : chunk;
}

function writeGeneric(socket, chunks, data, encoding, callback) {
  if (socket.connecting) {
    socket._pendingData = data;
    socket._pendingEncoding = encoding;
    const onConnect = () => {
      socket.off('close', onClose);
      writeGeneric(socket, chunks, data, encoding, callback);
    };
    const onClose = () => {
      socket.off('connect', onConnect);
      callback(new codes.ERR_SOCKET_CLOSED_BEFORE_CONNECTION());
    };
    socket.once('connect', onConnect);
    socket.once('close', onClose);
    return;
  }
  socket._pendingData = null;
  socket._pendingEncoding = '';
  if (!socket._handle) {
    callback(new codes.ERR_SOCKET_CLOSED());
    return;
  }
  socket._unrefTimer();
  let buffer;
  if (chunks) {
    buffer = Buffer.concat(
      data.map((entry) => toBuffer(entry.chunk, entry.encoding)));
  } else {
    buffer = toBuffer(data, encoding);
  }
  socket[kBytesDispatched] += buffer.byteLength;
  const status = binding.write(socket._handle.id, buffer);
  if (status === 0) callback();
  else if (status < 0) callback(errnoException(status, 'write'));
  else socket[kWrite] = callback;
}

Socket.prototype._write = function _write(data, encoding, callback) {
  writeGeneric(this, false, data, encoding, callback);
};

Socket.prototype._writev = function _writev(chunks, callback) {
  writeGeneric(this, true, chunks, '', callback);
};

// Half-close: every write is done when this runs.
Socket.prototype._final = function _final(callback) {
  if (this.connecting) {
    this.once('connect', () => this._final(callback));
    return;
  }
  if (!this._handle) {
    callback();
    return;
  }
  const status = binding.shutdown(this._handle.id);
  // libuv finishes a shutdown in a later turn of the loop.
  setImmediate(() => {
    if (status < 0 && binding.errorName(status) !== 'ENOTCONN') {
      callback(errnoException(status, 'shutdown'));
    } else {
      callback();
    }
  });
};

Socket.prototype.end = function end(data, encoding, callback) {
  Reflect.apply(Duplex.prototype.end, this, [data, encoding, callback]);
  return this;
};

// Closing --------------------------------------------------------------

function emitClose(socket, hadError) {
  socket.emit('close', hadError);
}

Socket.prototype._destroy = function _destroy(error, callback) {
  this.connecting = false;
  clearTimeout(this[kTimeout]);
  clearTimeout(this[kAttempt]);
  const handle = this._handle;
  if (handle) {
    if (this.resetting) binding.reset(handle.id);
    else binding.close(handle.id);
    this._handle = null;
    this[kSockName] = null;
    const write = this[kWrite];
    this[kWrite] = null;
    // As libuv, which finishes a cancelled write before the close.
    if (write !== null) {
      setImmediate(write, errnoException(binding.status('ECANCELED'), 'write'));
    }
    setImmediate(emitClose, this, Boolean(error));
    callback(error);
  } else {
    callback(error);
    nextTick(emitClose, this);
  }
  if (this._server) {
    const server = this._server;
    this._server = null;
    server._connections--;
    server._emitCloseIfDrained();
  }
};

Socket.prototype.destroySoon = function destroySoon() {
  if (this.writable) this.end();
  if (this.writableFinished) this.destroy();
  else this.once('finish', this.destroy);
};

Socket.prototype.resetAndDestroy = function resetAndDestroy() {
  if (this._handle) {
    const reset = () => {
      this.resetting = true;
      this.destroy();
    };
    if (this.connecting) this.once('connect', reset);
    else reset();
  } else {
    this.destroy(new codes.ERR_SOCKET_CLOSED());
  }
  return this;
};

// Timeouts, options, references ----------------------------------------

Socket.prototype.setTimeout = function setTimeout_(msecs, callback) {
  if (this.destroyed) return this;
  this.timeout = msecs;
  msecs = timerDuration(msecs, 'msecs');
  clearTimeout(this[kTimeout]);
  if (msecs === 0) {
    this[kTimeout] = null;
    if (callback !== undefined) {
      validateFunction(callback, 'callback');
      this.removeListener('timeout', callback);
    }
  } else {
    this[kTimeout] = setTimeout(() => this._onTimeout(), msecs);
    this[kTimeout].unref();
    if (callback !== undefined) {
      validateFunction(callback, 'callback');
      this.once('timeout', callback);
    }
  }
  return this;
};

Socket.prototype._onTimeout = function _onTimeout() {
  // A long write that still moves is not idle.
  if (this._handle && this[kWrite] !== null) {
    const queued = binding.queued(this._handle.id);
    if (queued !== this[kQueued]) {
      this[kQueued] = queued;
      this._unrefTimer();
      return;
    }
  }
  this.emit('timeout');
};

Socket.prototype._unrefTimer = function _unrefTimer() {
  if (this[kTimeout] !== null) this[kTimeout].refresh();
};

Socket.prototype.setNoDelay = function setNoDelay(enable) {
  enable = Boolean(enable === undefined ? true : enable);
  if (enable !== this[kNoDelay]) {
    this[kNoDelay] = enable;
    if (this._handle && !this.connecting) {
      binding.setNoDelay(this._handle.id, enable);
    }
  }
  return this;
};

Socket.prototype.setKeepAlive = function setKeepAlive(enable, initialDelayMsecs) {
  enable = Boolean(enable);
  const delay = ~~(initialDelayMsecs / 1000);
  if (enable !== this[kKeepAlive] ||
      (enable && delay !== this[kKeepAliveDelay])) {
    this[kKeepAlive] = enable;
    this[kKeepAliveDelay] = delay;
    if (this._handle && !this.connecting) {
      binding.setKeepAlive(this._handle.id, enable, delay);
    }
  }
  return this;
};

Socket.prototype.ref = function ref() {
  this[kRef] = true;
  if (this._handle) binding.ref(this._handle.id, true);
  return this;
};

Socket.prototype.unref = function unref() {
  this[kRef] = false;
  if (this._handle) binding.ref(this._handle.id, false);
  return this;
};

// Addresses and counters -----------------------------------------------

function addressOf(socket, key, peer) {
  if (socket[key] === null) {
    if (!socket._handle || socket.connecting) return {};
    const name = binding.name(socket._handle.id, peer);
    if (name === undefined) return {};
    socket[key] = { address: name[0], family: name[1], port: name[2] };
  }
  return socket[key];
}

Socket.prototype._getsockname = function _getsockname() {
  return addressOf(this, kSockName, false);
};

Socket.prototype._getpeername = function _getpeername() {
  return addressOf(this, kPeerName, true);
};

Socket.prototype.address = function address() {
  return { ...this._getsockname() };
};

function getter(get) {
  return { configurable: true, enumerable: false, get };
}

Object.defineProperties(Socket.prototype, {
  remoteAddress: getter(function() { return this._getpeername().address; }),
  remoteFamily: getter(function() { return this._getpeername().family; }),
  remotePort: getter(function() { return this._getpeername().port; }),
  localAddress: getter(function() { return this._getsockname().address; }),
  localFamily: getter(function() { return this._getsockname().family; }),
  localPort: getter(function() { return this._getsockname().port; }),
  pending: getter(function() { return !this._handle || this.connecting; }),
  readyState: getter(function() {
    if (this.connecting) return 'opening';
    if (this.readable && this.writable) return 'open';
    if (this.readable) return 'readOnly';
    if (this.writable) return 'writeOnly';
    return 'closed';
  }),
  bufferSize: getter(function() {
    if (this._handle) return this.writableLength;
    return undefined;
  }),
  bytesRead: getter(function() { return this[kBytesRead]; }),
  bytesWritten: getter(function() {
    let bytes = this[kBytesDispatched];
    const data = this._pendingData;
    const writableBuffer = this.writableBuffer;
    if (!writableBuffer) return undefined;
    for (const entry of writableBuffer) {
      bytes += entry.chunk instanceof Buffer
        ? entry.chunk.length
        : Buffer.byteLength(entry.chunk, entry.encoding);
    }
    if (Array.isArray(data)) {
      for (const entry of data) {
        bytes += toBuffer(entry.chunk, entry.encoding).length;
      }
    } else if (data) {
      bytes += toBuffer(data, this._pendingEncoding).length;
    }
    return bytes;
  }),
});

// Servers --------------------------------------------------------------

function Server(options, connectionListener) {
  if (!(this instanceof Server)) return new Server(options, connectionListener);
  Reflect.apply(EventEmitter, this, []);
  if (typeof options === 'function') {
    connectionListener = options;
    options = {};
  } else if (options == null || typeof options === 'object') {
    options = { ...options };
  } else {
    throw new codes.ERR_INVALID_ARG_TYPE('options', 'Object', options);
  }
  if (typeof connectionListener === 'function') {
    this.on('connection', connectionListener);
  }
  if (options.keepAliveInitialDelay !== undefined) {
    validateNumber(options.keepAliveInitialDelay,
                   'options.keepAliveInitialDelay');
  }
  this._connections = 0;
  this._handle = null;
  this._unref = false;
  this._pipeName = undefined;
  this._connectionKey = undefined;
  this._listeningId = 1;
  this.allowHalfOpen = Boolean(options.allowHalfOpen);
  this.pauseOnConnect = Boolean(options.pauseOnConnect);
  this.noDelay = Boolean(options.noDelay);
  this.keepAlive = Boolean(options.keepAlive);
  this.keepAliveInitialDelay = ~~(options.keepAliveInitialDelay / 1000);
  this.highWaterMark = options.highWaterMark;
}

Object.setPrototypeOf(Server.prototype, EventEmitter.prototype);
Object.setPrototypeOf(Server, EventEmitter);

Server.prototype.listen = function listen(...args) {
  const [options, callback] = normalizeArgs(args);
  if (this._handle) throw new codes.ERR_SERVER_ALREADY_LISTEN();
  if (callback !== null) this.once('listening', callback);
  const backlogArg = toNumber(args.length > 1 && args[1]) ||
                     toNumber(args.length > 2 && args[2]);
  let { port } = options;
  if (args.length === 0 || typeof args[0] === 'function' ||
      (port === undefined && 'port' in options) || port === null) {
    port = 0;
  }
  if (options.signal !== undefined) listenSignal(this, options.signal);
  if (typeof port === 'number' || typeof port === 'string') {
    validatePort(port, 'options.port');
    const backlog = options.backlog || backlogArg;
    if (options.host) {
      lookupAndListen(this, port | 0, options.host, backlog, options.ipv6Only);
    } else {
      setupListen(this, null, port | 0, 4, backlog, options.ipv6Only);
    }
  } else if (options.path && isPipeName(options.path)) {
    this._pipeName = options.path;
    setupListen(this, options.path, -1, 0, options.backlog || backlogArg);
  } else if (!('port' in options) && !('path' in options)) {
    throw invalidOptions(options, 'must have the property "port" or "path"');
  } else {
    throw invalidOptions(options);
  }
  return this;
};

function listenSignal(server, signal) {
  validateAbortSignal(signal, 'options.signal');
  const onAbort = () => server.close();
  if (signal.aborted) {
    nextTick(onAbort);
  } else {
    signal.addEventListener('abort', onAbort, { once: true });
    server.once('close', () => signal.removeEventListener('abort', onAbort));
  }
}

function lookupAndListen(server, port, host, backlog, ipv6Only) {
  const id = server._listeningId;
  const listen = (address, family) => {
    // `close` or another `listen` came first.
    if (id !== server._listeningId || server._handle) return;
    setupListen(server, address, port, family, backlog, ipv6Only);
  };
  // As Node, through a lookup even for an address.
  require('dns').lookup(host, (error, address, family) => {
    if (error) server.emit('error', error);
    else listen(address, address ? family : 4);
  });
}

// `family` is 4, 6, or 0 for a Unix socket; no address is every address.
function setupListen(server, address, port, family, backlog, ipv6Only) {
  const handle = new ServerHandle(server);
  const length = backlog || 511;
  let status;
  if (address === null) {
    address = '::';
    family = 6;
    status = binding.listen(handle.id, 6, '::', port, length, ipv6Only);
    const code = status < 0 ? binding.errorName(status) : '';
    if (code === 'EAFNOSUPPORT' || code === 'EADDRNOTAVAIL') {
      binding.close(handle.id);
      handle.open();
      address = '0.0.0.0';
      family = 4;
      status = binding.listen(handle.id, 4, address, port, length, false);
    }
  } else {
    status = binding.listen(handle.id, family, address, port, length,
                            ipv6Only);
  }
  if (status < 0) {
    binding.close(handle.id);
    const error = uvException(status, 'listen', address, port);
    nextTick(emitErrorNT, server, error);
    return;
  }
  server._handle = handle;
  server._connectionKey = `${family || -1}:${address}:${port}`;
  if (server._unref) binding.ref(handle.id, false);
  nextTick(emitListeningNT, server);
}

class ServerHandle {
  constructor(server) {
    this.server = server;
    this.open();
  }

  open() {
    this.id = binding.create((kind, value, status) => {
      if (this.server._handle === this) {
        onConnection(this.server, value, status);
      } else if (status === 0) {
        binding.close(value);
      }
    });
  }
}

function emitErrorNT(server, error) {
  server.emit('error', error);
}

function emitListeningNT(server) {
  if (server._handle) server.emit('listening');
}

function emitCloseNT(server) {
  server.emit('close');
}

function onConnection(server, id, status) {
  if (status < 0) {
    server.emit('error', errnoException(status, 'accept'));
    return;
  }
  if (server.maxConnections != null &&
      server._connections >= server.maxConnections) {
    const local = binding.name(id, false);
    const remote = binding.name(id, true);
    binding.close(id);
    server.emit('drop', local === undefined ? undefined : {
      localAddress: local[0],
      localPort: local[2],
      localFamily: local[1],
      remoteAddress: remote?.[0],
      remotePort: remote?.[2],
      remoteFamily: remote?.[1],
    });
    return;
  }
  const socket = new Socket({
    accepted: id,
    allowHalfOpen: server.allowHalfOpen,
    pauseOnCreate: server.pauseOnConnect,
    noDelay: server.noDelay,
    keepAlive: server.keepAlive,
    keepAliveInitialDelay: server.keepAliveInitialDelay * 1000,
    highWaterMark: server.highWaterMark,
  });
  server._connections++;
  socket.server = server;
  socket._server = server;
  server.emit('connection', socket);
}

Server.prototype.close = function close(callback) {
  if (typeof callback === 'function') {
    if (!this._handle) {
      this.once('close', () => callback(new codes.ERR_SERVER_NOT_RUNNING()));
    } else {
      this.once('close', callback);
    }
  }
  if (this._handle) {
    binding.close(this._handle.id);
    this._handle = null;
  }
  this._listeningId++;
  this._emitCloseIfDrained();
  return this;
};

Server.prototype._emitCloseIfDrained = function _emitCloseIfDrained() {
  if (this._handle || this._connections) return;
  nextTick(emitCloseNT, this);
};

Server.prototype.address = function address() {
  if (this._handle && this._pipeName === undefined) {
    const name = binding.name(this._handle.id, false);
    if (name !== undefined) {
      return { address: name[0], family: name[1], port: name[2] };
    }
  } else if (this._pipeName !== undefined) {
    return this._pipeName;
  }
  return null;
};

Server.prototype.getConnections = function getConnections(callback) {
  if (typeof callback === 'function') {
    nextTick(callback, null, this._connections);
  }
  return this;
};

Server.prototype.ref = function ref() {
  this._unref = false;
  if (this._handle) binding.ref(this._handle.id, true);
  return this;
};

Server.prototype.unref = function unref() {
  this._unref = true;
  if (this._handle) binding.ref(this._handle.id, false);
  return this;
};

if (Symbol.asyncDispose !== undefined) {
  Server.prototype[Symbol.asyncDispose] = function asyncDispose() {
    if (!this._handle) return Promise.resolve();
    return new Promise((resolve, reject) => {
      this.close((error) => (error ? reject(error) : resolve()));
    });
  };
}

Object.defineProperty(Server.prototype, 'listening', {
  configurable: true,
  enumerable: true,
  get() { return Boolean(this._handle); },
});

function createServer(options, connectionListener) {
  return new Server(options, connectionListener);
}

// The module -----------------------------------------------------------

function createConnection(...args) {
  const normalized = normalizeArgs(args);
  const [options] = normalized;
  const socket = new Socket(options);
  if (options.timeout) socket.setTimeout(options.timeout);
  return socket.connect(normalized);
}

module.exports = {
  _normalizeArgs: normalizeArgs,
  connect: createConnection,
  createConnection,
  createServer,
  getDefaultAutoSelectFamily: () => defaultAutoSelectFamily,
  setDefaultAutoSelectFamily(value) {
    validateBoolean(value, 'value');
    defaultAutoSelectFamily = value;
  },
  getDefaultAutoSelectFamilyAttemptTimeout: () => defaultAttemptTimeout,
  setDefaultAutoSelectFamilyAttemptTimeout(value) {
    validateAttemptTimeout(value, 'value');
    defaultAttemptTimeout = Math.max(value, 10);
  },
  isIP,
  isIPv4,
  isIPv6,
  Server,
  Socket,
  Stream: Socket,
};

for (const name of ['BlockList', 'SocketAddress']) {
  Object.defineProperty(module.exports, name, {
    configurable: true,
    enumerable: true,
    get() { throw new codes.ERR_NOT_SUPPORTED_YET(`net.${name}`); },
  });
}
