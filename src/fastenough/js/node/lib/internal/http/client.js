// ClientRequest: one request and the reading of its response.
'use strict';

const net = require('net');
const agents = require('internal/http/agent');
const { nextTick } = require('process');
const { codes } = require('internal/errors');
const { isURL, urlToHttpOptions, URL } = require('internal/url');
const { addAbortSignal } = require('internal/streams/add_abort_signal');
const finished = require('internal/streams/end_of_stream');
const { IncomingMessage } = require('internal/http/incoming');
const {
  OutgoingMessage,
  kNeedDrain,
  kOutHeaders,
  kUniqueHeaders,
  uniqueHeaders,
} = require('internal/http/outgoing');
const common = require('internal/http/common');
const { createParser, createIncoming, parseError, Buffer } = common;

const { Array, Boolean, Error, Number, Object, Symbol } = globalThis;

const kError = Symbol('kError');
const kPath = Symbol('kPath');
const kTimeoutListener = Symbol('kTimeoutListener');
const kSocketListeners = Symbol('kSocketListeners');

const invalidPath = /[^\u0021-\u00ff]/;

function connectionReset(message) {
  const error = new Error(message);
  error.code = 'ECONNRESET';
  return error;
}

function validateHost(host, name) {
  if (host !== null && host !== undefined && typeof host !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE(
      `options.${name}`, ['string', 'undefined', 'null'], host);
  }
  return host;
}

function unsupported(options) {
  if (options.insecureHTTPParser !== undefined &&
      typeof options.insecureHTTPParser !== 'boolean') {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'options.insecureHTTPParser', 'boolean', options.insecureHTTPParser);
  }
  if (options.insecureHTTPParser) {
    throw new codes.ERR_NOT_SUPPORTED_YET('insecureHTTPParser');
  }
}

