// `tls.TLSSocket` (`internal/tls/socket`): TLS over any `Duplex`, its
// transport. The bytes that arrive are fed to the binding, which gives back
// plaintext and the bytes to send; nothing in the binding calls into JS.
//
// It is a `net.Socket` without a handle of its own: what concerns the
// connection (addresses, keep-alive, `ref`) goes to the transport.
'use strict';

const net = require('net');
const Duplex = require('internal/streams/duplex');
const { codes } = require('internal/errors');
const { Buffer } = require('buffer');
const { nextTick } = require('process');
const { disconnected, fromBinding } = require('internal/tls/errors');
const {
  SecureContext, createSecureContext, alpnNames,
} = require('internal/tls/secure_context');
const { checkServerIdentity } = require('internal/tls/identity');
const binding = internalBinding('tls');

const {
  Boolean, JSON, Map, Object, Reflect, Symbol,
} = globalThis;
const { parse } = JSON;
const { from: bufferFrom, concat, byteLength } = Buffer;
const { defineProperty, setPrototypeOf } = Object;
const NetSocket = net.Socket;

const kState = Symbol('kState');
const kTransport = Symbol('kTransport');
// What a `tls.Server` wants told instead of `'error'` before the handshake
// is over, and the chooser of the context a `ClientHello` asks for.
const kTlsError = Symbol('kTlsError');
const kSelect = Symbol('kSelect');
const kStart = Symbol('kStart');

function toBuffer(chunk, encoding) {
  return typeof chunk === 'string' ? bufferFrom(chunk, encoding) : chunk;
}

function TLSSocket(socket, options = {}) {
  if (!(this instanceof TLSSocket)) return new TLSSocket(socket, options);
  const isServer = Boolean(options.isServer);
  Reflect.apply(NetSocket, this, [{
    allowHalfOpen: options.allowHalfOpen,
    highWaterMark: options.highWaterMark,
  }]);
  this.encrypted = true;
  this.authorized = false;
  this.authorizationError = null;
  this.alpnProtocol = null;
  this.servername = null;
  this.secureConnecting = !isServer;
  this[kTransport] = null;
  this[kState] = {
    options, isServer,
    secureContext: options.secureContext ??
      (isServer ? null : createSecureContext(options)),
    id: 0, contextNumber: 0, secure: false, info: null,
    // The write and the end that wait for the handshake.
    write: null, final: null,
    hello: null, choosing: false,
    peerClosed: false, broken: false, session: undefined, saved: false, verification: null,
    read: 0, written: 0, referenced: true,
  };
  if (isServer && options.secureContext !== undefined &&
      !(options.secureContext instanceof SecureContext)) {
    this[kState].secureContext = createSecureContext(options.secureContext);
  }
  if (socket !== undefined && socket !== null) this._attach(socket);
}

setPrototypeOf(TLSSocket.prototype, NetSocket.prototype);
setPrototypeOf(TLSSocket, NetSocket);

// Take over `transport`.
TLSSocket.prototype._attach = function _attach(transport) {
  const state = this[kState];
  this[kTransport] = transport;
  // The end of the transport must not end it before we say goodbye.
  if ('allowHalfOpen' in transport) transport.allowHalfOpen = true;
  transport.on('data', (chunk) => onData(this, chunk));
  transport.on('end', () => onEnd(this));
  transport.on('error', (error) => {
    // A reset after the alert that already told why adds nothing.
    if (this[kState].broken) onEnd(this);
    else fail(this, error);
  });
  transport.on('close', () => onClose(this));
  if (transport.connecting) {
    this.connecting = true;
    transport.once('connect', () => {
      this.connecting = false;
      this._unrefTimer();
      this.emit('connect');
      this.emit('ready');
    });
  } else if (state.isServer) {
    transport.resume();
  }
};

// Begin the handshake of a client; a server waits for the `ClientHello`.
TLSSocket.prototype[kStart] = function start() {
  const state = this[kState];
  if (this.destroyed || state.isServer || state.id !== 0) return;
  const transport = this[kTransport];
  if (transport.connecting) {
    transport.once('connect', () => this[kStart]());
    return;
  }
  const { options, secureContext } = state;
  const verify = options.rejectUnauthorized === false ? 'none' : 'required';
  let context;
  try {
    context = secureContext.native(
      false, verify, alpnNames(options.ALPNProtocols));
  } catch (error) {
    this.destroy(error);
    return;
  }
  const token = options.session
    ? toBuffer(options.session).toString('latin1') : undefined;
  if (!open(this, context, options.servername, token)) return;
  state.session = token;
  transport.resume();
  pump(this);
};
TLSSocket.prototype._start = TLSSocket.prototype[kStart];

