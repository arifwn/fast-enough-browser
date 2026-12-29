// require('https'): the `http` client and server over `tls`.
'use strict';

const tls = require('tls');
const {
  Agent: HttpAgent, ClientRequest, Server: HttpServer,
} = require('http');
const {
  connectionListener,
  httpServerPreClose,
  setupConnectionsTracking,
  storeHTTPOptions,
} = require('internal/http/server');
const { kUniqueHeaders, uniqueHeaders } = require('internal/http/outgoing');
const { isURL, urlToHttpOptions, URL } = require('internal/url');
const { isArrayBufferView, isArrayBuffer } = require('internal/util/types');

const {
  Array, Map, Object, Reflect, Set, String, Symbol, Uint8Array, WeakMap,
} = globalThis;
const { apply } = Reflect;
const { from: bufferFrom } = require('buffer').Buffer;

// Marks a request that has a `checkServerIdentity` of its own: what it
// accepts says nothing about another request, so its socket is never shared.
const kOwnCheck = Symbol('kOwnCheck');
let ownChecks = 0;

// The names of agent options -------------------------------------------

const identities = new WeakMap();
let lastIdentity = 0;

// A text that is equal only for values TLS cannot tell apart. Every part
// says its own length, so no value can be read as two.
function optionKey(value, seen) {
  if (typeof value === 'string') return `s${value.length}:${value}`;
  if (isArrayBufferView(value)) {
    const text = bufferFrom(value.buffer, value.byteOffset, value.byteLength)
      .toString('base64');
    return `v${value.byteLength}:${text}`;
  }
  if (isArrayBuffer(value)) return optionKey(new Uint8Array(value), seen);
  if (value === null || (typeof value !== 'object' &&
                         typeof value !== 'function')) {
    return `p${String(value)};`;
  }
  const prototype = Object.getPrototypeOf(value);
  const plain = prototype === Object.prototype || prototype === null;
  // Arrays and `{ pem, passphrase }` by what they hold, the rest (a
  // `SecureContext`, a function) by which object it is.
  if ((Array.isArray(value) || plain) && !seen?.includes(value)) {
    const inner = seen === undefined ? [value] : [...seen, value];
    const array = Array.isArray(value);
    const parts = array
      ? value.map((item) => optionKey(item, inner))
      : Object.keys(value).sort().map((name) =>
        optionKey(name, inner) + optionKey(value[name], inner));
    return `${array ? 'a' : 'o'}${parts.length}:` +
      parts.map((part) => `${part.length}:${part}`).join('');
  }
  let id = identities.get(value);
  if (id === undefined) {
    id = ++lastIdentity;
    identities.set(value, id);
  }
  return `i${id};`;
}

// Every option that changes what a connection is or what it accepts, in the
// order Node writes them.
const named = [
  'ca', 'cert', 'clientCertEngine', 'ciphers', 'key', 'pfx',
  'rejectUnauthorized', 'servername', 'minVersion', 'maxVersion',
  'secureProtocol', 'crl', 'honorCipherOrder', 'ecdhCurve', 'dhparam',
  'secureOptions', 'sessionIdContext', 'sigalgs', 'privateKeyIdentifier',
  'privateKeyEngine', 'secureContext', 'allowPartialTrustChain',
  'ALPNProtocols', 'certificateCompression', 'minDHSize', 'pskCallback',
  'requestOCSP', 'session',
];

// These say something also when false or zero.
const whenDefined = new Set([
  'rejectUnauthorized', 'honorCipherOrder', 'secureOptions',
  'allowPartialTrustChain', 'minDHSize', 'requestOCSP',
]);

// Node writes these as they are.
const scalar = new Set([
  'clientCertEngine', 'ciphers', 'rejectUnauthorized', 'servername',
  'minVersion', 'maxVersion', 'secureProtocol', 'honorCipherOrder',
  'ecdhCurve', 'dhparam', 'secureOptions', 'sessionIdContext',
  'privateKeyIdentifier', 'privateKeyEngine',
]);

function fieldKey(option, options) {
  const value = options[option];
  if (whenDefined.has(option) ? value === undefined : !value) return '';
  if (option === 'servername' && value === options.host) return '';
  if (scalar.has(option) && typeof value !== 'object' &&
      !String(value).includes(':')) {
    return String(value);
  }
  const key = optionKey(value);
  if (option !== 'key' && option !== 'pfx') return key;
  // The passphrase that opens it belongs to it.
  const { passphrase } = options;
  return `${key}:${passphrase ? optionKey(passphrase) : ''}`;
}

// Agent ----------------------------------------------------------------

function Agent(options) {
  if (!(this instanceof Agent)) return new Agent(options);
  options = { __proto__: null, ...options };
  options.defaultPort ??= 443;
  options.protocol ??= 'https:';
  apply(HttpAgent, this, [options]);
  this.maxCachedSessions = this.options.maxCachedSessions ?? 100;
  this._sessionCache = new Map();
}

Object.setPrototypeOf(Agent.prototype, HttpAgent.prototype);
Object.setPrototypeOf(Agent, HttpAgent);