function ClientRequest(input, options, callback) {
  OutgoingMessage.call(this);
  // An aborted `signal` destroys the request before the rest is set.
  this[kError] = null;
  this.res = null;

  if (typeof input === 'string') {
    input = urlToHttpOptions(new URL(input));
  } else if (isURL(input)) {
    input = urlToHttpOptions(input);
  } else {
    callback = options;
    options = input;
    input = null;
  }
  if (typeof options === 'function') {
    callback = options;
    options = input || {};
  } else {
    options = Object.assign(input || {}, options);
  }

  let agent = options.agent;
  const defaultAgent = options._defaultAgent || agents.globalAgent;
  if (agent === false) {
    agent = new defaultAgent.constructor();
  } else if (agent === null || agent === undefined) {
    if (typeof options.createConnection !== 'function') agent = defaultAgent;
  } else if (typeof agent.addRequest !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'options.agent', ['Agent-like Object', 'undefined', 'false'], agent);
  }
  this.agent = agent;

  const protocol = options.protocol || defaultAgent.protocol;
  const expected = agent?.protocol || defaultAgent.protocol;
  if (options.path) {
    const path = String(options.path);
    if (invalidPath.test(path)) {
      throw new codes.ERR_UNESCAPED_CHARACTERS('Request path');
    }
  }
  if (protocol !== expected) {
    throw new codes.ERR_INVALID_PROTOCOL(protocol, expected);
  }
  const defaultPort = options.defaultPort || agent?.defaultPort;
  const port = options.port = options.port || defaultPort || 80;
  const host = options.host = validateHost(options.hostname, 'hostname') ||
    validateHost(options.host, 'host') || 'localhost';
  const setHost = options.setHost !== undefined ? Boolean(options.setHost)
    : options.setDefaultHeaders !== false;
  this.socketPath = options.socketPath;

  if (options.timeout !== undefined) {
    if (typeof options.timeout !== 'number') {
      throw new codes.ERR_INVALID_ARG_TYPE('timeout', 'number',
                                           options.timeout);
    }
    if (!(options.timeout >= 0 && Number.isFinite(options.timeout))) {
      throw new codes.ERR_OUT_OF_RANGE(
        'timeout', 'a non-negative finite number', options.timeout);
    }
    this.timeout = options.timeout;
  }
  if (options.signal) {
    // The request answers to the signal; its socket is not given it.
    addAbortSignal(options.signal, this);
    delete options.signal;
  }

  let method = options.method;
  if (method !== null && method !== undefined && typeof method !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE('options.method', 'string', method);
  }
  if (method) {
    if (!common.isToken(method)) {
      throw new codes.ERR_INVALID_HTTP_TOKEN('Method', method);
    }
    method = this.method = method.toUpperCase();
  } else {
    method = this.method = 'GET';
  }

  const size = options.maxHeaderSize;
  if (size !== undefined && (typeof size !== 'number' || !(size >= 0))) {
    if (typeof size !== 'number') {
      throw new codes.ERR_INVALID_ARG_TYPE('maxHeaderSize', 'number', size);
    }
    throw new codes.ERR_OUT_OF_RANGE('maxHeaderSize', '>= 0', size);
  }
  this.maxHeaderSize = size;
  unsupported(options);
  this.joinDuplicateHeaders = options.joinDuplicateHeaders;
  this[kPath] = options.path || '/';
  if (callback) this.once('response', callback);

  this.useChunkedEncodingByDefault = !(method === 'GET' || method === 'HEAD' ||
    method === 'DELETE' || method === 'OPTIONS' || method === 'TRACE' ||
    method === 'CONNECT');

  this._ended = false;
  this.aborted = false;
  this.timeoutCb = null;
  this.upgradeOrConnect = false;
  this.parser = null;
  this.maxHeadersCount = null;
  this.reusedSocket = false;
  this.host = host;
  this.protocol = protocol;
  this[kTimeoutListener] = null;
  this[kUniqueHeaders] = uniqueHeaders(options.uniqueHeaders);

  if (this.agent) {
    if (!this.agent.keepAlive && !Number.isFinite(this.agent.maxSockets)) {
      this._last = true;
      this.shouldKeepAlive = false;
    } else {
      this._last = false;
      this.shouldKeepAlive = true;
    }
  }

  const headers = options.headers;
  const list = Array.isArray(headers);
  if (!list) {
    if (headers) {
      for (const key of Object.keys(headers)) {
        this.setHeader(key, headers[key]);
      }
    }
    if (host && !this.getHeader('host') && setHost) {
      let header = host;
      const colon = header.indexOf(':');
      if (colon !== -1 && header.includes(':', colon + 1) &&
          header[0] !== '[') {
        header = `[${header}]`;
      }
      if (port && +port !== defaultPort) header += `:${port}`;
      this.setHeader('Host', header);
    }
    if (options.auth && !this.getHeader('Authorization')) {
      this.setHeader('Authorization',
                     `Basic ${Buffer.from(options.auth).toString('base64')}`);
    }
  }
  const requestLine = `${this.method} ${this[kPath]} HTTP/1.1\r\n`;
  if (list) {
    this._storeHeader(requestLine, headers);
  } else if (this.getHeader('expect')) {
    if (this._header) throw new codes.ERR_HTTP_HEADERS_SENT('render');
    this._storeHeader(requestLine, this[kOutHeaders]);
  }

  if (this.agent) {
    this.agent.addRequest(this, options);
    return;
  }
  this._last = true;
  this.shouldKeepAlive = false;
  const connect = { ...options, path: options.socketPath || null };
  let done = false;
  const created = (error, socket) => {
    if (done) return;
    done = true;
    if (error) nextTick(() => this.emit('error', error));
    else this.onSocket(socket);
  };
  if (typeof options.createConnection === 'function') {
    try {
      const socket = options.createConnection(connect, created);
      if (socket) created(null, socket);
    } catch (error) {
      created(error);
    }
  } else {
    created(null, net.createConnection(connect));
  }
}

Object.setPrototypeOf(ClientRequest.prototype, OutgoingMessage.prototype);
Object.setPrototypeOf(ClientRequest, OutgoingMessage);

Object.defineProperty(ClientRequest.prototype, 'path', {
  get() { return this[kPath]; },
  set(value) {
    if (invalidPath.test(String(value))) {
      throw new codes.ERR_UNESCAPED_CHARACTERS('Request path');
    }
    this[kPath] = value;
  },
});

ClientRequest.prototype._implicitHeader = function _implicitHeader() {
  if (this._header) throw new codes.ERR_HTTP_HEADERS_SENT('render');
  this._storeHeader(`${this.method} ${this.path} HTTP/1.1\r\n`,
                    this[kOutHeaders]);
};

ClientRequest.prototype.abort = function abort() {
  if (this.aborted) return;
  this.aborted = true;
  nextTick(() => this.emit('abort'));
  this.destroy();
};

ClientRequest.prototype.destroy = function destroy(error) {
  if (this.destroyed) return this;
  this.destroyed = true;
  this._ended = false;
  this.res?._dump();
  this[kError] = error;
  this.socket?.destroy(error);
  return this;
};

// The socket is (or could not be) had.
ClientRequest.prototype.onSocket = function onSocket(socket, error) {
  // An error before the next tick is this request's already.
  if (socket && !error) {
    socket._httpMessage = this;
    socket.on('error', socketError);
  }
  nextTick(assign, this, socket, error);
};

