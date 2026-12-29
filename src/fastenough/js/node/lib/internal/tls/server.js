// `tls.Server` (`internal/tls/server`): a `net.Server` that wraps each
// connection in a `TLSSocket` and gives it out once the handshake is over.
'use strict';

const net = require('net');
const { codes } = require('internal/errors');
const { TLSSocket, kTlsError } = require('internal/tls/socket');
const {
  SecureContext, createSecureContext, convertALPNProtocols,
} = require('internal/tls/secure_context');
const { validateFunction, validateNumber } = require('internal/net/validate');
const { isArrayBufferView } = require('internal/util/types');

const { Boolean, Object, Reflect, RegExp, Symbol } = globalThis;
const { setPrototypeOf } = Object;
const NetServer = net.Server;

const kContext = Symbol('kContext');
const kContexts = Symbol('kContexts');
const kOptions = Symbol('kOptions');

function Server(options, listener) {
  if (!(this instanceof Server)) return new Server(options, listener);
  if (typeof options === 'function') {
    listener = options;
    options = {};
  } else if (options === undefined || options === null) {
    options = {};
  } else if (typeof options !== 'object') {
    throw new codes.ERR_INVALID_ARG_TYPE('options', 'Object', options);
  }
  const { handshakeTimeout = 120000, SNICallback, ALPNCallback } = options;
  validateNumber(handshakeTimeout, 'options.handshakeTimeout');
  if (SNICallback) validateFunction(SNICallback, 'options.SNICallback');
  if (ALPNCallback) {
    validateFunction(ALPNCallback, 'options.ALPNCallback');
    if (options.ALPNProtocols) {
      throw new codes.ERR_TLS_ALPN_CALLBACK_WITH_PROTOCOLS();
    }
  }
  const { ticketKeys } = options;
  if (ticketKeys !== undefined && !isArrayBufferView(ticketKeys)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'options.ticketKeys', ['Buffer', 'TypedArray', 'DataView'], ticketKeys);
  }
  if (ticketKeys !== undefined) {
    throw new codes.ERR_NOT_SUPPORTED_YET('tls option "ticketKeys"');
  }
  const alpn = {};
  if (options.ALPNProtocols) {
    convertALPNProtocols(options.ALPNProtocols, alpn);
  }
  this[kContexts] = [];
  this[kOptions] = {
    requestCert: Boolean(options.requestCert),
    rejectUnauthorized: options.rejectUnauthorized !== false,
    ALPNProtocols: alpn.ALPNProtocols,
    ALPNCallback,
    SNICallback: SNICallback ||
      ((servername, done) => done(null, contextFor(this, servername))),
    handshakeTimeout,
    allowHalfOpen: Boolean(options.allowHalfOpen),
    highWaterMark: options.highWaterMark,
    pauseOnConnect: Boolean(options.pauseOnConnect),
  };
  this.setSecureContext(options);
  Reflect.apply(NetServer, this, [{
    // The TLS socket decides how a connection ends.
    allowHalfOpen: true,
    noDelay: options.noDelay,
    keepAlive: options.keepAlive,
    keepAliveInitialDelay: options.keepAliveInitialDelay,
    highWaterMark: options.highWaterMark,
  }, onConnection]);
  if (listener) this.on('secureConnection', listener);
}

setPrototypeOf(Server.prototype, NetServer.prototype);
setPrototypeOf(Server, NetServer);

Server.prototype.setSecureContext = function setSecureContext(options) {
  if (options === null || typeof options !== 'object') {
    throw new codes.ERR_INVALID_ARG_TYPE('options', 'Object', options);
  }
  this[kContext] = createSecureContext(options);
};

Server.prototype.addContext = function addContext(servername, context) {
  if (!servername) throw new codes.ERR_TLS_REQUIRED_SERVER_NAME();
  const pattern = servername
    .replace(/[-[\]{}()+?.,\\^$|#]/g, '\\$&')
    .replace(/\*/g, '[^.]*');
  this[kContexts].push([
    new RegExp(`^${pattern}$`),
    context instanceof SecureContext ? context : createSecureContext(context),
  ]);
};

// The last context added for a name wins.
function contextFor(server, servername) {
  const contexts = server[kContexts];
  for (let i = contexts.length - 1; i >= 0; i--) {
    if (contexts[i][0].test(servername)) return contexts[i][1];
  }
  return undefined;
}

for (const name of ['getTicketKeys', 'setTicketKeys']) {
  Server.prototype[name] = function unsupported() {
    throw new codes.ERR_NOT_SUPPORTED_YET(`tls.Server.${name}`);
  };
}

function onConnection(raw) {
  const server = this;
  const options = server[kOptions];
  const socket = new TLSSocket(raw, {
    ...options,
    isServer: true,
    secureContext: server[kContext],
  });
  socket.server = server;
  socket._server = null;
  socket[kTlsError] = (error) => server.emit('tlsClientError', error, socket);
  const late = () => {
    const tell = socket[kTlsError];
    socket[kTlsError] = undefined;
    socket.destroy();
    tell?.(new codes.ERR_TLS_HANDSHAKE_TIMEOUT(), socket);
  };
  if (options.handshakeTimeout > 0) {
    socket.setTimeout(options.handshakeTimeout, late);
  }
  socket.once('secure', () => {
    if (options.handshakeTimeout > 0) socket.setTimeout(0, late);
    socket[kTlsError] = undefined;
    if (options.pauseOnConnect) socket.pause();
    server.emit('secureConnection', socket);
  });
}

function createServer(options, listener) {
  return new Server(options, listener);
}

module.exports = { Server, createServer };