function open(socket, context, servername, token) {
  const state = socket[kState];
  const id = binding.open(context, servername, token);
  if (typeof id === 'string') {
    fail(socket, fromBinding(id).error);
    return false;
  }
  state.id = id;
  state.contextNumber = context;
  return true;
}

// Send what the engine has queued.
function flush(socket, callback) {
  const state = socket[kState];
  const out = state.id === 0 ? undefined : binding.take(state.id);
  const transport = socket[kTransport];
  if (out === undefined || transport.destroyed || transport.writableEnded) {
    if (callback !== undefined) callback();
    return;
  }
  transport.write(bufferFrom(out), callback);
}

function onData(socket, chunk) {
  const state = socket[kState];
  if (socket.destroyed) return;
  socket._unrefTimer();
  if (state.id === 0) {
    if (state.isServer) onHello(socket, chunk);
    return;
  }
  binding.feed(state.id, chunk);
  pump(socket);
}

// A server's first bytes: the context to answer with depends on them.
function onHello(socket, chunk) {
  const state = socket[kState];
  // One buffer and not a list: a client may send a byte at a time.
  state.hello = state.hello === null ? chunk : concat([state.hello, chunk]);
  if (state.choosing) return;
  const found = binding.hello(state.hello);
  if (found === undefined) return;
  state.choosing = true;
  const hello = found === false
    ? { servername: null, alpn: [] } : parse(found);
  socket.servername = hello.servername || false;
  socket[kSelect](hello, (error, secureContext, alpn) => {
    if (socket.destroyed || state.id !== 0) return;
    if (error) {
      // A protocol nobody speaks is told to the client.
      if (error.code === 'ERR_SSL_NO_APPLICATION_PROTOCOL') {
        const transport = socket[kTransport];
        transport.write(bufferFrom(binding.alert(0, 120)));
      }
      fail(socket, error);
      return;
    }
    const { options } = state;
    const requestCert = Boolean(options.requestCert);
    const verify = !requestCert ? 'none'
      : options.rejectUnauthorized === false ? 'optional' : 'required';
    let context;
    try {
      context = secureContext.native(true, verify, alpn);
    } catch (problem) {
      fail(socket, problem);
      return;
    }
    if (!open(socket, context, null, undefined)) return;
    const bytes = state.hello;
    state.hello = null;
    binding.feed(state.id, bytes);
    pump(socket);
  });
}

// The context and protocols for a `ClientHello`: what `SNICallback` says
// for its name, and what `ALPNCallback` or the list says for its protocols.
TLSSocket.prototype[kSelect] = function select(hello, done) {
  const state = this[kState];
  const { options } = state;
  let answered = false;
  const choose = (secureContext) => {
    let alpn;
    try {
      if (secureContext === null || secureContext === undefined) {
        state.secureContext ??= createSecureContext(options);
        secureContext = state.secureContext;
      } else if (!(secureContext instanceof SecureContext)) {
        secureContext = createSecureContext(secureContext);
      }
      alpn = protocolsFor(options, hello);
    } catch (error) {
      done(error);
      return;
    }
    done(null, secureContext, alpn);
  };
  if (!hello.servername || !options.SNICallback) {
    choose(null);
    return;
  }
  const answer = (error, secureContext) => {
    if (answered) return;
    answered = true;
    if (error) done(error);
    else choose(secureContext);
  };
  try {
    options.SNICallback(hello.servername, answer);
  } catch (error) {
    answer(error);
  }
};

function protocolsFor(options, hello) {
  if (options.ALPNCallback && hello.alpn.length > 0) {
    const chosen = options.ALPNCallback({
      servername: hello.servername || false, protocols: [...hello.alpn],
    });
    if (chosen === undefined) throw noProtocol();
    if (!hello.alpn.includes(chosen)) {
      throw new codes.ERR_TLS_ALPN_CALLBACK_INVALID_RESULT(chosen, hello.alpn);
    }
    return [chosen];
  }
  const ours = alpnNames(options.ALPNProtocols);
  if (ours.length > 0 && hello.alpn.length > 0 &&
      !hello.alpn.some((name) => ours.includes(name))) {
    throw noProtocol();
  }
  return ours;
}

function noProtocol() {
  const error = new globalThis.Error('SSL routines::no application protocol');
  error.library = 'SSL routines';
  error.reason = 'no application protocol';
  error.code = 'ERR_SSL_NO_APPLICATION_PROTOCOL';
  return error;
}