function assign(request, socket, error) {
  const close = () => {
    request._closed = true;
    request.emit('close');
  };
  if (request.destroyed || request[kError]) {
    const fail = () => {
      if (!request.aborted && !error) {
        error = connectionReset('socket hang up');
      }
      if (request[kError]) error = request[kError];
      if (error) request.emit('error', error);
      close();
    };
    if (!socket) {
      fail();
    } else if (!error && request.agent && !socket.destroyed) {
      // Nothing was sent: the socket is still good for another request.
      socket.emit('free');
      socket.removeListener('error', socketError);
      fail();
    } else {
      socket.destroy(error || request[kError]);
      socket.removeListener('error', socketError);
      socket.once('error', () => {});
      finished(socket, (failure) => {
        error ||= failure?.code === 'ERR_STREAM_PREMATURE_CLOSE'
          ? null : failure;
        fail();
      });
    }
    return;
  }
  if (error) {
    request.destroyed = true;
    request.emit('error', error);
    close();
    return;
  }
  attach(request, socket);
  request._flush();
}

function attach(request, socket) {
  const parser = createParser(true, request.maxHeaderSize);
  if (request.method === 'HEAD' || request.method === 'CONNECT') {
    parser.expect(request.method);
  }
  if (typeof request.maxHeadersCount === 'number') {
    parser.maxHeaderPairs = request.maxHeadersCount * 2;
  }
  socket.parser = request.parser = parser;
  request.socket = socket;
  socket._httpMessage = request;
  const listeners = socket[kSocketListeners] = {
    error: socketError,
    data: socketData,
    end: socketEnd,
    close: socketClose,
    drain: socketDrain,
  };
  for (const name in listeners) {
    // `onSocket` listens for errors already.
    if (name !== 'error') socket.on(name, listeners[name]);
  }
  if (request.timeout !== undefined || request.agent?.options?.timeout) {
    listenTimeout(request);
  }
  socket.resume();
  request.emit('socket', socket);
}

function detach(socket) {
  const listeners = socket[kSocketListeners];
  if (!listeners) return;
  socket[kSocketListeners] = null;
  for (const name in listeners) socket.removeListener(name, listeners[name]);
  const request = socket._httpMessage;
  if (request?.[kTimeoutListener]) {
    socket.removeListener('timeout', request[kTimeoutListener]);
    request[kTimeoutListener] = null;
  }
  socket.parser = null;
  if (request) request.parser = null;
}

function listenTimeout(request) {
  if (request[kTimeoutListener] || !request.socket) return;
  const listener = request[kTimeoutListener] = () => {
    request.emit('timeout');
    request.res?.emit('timeout');
  };
  request.socket.on('timeout', listener);
}

ClientRequest.prototype.setTimeout = function setTimeout(msecs, callback) {
  if (this._ended) return this;
  if (callback) this.once('timeout', callback);
  const apply = () => {
    listenTimeout(this);
    const socket = this.socket;
    if (socket.connecting) {
      socket.once('connect', () => socket.setTimeout(msecs));
    } else {
      socket.setTimeout(msecs);
    }
  };
  if (this.socket) apply();
  else this.once('socket', apply);
  return this;
};

ClientRequest.prototype.clearTimeout = function clearTimeout(callback) {
  this.setTimeout(0, callback);
};

function deferToSocket(request, method, args) {
  const call = () => request.socket[method](...args);
  const whenConnected = () => {
    if (request.socket.connecting) request.socket.once('connect', call);
    else call();
  };
  if (request.socket) whenConnected();
  else request.once('socket', whenConnected);
}

ClientRequest.prototype.setNoDelay = function setNoDelay(...args) {
  deferToSocket(this, 'setNoDelay', args);
};

ClientRequest.prototype.setSocketKeepAlive = function (...args) {
  deferToSocket(this, 'setKeepAlive', args);
};

// The socket -------------------------------------------------------------

function fail(socket, request, error) {
  socket._hadError = true;
  detach(socket);
  socket.destroy();
  request.destroyed = true;
  request.emit('error', error);
  // The close listener is gone with the others.
  socket.once('close', () => {
    request._closed = true;
    request.emit('close');
  });
}

function socketError(error) {
  const request = this._httpMessage;
  if (request) {
    this._hadError = true;
    request.emit('error', error);
  }
  const listeners = this[kSocketListeners];
  if (listeners) {
    this.removeListener('data', listeners.data);
    this.removeListener('end', listeners.end);
  }
  this.destroy();
}

function socketDrain() {
  const request = this._httpMessage;
  if (request && !request.finished && request[kNeedDrain] &&
      request.writableLength === 0) {
    request[kNeedDrain] = false;
    request.emit('drain');
  }
}