Agent.prototype.getName = function getName(options = {}) {
  let name = apply(HttpAgent.prototype.getName, this, [options]);
  for (const option of named) name += `:${fieldKey(option, options)}`;
  if (options[kOwnCheck]) name += `:${options[kOwnCheck]}`;
  return name;
};

Agent.prototype.addRequest = function addRequest(request, options, port,
                                                localAddress) {
  const check = options?.checkServerIdentity;
  if (check !== undefined && check !== tls.checkServerIdentity &&
      options[kOwnCheck] === undefined &&
      this.options.checkServerIdentity === undefined) {
    options = { ...options, [kOwnCheck]: ++ownChecks };
  }
  return apply(HttpAgent.prototype.addRequest, this,
               [request, options, port, localAddress]);
};

Agent.prototype.createConnection = function createConnection(...args) {
  // `(options)`, `(port, options)` or `(port, host, options)`.
  const found = args.slice(0, 3).find(
    (value) => value !== null && typeof value === 'object');
  let options = { ...found };
  if (typeof args[0] === 'number') options.port = args[0];
  if (typeof args[1] === 'string') options.host = args[1];

  const key = options._agentKey;
  const reuse = key && !options[kOwnCheck];
  if (reuse) {
    const session = this._getSession(key);
    if (session) options = { session, ...options };
  }
  const socket = tls.connect(options);
  if (options[kOwnCheck]) socket[kOwnCheck] = true;
  if (reuse) {
    socket.on('session', (session) => this._cacheSession(key, session));
    socket.once('close', (hadError) => {
      if (hadError) this._evictSession(key);
    });
  }
  return socket;
};

Agent.prototype.keepSocketAlive = function keepSocketAlive(socket) {
  if (socket[kOwnCheck]) return false;
  return apply(HttpAgent.prototype.keepSocketAlive, this, [socket]);
};

Agent.prototype._getSession = function _getSession(key) {
  return this._sessionCache.get(key);
};

// The oldest name makes room for a new one.
Agent.prototype._cacheSession = function _cacheSession(key, session) {
  if (this.maxCachedSessions === 0) return;
  const cache = this._sessionCache;
  if (!cache.has(key) && cache.size >= this.maxCachedSessions) {
    cache.delete(cache.keys().next().value);
  }
  cache.set(key, session);
};

Agent.prototype._evictSession = function _evictSession(key) {
  this._sessionCache.delete(key);
};

// Server ---------------------------------------------------------------

function Server(options, requestListener) {
  if (!(this instanceof Server)) return new Server(options, requestListener);
  if (typeof options === 'function') {
    requestListener = options;
    options = {};
  } else if (options === undefined || options === null) {
    options = {};
  } else if (typeof options !== 'object' || Array.isArray(options)) {
    throw new (require('internal/errors').codes.ERR_INVALID_ARG_TYPE)(
      'options', 'object', options);
  }
  storeHTTPOptions.call(this, options);
  const protocols = options.ALPNProtocols || options.ALPNCallback
    ? {} : { ALPNProtocols: ['http/1.1'] };
  apply(tls.Server, this, [{ noDelay: true, ...protocols, ...options }]);
  // The connection is HTTP's when the handshake is over.
  this.on('secureConnection', connectionListener);
  if (requestListener) this.on('request', requestListener);
  this.httpAllowHalfOpen = false;
  this.timeout = 0;
  this.maxHeadersCount = null;
  this.maxRequestsPerSocket = 0;
  this[kUniqueHeaders] = uniqueHeaders(options.uniqueHeaders);
  this.on('tlsClientError', function onTlsClientError(error, socket) {
    if (!this.emit('clientError', error, socket)) socket.destroy(error);
  });
  this.on('listening', setupConnectionsTracking);
}

Object.setPrototypeOf(Server.prototype, tls.Server.prototype);
Object.setPrototypeOf(Server, tls.Server);

Server.prototype.closeAllConnections =
  HttpServer.prototype.closeAllConnections;
Server.prototype.closeIdleConnections =
  HttpServer.prototype.closeIdleConnections;
Server.prototype.setTimeout = HttpServer.prototype.setTimeout;

Server.prototype.close = function close(...args) {
  httpServerPreClose(this);
  apply(tls.Server.prototype.close, this, args);
  return this;
};

Server.prototype[Symbol.asyncDispose] =
  HttpServer.prototype[Symbol.asyncDispose];

function createServer(options, requestListener) {
  return new Server(options, requestListener);
}

// Requests --------------------------------------------------------------

function request(...args) {
  let options = {};
  if (typeof args[0] === 'string') {
    options = urlToHttpOptions(new URL(args.shift()));
  } else if (isURL(args[0])) {
    options = urlToHttpOptions(args.shift());
  }
  if (args[0] && typeof args[0] !== 'function') {
    Object.assign(options, args.shift());
  }
  options._defaultAgent = module.exports.globalAgent;
  return new ClientRequest(options, ...args);
}

function get(url, options, callback) {
  const req = request(url, options, callback);
  req.end();
  return req;
}

module.exports = {
  Agent,
  globalAgent: new Agent(
    { keepAlive: true, scheduling: 'lifo', timeout: 5000 }),
  Server,
  createServer,
  get,
  request,
};