// Do what the bytes fed so far allow.
function pump(socket) {
  const state = socket[kState];
  if (!state.secure) {
    const done = binding.handshake(state.id);
    if (done === false) {
      flush(socket);
      return;
    }
    if (done !== true) {
      handshakeFailed(socket, done);
      return;
    }
    onSecure(socket);
  }
  readAll(socket);
}

function handshakeFailed(socket, text) {
  const state = socket[kState];
  const { error, verify } = fromBinding(text);
  if (error.code === 'ECONNRESET') {
    fail(socket, hangUp(socket));
    return;
  }
  if (verify) {
    // As Node, which closes without a word when a certificate is bad.
    socket.authorizationError = error.code;
    fail(socket, state.isServer ? disconnected('socket hang up') : error);
    return;
  }
  flush(socket);
  fail(socket, error);
}

function hangUp(socket) {
  const state = socket[kState];
  if (state.isServer) return disconnected('socket hang up');
  const error = disconnected('Client network socket disconnected before ' +
                             'secure TLS connection was established');
  const { options } = state;
  error.path = options.path;
  error.host = options.host;
  error.port = options.port;
  error.localAddress = options.localAddress;
  return error;
}

// The handshake is over.
function onSecure(socket) {
  const state = socket[kState];
  const { options, isServer } = state;
  state.secure = true;
  const info = parse(binding.info(state.id));
  state.info = info;
  socket.secureConnecting = false;
  socket.alpnProtocol = info.alpn ?? false;
  let problem = null;
  if (isServer) {
    if (options.requestCert) {
      const chain = parse(binding.certificates(state.id));
      if (chain.length === 0) {
        socket.authorizationError = 'UNABLE_TO_GET_ISSUER_CERT';
      } else {
        socket.authorized = true;
      }
    }
  } else {
    socket.servername = options.servername || false;
    problem = checkPeer(socket, info);
    if (socket.destroyed) return;
    if (problem === null) {
      socket.authorized = true;
    } else {
      socket.authorizationError = problem.code || problem.message;
      if (options.rejectUnauthorized !== false) {
        // Nothing is sent: the server sees the connection close.
        fail(socket, problem);
        return;
      }
    }
  }
  noteSession(socket);
  flush(socket);
  // What was written and ended before this goes first.
  const { write, final } = state;
  state.write = null;
  state.final = null;
  if (write !== null) write();
  if (final !== null) final();
  if (socket.destroyed) return;
  socket.emit('secure');
  if (!isServer) socket.emit('secureConnect');
}

// What is wrong with the server's certificate, or null.
function checkPeer(socket, info) {
  const state = socket[kState];
  const { options } = state;
  if (info.reused && state.session !== undefined) {
    const earlier = binding.verificationOf(state.session);
    state.verification = earlier ?? null;
  } else if (options.rejectUnauthorized === false) {
    state.verification = binding.verify(state.id) ?? null;
  }
  if (state.verification !== null) {
    return fromBinding(state.verification).error;
  }
  // A resumed session was checked for this name when it was made.
  const name = options.servername || options.host || 'localhost';
  if (info.reused && state.session !== undefined &&
      checkedNames.get(state.session) === name) {
    return null;
  }
  const check = options.checkServerIdentity || checkServerIdentity;
  return check(name, socket.getPeerCertificate(true)) ?? null;
}

// Which name each session token was checked for. The binding keeps as many
// sessions; a name that is forgotten is checked again.
const checkedNames = new Map();
const MAX_CHECKED_NAMES = 100;

function noteSession(socket) {
  const state = socket[kState];
  if (state.isServer || state.saved) return;
  const token = binding.session(state.id, state.verification);
  if (token === undefined) return;
  state.saved = true;
  state.session = token;
  const { options } = state;
  if (socket.authorized) {
    checkedNames.set(token, options.servername || options.host || 'localhost');
    if (checkedNames.size > MAX_CHECKED_NAMES) {
      checkedNames.delete(checkedNames.keys().next().value);
    }
  }
  socket.emit('session', bufferFrom(token, 'latin1'));
}

function readAll(socket) {
  const state = socket[kState];
  while (!socket.destroyed && !state.peerClosed && !state.broken) {
    const got = binding.read(state.id);
    if (got === undefined) break;
    if (got === true) {
      state.peerClosed = true;
      socket.push(null);
      if (socket.readableLength === 0) socket.read(0);
    } else if (typeof got === 'string') {
      // As Node: the error is told, and the connection ends as the
      // transport does.
      state.broken = true;
      flush(socket);
      socket.emit('error', fromBinding(got).error);
      return;
    } else {
      noteSession(socket);
      if (socket.destroyed) return;
      const chunk = bufferFrom(got);
      state.read += chunk.length;
      if (!socket.push(chunk) && !socket.destroyed) {
        socket[kTransport].pause();
      }
    }
  }
  if (socket.destroyed) return;
  noteSession(socket);
  // Alerts and key updates have answers.
  flush(socket);
}