function socketData(chunk) {
  const socket = this;
  const request = socket._httpMessage;
  const parser = socket.parser;
  if (!request || !parser) return;
  for (const event of parser.run(chunk)) {
    // A listener may have dropped the connection.
    if (socket.parser !== parser) return;
    switch (event[0]) {
      case 'headers':
        onResponse(socket, request, parser, event);
        break;
      case 'body':
        common.onBody(parser, socket, chunk, event[1], event[2]);
        break;
      case 'trailers':
        common.onTrailers(parser, event[1]);
        break;
      case 'complete':
        common.onComplete(parser, socket);
        break;
      case 'upgrade':
        onUpgrade(socket, request, parser, chunk.subarray(event[1]));
        return;
      default:
        fail(socket, request,
             parseError(event[1], event[2], event[3], chunk));
        return;
    }
  }
}

function socketEnd() {
  const socket = this;
  const request = socket._httpMessage;
  const parser = socket.parser;
  if (!request || !parser) return;
  for (const event of parser.run(null)) {
    if (event[0] === 'complete') {
      common.onComplete(parser, socket);
    } else if (!request.res) {
      fail(socket, request, parseError(event[1], event[2], event[3], null));
      return;
    }
  }
  if (!request.res && !socket._hadError) {
    socket._hadError = true;
    request.emit('error', connectionReset('socket hang up'));
  }
  socket.destroy();
}

function socketClose() {
  const socket = this;
  const request = socket._httpMessage;
  if (!request) return;
  detach(socket);
  const response = request.res;
  request.destroyed = true;
  if (response) {
    if (!response.complete) response.destroy(connectionReset('aborted'));
    request._closed = true;
    request.emit('close');
    if (!response.aborted && response.readable) response.push(null);
    return;
  }
  if (!socket._hadError) {
    socket._hadError = true;
    request.emit('error', connectionReset('socket hang up'));
  }
  request._closed = true;
  request.emit('close');
}

// The response -----------------------------------------------------------

function onResponse(socket, request, parser, event) {
  if (request.res) {
    // A second response to one request.
    socket.destroy();
    return;
  }
  const response = createIncoming(
    IncomingMessage, parser, socket, event, request.joinDuplicateHeaders);
  const status = response.statusCode;
  const [keepAlive, upgrade] = [event[8], event[9]];
  if (upgrade) {
    response._skipped = true;
    request.res = response;
    return;
  }
  if (status < 200 && status >= 100 && status !== 101) {
    response._skipped = true;
    if (status === 100) request.emit('continue');
    request.emit('information', {
      statusCode: status,
      statusMessage: response.statusMessage,
      httpVersion: response.httpVersion,
      httpVersionMajor: response.httpVersionMajor,
      httpVersionMinor: response.httpVersionMinor,
      headers: response.headers,
      rawHeaders: response.rawHeaders,
    });
    return;
  }
  request.res = response;
  response.req = request;
  if (request.shouldKeepAlive && !keepAlive) request.shouldKeepAlive = false;
  response.on('end', responseEnd);
  request.on('finish', requestFinish);
  socket.on('timeout', responseTimeout);
  if (request.aborted || !request.emit('response', response)) {
    response._dump();
  }
}

function responseTimeout() {
  // The request's own listener tells the response; this only keeps a
  // response with a listener informed when there is none.
  const request = this._httpMessage;
  if (request && !request[kTimeoutListener]) request.res?.emit('timeout');
}

function onUpgrade(socket, request, parser, head) {
  const response = request.res;
  const name = request.method === 'CONNECT' ? 'connect' : 'upgrade';
  detach(socket);
  socket.removeListener('timeout', responseTimeout);
  socket.emit('agentRemove');
  socket._httpMessage = null;
  // So that a new 'data' listener starts the reading again.
  socket._readableState.flowing = null;
  response.complete = true;
  response.req = request;
  response.upgrade = true;
  if (request.listenerCount(name) > 0) {
    request.upgradeOrConnect = true;
    request.emit(name, response, socket, head);
  } else {
    socket.destroy();
  }
  request.destroyed = true;
  request._closed = true;
  request.emit('close');
}

function responseEnd() {
  const request = this.req;
  const socket = request.socket;
  request._ended = true;
  if (!request.shouldKeepAlive) {
    socket.destroySoon?.() ?? socket.end();
  } else if (request.writableFinished && !this.aborted) {
    release(request);
  }
}

function requestFinish() {
  if (this.shouldKeepAlive && this._ended) release(this);
}

// Give the socket back: the request is over.
function release(request) {
  const socket = request.socket;
  if (!socket?.[kSocketListeners]) return;
  socket.removeListener('timeout', responseTimeout);
  // The pool reads `_httpMessage` when the socket is free.
  detach(socket);
  if (request.timeoutCb) socket.setTimeout(0);
  request.destroyed = true;
  if (request.res) request.res.socket = null;
  nextTick(() => {
    request._closed = true;
    request.emit('close');
    socket.emit('free');
  });
}

module.exports = { ClientRequest };