function onEnd(socket) {
  const state = socket[kState];
  if (socket.destroyed || state.peerClosed) return;
  if (!state.secure) {
    if (state.isServer) {
      fail(socket, hangUp(socket));
      return;
    }
    // As Node, `'end'` comes before the error.
    socket.once('end', () => fail(socket, hangUp(socket)));
    socket.push(null);
    socket.read(0);
    return;
  }
  if (state.broken) {
    state.peerClosed = true;
    socket.push(null);
    socket.read(0);
    return;
  }
  binding.feed(state.id, undefined);
  readAll(socket);
}

function onClose(socket) {
  if (socket.destroyed) return;
  const state = socket[kState];
  if (!state.secure) {
    if (!socket[kTransport].readableEnded) fail(socket, hangUp(socket));
  }
  else if (!state.peerClosed && !socket[kTransport].readableEnded) {
    socket.destroy();
  }
}

// Destroy for an error. A server has its own event for one that comes
// before the handshake is over.
function fail(socket, error) {
  if (socket.destroyed) return;
  const state = socket[kState];
  const tell = socket[kTlsError];
  if (!state.secure && tell !== undefined) {
    socket[kTlsError] = undefined;
    socket.destroy();
    tell(error, socket);
  } else {
    socket.destroy(error);
  }
}

// The stream ----------------------------------------------------------

Object.assign(TLSSocket.prototype, {
  _read() {
    const transport = this[kTransport];
    if (transport !== null && this[kState].secure) transport.resume();
  },

  _write(data, encoding, callback) {
    writeData(this, toBuffer(data, encoding), callback);
  },

  _writev(chunks, callback) {
    writeData(this, concat(chunks.map(
      (entry) => toBuffer(entry.chunk, entry.encoding))), callback);
  },

  // Half-close: `close_notify`, then the end of the transport.
  _final(callback) {
    const state = this[kState];
    if (!state.secure) {
      state.final = () => this._final(callback);
      this[kStart]?.();
      return;
    }
    binding.shutdown(state.id);
    const transport = this[kTransport];
    if (transport.destroyed || transport.writableEnded) {
      callback();
      return;
    }
    flush(this);
    transport.end(() => callback());
  },

  _destroy(error, callback) {
    const state = this[kState];
    const { write, final } = state;
    state.write = null;
    state.final = null;
    if (state.id !== 0) {
      binding.free(state.id);
      state.id = 0;
    }
    state.hello = null;
    this[kTransport]?.destroy();
    Reflect.apply(NetSocket.prototype._destroy, this, [error, callback]);
    if (write !== null || final !== null) {
      const closed = new codes.ERR_SOCKET_CLOSED_BEFORE_CONNECTION();
      if (write !== null) nextTick(write, closed);
    }
  },
});

function writeData(socket, data, callback) {
  const state = socket[kState];
  if (!state.secure) {
    state.write = (error) => {
      if (error) callback(error);
      else writeData(socket, data, callback);
    };
    if (!state.isServer && socket[kTransport] !== null) socket[kStart]();
    return;
  }
  if (state.id === 0 || socket[kTransport].destroyed) {
    callback(new codes.ERR_SOCKET_CLOSED());
    return;
  }
  socket._unrefTimer();
  const problem = binding.write(state.id, data);
  if (problem !== undefined) {
    callback(fromBinding(problem).error);
    return;
  }
  state.written += data.byteLength;
  flush(socket, callback);
}

// The connection ------------------------------------------------------

Object.assign(TLSSocket.prototype, {
  _getsockname() {
    return this[kTransport]?._getsockname?.() ?? {};
  },

  _getpeername() {
    return this[kTransport]?._getpeername?.() ?? {};
  },

  setNoDelay(enable) {
    this[kTransport]?.setNoDelay?.(enable);
    return this;
  },

  setKeepAlive(enable, initialDelay) {
    this[kTransport]?.setKeepAlive?.(enable, initialDelay);
    return this;
  },

  ref() {
    this[kTransport]?.ref?.();
    return this;
  },

  unref() {
    this[kTransport]?.unref?.();
    return this;
  },

  resetAndDestroy() {
    const transport = this[kTransport];
    if (transport?.resetAndDestroy) transport.resetAndDestroy();
    this.destroy();
    return this;
  },

  // TLS ----------------------------------------------------------------

  getProtocol() {
    if (this.destroyed) return null;
    const { info, options } = this[kState];
    return info?.protocol ?? options.maxVersion ?? 'TLSv1.3';
  },

  getCipher() {
    if (this.destroyed) return null;
    const found = this[kState].info?.cipher;
    if (!found) return undefined;
    const { standardName } = require('internal/tls/certificate');
    return {
      name: found[0], standardName: standardName(found[0]), version: found[1],
    };
  },

  getPeerCertificate(detailed) {
    if (this.destroyed) return null;
    const state = this[kState];
    if (!state.secure) return {};
    const { chainObject } = require('internal/tls/certificate');
    return chainObject(parse(binding.certificates(state.id)),
                       Boolean(detailed));
  },

  getCertificate() {
    if (this.destroyed) return null;
    const { contextNumber } = this[kState];
    if (contextNumber === 0) return {};
    const found = parse(binding.own(contextNumber));
    if (found === null) return {};
    return require('internal/tls/certificate').toObject(found);
  },

  isSessionReused() {
    return Boolean(this[kState].info?.reused);
  },

  getSession() {
    const { session } = this[kState];
    return session === undefined ? undefined : bufferFrom(session, 'latin1');
  },

  setServername(name) {
    if (typeof name !== 'string') {
      throw new codes.ERR_INVALID_ARG_TYPE('name', 'string', name);
    }
    if (this[kState].isServer) throw new codes.ERR_TLS_SNI_FROM_SERVER();
    this[kState].options.servername = name;
  },

  renegotiate(options, callback) {
    const error = new codes.ERR_TLS_RENEGOTIATION_DISABLED();
    if (typeof callback === 'function') nextTick(callback, error);
    return false;
  },

  disableRenegotiation() {},
  enableTrace() {},
  setMaxSendFragment() { return false; },
});

for (const name of ['exportKeyingMaterial', 'getEphemeralKeyInfo',
  'getFinished', 'getPeerFinished', 'getPeerX509Certificate',
  'getSharedSigalgs', 'getTLSTicket', 'getX509Certificate']) {
  TLSSocket.prototype[name] = function unsupported() {
    throw new codes.ERR_NOT_SUPPORTED_YET(`tls.TLSSocket.${name}`);
  };
}

function getter(get) {
  return { configurable: true, enumerable: false, get };
}

Object.defineProperties(TLSSocket.prototype, {
  pending: getter(function() {
    return this[kTransport] === null || Boolean(this.connecting);
  }),
  bytesRead: getter(function() { return this[kState].read; }),
  bytesWritten: getter(function() {
    let bytes = this[kState].written;
    for (const entry of this.writableBuffer ?? []) {
      bytes += byteLength(entry.chunk, entry.encoding);
    }
    return bytes;
  }),
});

// `tls.connect` -------------------------------------------------------

function connect(...args) {
  const [given, callback] = net._normalizeArgs(args);
  const options = {
    rejectUnauthorized: true,
    checkServerIdentity,
    ...given,
  };
  if (options.checkServerIdentity !== undefined &&
      typeof options.checkServerIdentity !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'options.checkServerIdentity', 'function', options.checkServerIdentity);
  }
  // `(port, host, options)` and `(path, options)` carry options as well.
  for (const value of args) {
    if (value !== given && typeof value === 'object' && value !== null) {
      Object.assign(options, value);
      break;
    }
  }
  const { servername } = options;
  if (servername && net.isIP(servername)) {
    require('process').emitWarning(
      'Setting the TLS ServerName to an IP address is not permitted by ' +
      'RFC 6066. This will be ignored in a future version.',
      'DeprecationWarning', 'DEP0123');
  }
  const socket = new TLSSocket(undefined, options);
  if (callback !== null) socket.once('secureConnect', callback);
  if (options.timeout) socket.setTimeout(options.timeout);
  if (options.socket !== undefined && options.socket !== null) {
    socket._attach(options.socket);
    socket[kStart]();
    return socket;
  }
  const transport = new NetSocket({
    allowHalfOpen: true,
    noDelay: options.noDelay,
    keepAlive: options.keepAlive,
    keepAliveInitialDelay: options.keepAliveInitialDelay,
  });
  const { timeout, ...rest } = options;
  transport.connect(rest, () => socket[kStart]());
  for (const event of ['lookup', 'connectionAttempt',
    'connectionAttemptFailed', 'connectionAttemptTimeout']) {
    transport.on(event, (...values) => socket.emit(event, ...values));
  }
  socket._attach(transport);
  return socket;
}

module.exports = { TLSSocket, connect, kTlsError };
