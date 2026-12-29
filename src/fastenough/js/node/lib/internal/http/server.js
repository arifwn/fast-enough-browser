// http.Server and ServerResponse.
'use strict';

const net = require('net');
const EventEmitter = require('events');
const { nextTick } = require('process');
const { codes } = require('internal/errors');
const { IncomingMessage } = require('internal/http/incoming');
const {
  OutgoingMessage,
  kNeedDrain,
  kOutHeaders,
  kUniqueHeaders,
  uniqueHeaders,
  validateHeaderName,
  validateHeaderValue,
} = require('internal/http/outgoing');
const common = require('internal/http/common');
const STATUS_CODES = require('internal/http/status');
const { createParser, createIncoming, parseError, Buffer } = common;

const { Array, Date, Error, Number, Object, Set, String, Symbol } = globalThis;

const kIncomingMessage = Symbol('IncomingMessage');
const kServerResponse = Symbol('ServerResponse');
const kConnections = Symbol('kConnections');
const kCheckingInterval = Symbol('kConnectionsCheckingInterval');
const kState = Symbol('kConnectionState');
const kContinuePending = Symbol('kContinuePending');

const linkValue = /^(?:<[^>]*>)(?:\s*;\s*[^;"\s]+(?:=(")?[^;"\s]*\1)?)*$/;

// ServerResponse ---------------------------------------------------------

function ServerResponse(req, options) {
  OutgoingMessage.call(this, options);
  if (req.method === 'HEAD') this._hasBody = false;
  this.req = req;
  this.sendDate = true;
  this._sent100 = false;
  this._expect_continue = false;
  if (req.httpVersionMajor < 1 || req.httpVersionMinor < 1) {
    this.useChunkedEncodingByDefault =
      common.chunkExpression.test(rawHeader(req, 'te') ?? '');
    this.shouldKeepAlive = false;
  }
}

Object.setPrototypeOf(ServerResponse.prototype, OutgoingMessage.prototype);
Object.setPrototypeOf(ServerResponse, OutgoingMessage);

ServerResponse.prototype.statusCode = 200;
ServerResponse.prototype.statusMessage = undefined;

function closeResponse() {
  if (this._httpMessage) emitClose(this._httpMessage);
}

function emitClose(message) {
  if (message._closed) return;
  message.destroyed = true;
  message._closed = true;
  message.emit('close');
}

ServerResponse.prototype.assignSocket = function assignSocket(socket) {
  if (socket._httpMessage) throw new codes.ERR_HTTP_SOCKET_ASSIGNED();
  socket._httpMessage = this;
  socket.on('close', closeResponse);
  this.socket = socket;
  this.emit('socket', socket);
  this._flush();
};

ServerResponse.prototype.detachSocket = function detachSocket(socket) {
  socket.removeListener('close', closeResponse);
  socket._httpMessage = null;
  this.socket = null;
};

function headerLine(name, value) {
  validateHeaderName(name);
  validateHeaderValue(name, value);
  return `${name}: ${value}\r\n`;
}

ServerResponse.prototype.writeInformation =
  function writeInformation(statusCode, headers, callback) {
    if (this._header) throw new codes.ERR_HTTP_HEADERS_SENT('write');
    checkInteger(statusCode, 'statusCode', 100, 199);
    if (statusCode === 101) {
      throw new codes.ERR_HTTP_INVALID_STATUS_CODE(statusCode);
    }
    let head = `HTTP/1.1 ${statusCode} ` +
      `${STATUS_CODES[statusCode] || 'unknown'}\r\n`;
    if (headers !== undefined && headers !== null) {
      if (Array.isArray(headers)) {
        if (headers.length && Array.isArray(headers[0])) {
          for (const [name, value] of headers) head += headerLine(name, value);
        } else {
          if (headers.length % 2 !== 0) {
            throw new codes.ERR_INVALID_ARG_VALUE('headers', headers);
          }
          for (let i = 0; i < headers.length; i += 2) {
            head += headerLine(headers[i], headers[i + 1]);
          }
        }
      } else {
        checkObject(headers, 'headers');
        for (const key of Object.keys(headers)) {
          head += headerLine(key, headers[key]);
        }
      }
    }
    return this._writeRaw(`${head}\r\n`, 'ascii', callback);
  };

ServerResponse.prototype.writeContinue = function writeContinue(callback) {
  this.writeInformation(100, null, callback);
  this._sent100 = true;
};

ServerResponse.prototype.writeProcessing = function writeProcessing(callback) {
  this.writeInformation(102, null, callback);
};

ServerResponse.prototype.writeEarlyHints = function (hints, callback) {
  checkObject(hints, 'hints');
  let { link } = hints;
  if (link === null || link === undefined) return;
  const links = Array.isArray(link) ? link : [link];
  for (const each of links) {
    if (typeof each !== 'string' || !linkValue.test(each)) {
      throw new codes.ERR_INVALID_ARG_VALUE(
        'hints', Array.isArray(link) ? each : link,
        'must be an array or string of format ' +
        '"</styles.css>; rel=preload; as=style"');
    }
  }
  link = links.join(', ');
  if (link.length === 0) return;
  if (common.hasInvalidHeaderChar(link)) {
    throw new codes.ERR_INVALID_CHAR('header content', 'Link');
  }
  const headers = Object.create(null);
  headers.Link = link;
  for (const key of Object.keys(hints)) {
    if (key !== 'link') headers[key] = hints[key];
  }
  this.writeInformation(103, headers, callback);
};

ServerResponse.prototype._implicitHeader = function _implicitHeader() {
  this.writeHead(this.statusCode);
};

ServerResponse.prototype.writeHead = function writeHead(statusCode, reason,
                                                       headers) {
  if (this._header) throw new codes.ERR_HTTP_HEADERS_SENT('write');
  const code = statusCode | 0;
  if (code < 100 || code > 999) {
    throw new codes.ERR_HTTP_INVALID_STATUS_CODE(statusCode);
  }
  if (typeof reason === 'string') {
    this.statusMessage = reason;
  } else {
    this.statusMessage ||= STATUS_CODES[code] || 'unknown';
    headers ??= reason;
  }
  this.statusCode = code;
  // With headers kept by setHeader, these are added to them.
  if (this[kOutHeaders]) {
    if (Array.isArray(headers)) {
      if (headers.length % 2 !== 0) {
        throw new codes.ERR_INVALID_ARG_VALUE('headers', headers);
      }
      for (let i = 0; i < headers.length; i += 2) {
        this.removeHeader(headers[i]);
      }
      for (let i = 0; i < headers.length; i += 2) {
        if (headers[i]) this.appendHeader(headers[i], headers[i + 1]);
      }
    } else if (headers) {
      for (const key of Object.keys(headers)) {
        if (key) this.setHeader(key, headers[key]);
      }
    }
    headers = this[kOutHeaders];
  }
  if (common.hasInvalidHeaderChar(this.statusMessage)) {
    throw new codes.ERR_INVALID_CHAR('statusMessage');
  }
  if (code === 204 || code === 304 || (code >= 100 && code <= 199)) {
    this._hasBody = false;
  }
  // The client still waits to be asked for its body.
  if (this._expect_continue && !this._sent100) this.shouldKeepAlive = false;
  this._storeHeader(`HTTP/1.1 ${code} ${this.statusMessage}\r\n`, headers);
  return this;
};

// Options ----------------------------------------------------------------

function checkInteger(value, name, min, max = Number.MAX_SAFE_INTEGER) {
  if (typeof value !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'number', value);
  }
  if (!Number.isInteger(value)) {
    throw new codes.ERR_OUT_OF_RANGE(name, 'an integer', value);
  }
  if (value < min || value > max) {
    throw new codes.ERR_OUT_OF_RANGE(name, `>= ${min} && <= ${max}`, value);
  }
  return value;
}

function checkType(value, name, type) {
  if (typeof value !== type) {
    throw new codes.ERR_INVALID_ARG_TYPE(name, type, value);
  }
}

function checkObject(value, name) {
  if (value === null || Array.isArray(value) || typeof value !== 'object') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'object', value);
  }
}

// Set the options of an http (or https) server on `this`.
function storeHTTPOptions(options) {
  this[kIncomingMessage] = options.IncomingMessage || IncomingMessage;
  this[kServerResponse] = options.ServerResponse || ServerResponse;
  if (options.maxHeaderSize !== undefined) {
    checkInteger(options.maxHeaderSize, 'maxHeaderSize', 0);
  }
  this.maxHeaderSize = options.maxHeaderSize;
  if (options.insecureHTTPParser !== undefined) {
    checkType(options.insecureHTTPParser, 'options.insecureHTTPParser',
              'boolean');
    if (options.insecureHTTPParser) {
      throw new codes.ERR_NOT_SUPPORTED_YET('insecureHTTPParser');
    }
  }
  this.insecureHTTPParser = options.insecureHTTPParser;

  const number = (name, fallback) => {
    const value = options[name];
    this[name] = value === undefined ? fallback
      : checkInteger(value, name, 0);
  };
  number('requestTimeout', 300_000);
  number('headersTimeout', Math.min(60_000, this.requestTimeout));
  if (this.requestTimeout > 0 && this.headersTimeout > 0 &&
      this.headersTimeout > this.requestTimeout) {
    throw new codes.ERR_OUT_OF_RANGE('headersTimeout', '<= requestTimeout',
                                     options.headersTimeout);
  }
  number('keepAliveTimeout', 5_000);
  number('keepAliveTimeoutBuffer', 1000);
  number('connectionsCheckingInterval', 30_000);

  const flag = (name, fallback) => {
    const value = options[name];
    if (value !== undefined) checkType(value, `options.${name}`, 'boolean');
    this[name] = value ?? fallback;
  };
  flag('requireHostHeader', true);
  flag('joinDuplicateHeaders', undefined);
  flag('rejectNonStandardBodyWrites', false);

  const upgrade = options.shouldUpgradeCallback;
  if (upgrade !== undefined) {
    checkType(upgrade, 'options.shouldUpgradeCallback', 'function');
  }
  this.shouldUpgradeCallback = upgrade ?? function () {
    return this.listenerCount('upgrade') > 0;
  };
}

// Connections ------------------------------------------------------------

function setupConnectionsTracking() {
  this[kConnections] ||= new Set();
  if (this[kCheckingInterval]) clearInterval(this[kCheckingInterval]);
  this[kCheckingInterval] = setInterval(
    checkConnections, this.connectionsCheckingInterval, this).unref();
}

function httpServerPreClose(server) {
  server.closeIdleConnections();
  clearInterval(server[kCheckingInterval]);
}

// Close the connections whose request takes too long to arrive.
function checkConnections(server) {
  const limit = (value) =>
    (Number.isFinite(value) && value >= 0 ? value : 0);
  const headers = limit(server.headersTimeout);
  const request = limit(server.requestTimeout);
  if (headers === 0 && request === 0) return;
  const now = Date.now();
  for (const state of [...server[kConnections]]) {
    if (state.started === null) continue;
    const age = now - state.started;
    if ((headers !== 0 && !state.headersDone && age >= headers) ||
        (request !== 0 && age >= request)) {
      state.started = null;
      socketError.call(state.socket, new codes.ERR_HTTP_REQUEST_TIMEOUT());
    }
  }
}

// Server -----------------------------------------------------------------

function Server(options, requestListener) {
  if (!(this instanceof Server)) return new Server(options, requestListener);
  if (typeof options === 'function') {
    requestListener = options;
    options = {};
  } else if (options == null) {
    options = {};
  } else {
    checkObject(options, 'options');
  }
  storeHTTPOptions.call(this, options);
  Reflect.apply(net.Server, this, [{
    allowHalfOpen: true,
    noDelay: options.noDelay ?? true,
    keepAlive: options.keepAlive,
    keepAliveInitialDelay: options.keepAliveInitialDelay,
    highWaterMark: options.highWaterMark,
  }]);
  if (requestListener) this.on('request', requestListener);
  this.httpAllowHalfOpen = false;
  this.on('connection', connectionListener);
  this.on('listening', setupConnectionsTracking);
  this.timeout = 0;
  this.maxHeadersCount = null;
  this.maxRequestsPerSocket = 0;
  this[kUniqueHeaders] = uniqueHeaders(options.uniqueHeaders);
}

Object.setPrototypeOf(Server.prototype, net.Server.prototype);
Object.setPrototypeOf(Server, net.Server);

Server.prototype.close = function close(...args) {
  httpServerPreClose(this);
  Reflect.apply(net.Server.prototype.close, this, args);
  return this;
};

Server.prototype.closeAllConnections = function closeAllConnections() {
  if (!this[kConnections]) return;
  for (const state of [...this[kConnections]]) state.socket.destroy();
};

// Those with no request on the way and no response owed.
Server.prototype.closeIdleConnections = function closeIdleConnections() {
  if (!this[kConnections]) return;
  for (const state of [...this[kConnections]]) {
    if (!state.parser.idle() || state.receiving) continue;
    const response = state.socket._httpMessage;
    if (response && !response.finished) continue;
    state.socket.destroy();
  }
};

Server.prototype.setTimeout = function setTimeout(msecs, callback) {
  this.timeout = msecs;
  if (callback) this.on('timeout', callback);
  return this;
};

Server.prototype[Symbol.asyncDispose] = async function () {
  await new Promise((resolve, reject) => {
    this.close((error) => (error ? reject(error) : resolve()));
  });
};

// A 'request' listener that rejects, with `captureRejections`.
Server.prototype[EventEmitter.captureRejectionSymbol] =
  function (error, event, ...args) {
    if (event !== 'request') {
      net.Server.prototype[Symbol.for('nodejs.rejection')]?.call(
        this, error, event, ...args);
      return;
    }
    const response = args[1];
    if (!response.headersSent && !response.writableEnded) {
      for (const name of response.getHeaderNames()) response.removeHeader(name);
      response.statusCode = 500;
      response.end(STATUS_CODES[500]);
    } else {
      response.destroy();
    }
  };

// One connection ---------------------------------------------------------

function connectionListener(socket) {
  const server = this;
  socket.server = server;
  if (server.timeout && typeof socket.setTimeout === 'function') {
    socket.setTimeout(server.timeout);
  }
  socket.on('timeout', socketTimeout);
  const count = typeof server.maxHeadersCount === 'number'
    ? server.maxHeadersCount : null;
  const parser = createParser(false, server.maxHeaderSize, count);
  if (count !== null) parser.maxHeaderPairs = count * 2;
  socket.parser = parser;
  const state = {
    server,
    socket,
    parser,
    // Responses that wait for their turn, and requests not yet answered.
    outgoing: [],
    incoming: [],
    outgoingData: 0,
    requests: 0,
    keepAliveTimeoutSet: false,
    // When the request now arriving began, for the timeouts.
    started: Date.now(),
    receiving: false,
    headersDone: false,
    onPendingData: null,
    listeners: null,
  };
  state.onPendingData = (delta) => {
    state.outgoingData += delta;
    socketDrain(state);
  };
  state.listeners = {
    data: (chunk) => socketData(state, chunk),
    end: () => socketEnd(state),
    close: () => socketClose(state),
    drain: () => socketDrain(state),
  };
  server[kConnections] ||= new Set();
  server[kConnections].add(state);
  for (const name in state.listeners) socket.on(name, state.listeners[name]);
  socket.on('error', socketError);
  socket.setEncoding = refuseEncoding;
  socket._paused = false;
}

function refuseEncoding() {
  throw new codes.ERR_HTTP_SOCKET_ENCODING();
}

function socketDrain(state) {
  const { socket } = state;
  if (socket._paused &&
      !(state.outgoingData > socket.writableHighWaterMark)) {
    socket._paused = false;
    socket.resume();
  }
  const response = socket._httpMessage;
  if (response && !response.finished && response[kNeedDrain] &&
      response.writableLength === 0) {
    response[kNeedDrain] = false;
    response.emit('drain');
  }
}

function socketTimeout() {
  const request = this.parser?.incoming;
  const told = [
    request && !request.complete && request.emit('timeout', this),
    this._httpMessage && this._httpMessage.emit('timeout', this),
    this.server.emit('timeout', this),
  ];
  if (!told[0] && !told[1] && !told[2]) this.destroy();
}

function release(state) {
  state.server[kConnections].delete(state);
  state.socket.parser = null;
}

function socketClose(state) {
  release(state);
  const reset = () => {
    const error = new Error('aborted');
    error.code = 'ECONNRESET';
    return error;
  };
  for (const list of [state.incoming, state.outgoing]) {
    while (list.length) list.shift().destroy(reset());
  }
}

function socketEnd(state) {
  const { server, socket, parser } = state;
  for (const event of parser.run(null)) {
    if (event[0] === 'error') {
      socketError.call(socket, parseError(event[1], event[2], event[3], null));
      return;
    }
  }
  if (!server.httpAllowHalfOpen) {
    socket.end();
  } else if (state.outgoing.length) {
    state.outgoing[state.outgoing.length - 1]._last = true;
  } else if (socket._httpMessage) {
    socket._httpMessage._last = true;
  } else {
    socket.end();
  }
}

function socketData(state, chunk) {
  const { socket, parser } = state;
  if (state.started === null) state.started = Date.now();
  const events = parser.run(chunk);
  for (let i = 0; i < events.length; i++) {
    if (socket.destroyed) return;
    const event = events[i];
    switch (event[0]) {
      case 'headers':
        state.receiving = state.headersDone = true;
        onRequest(state, event);
        break;
      case 'body':
        if (parser.incoming.upgrade) {
          parser.incoming.push(chunk.subarray(event[1], event[2]));
        } else {
          common.onBody(parser, socket, chunk, event[1], event[2]);
        }
        break;
      case 'trailers':
        common.onTrailers(parser, event[1]);
        break;
      case 'complete':
        state.started = null;
        state.receiving = state.headersDone = false;
        common.onComplete(parser, socket);
        break;
      case 'upgrade':
        if (parser.incoming.upgrade) {
          onUpgrade(state, parser.incoming, chunk.subarray(event[1]));
        } else {
          // Nobody takes it: go on as HTTP. As in Node, what came in the
          // same packet after the request is dropped.
          parser.resume();
        }
        return;
      default:
        socketError.call(socket,
                         parseError(event[1], event[2], event[3], chunk));
        return;
    }
  }
  // A message has begun that is not complete.
  if (state.started === null && !parser.idle()) state.started = Date.now();
}

function onUpgrade(state, request, head) {
  const { server, socket } = state;
  const name = request.method === 'CONNECT' ? 'connect' : 'upgrade';
  for (const event in state.listeners) {
    socket.removeListener(event, state.listeners[event]);
  }
  socket.removeListener('error', socketError);
  socket.removeListener('timeout', socketTimeout);
  release(state);
  if (server.listenerCount(name) > 0) {
    // So that a new 'data' listener starts the reading again.
    socket._readableState.flowing = null;
    server.emit(name, request, socket, head);
  } else {
    socket.destroy();
  }
}

// Node's default answers to a request it cannot take.
function refusal(code) {
  const status = code === 'HPE_HEADER_OVERFLOW' ? 431
    : code === 'HPE_CHUNK_EXTENSIONS_OVERFLOW' ? 413
      : code === 'ERR_HTTP_REQUEST_TIMEOUT' ? 408 : 400;
  return `HTTP/1.1 ${status} ${STATUS_CODES[status]}\r\n` +
    'Connection: close\r\n\r\n';
}

function noop() {}

function socketError(error) {
  this.removeListener('error', socketError);
  if (this.listenerCount('error', noop) === 0) this.on('error', noop);
  if (!this.server.emit('clientError', error, this)) {
    if (this.writable &&
        (!this._httpMessage || !this._httpMessage._headerSent)) {
      this.write(refusal(error.code), 'latin1');
    }
    this.destroy(error);
  }
}

// A request's head has arrived.
function onRequest(state, event) {
  const { server, socket, parser } = state;
  const request = createIncoming(
    server[kIncomingMessage], parser, socket, event,
    server.joinDuplicateHeaders);
  const keepAlive = event[8];
  if (state.keepAliveTimeoutSet) {
    socket.setTimeout(server.timeout || 0);
    state.keepAliveTimeoutSet = false;
  }
  if (request.upgrade) {
    request.upgrade = request.method === 'CONNECT' ||
      !!server.shouldUpgradeCallback(request);
    if (request.upgrade) return;
  }
  state.incoming.push(request);
  if (!socket._paused &&
      (socket._writableState.needDrain ||
       state.outgoingData >= socket.writableHighWaterMark)) {
    socket._paused = true;
    socket.pause();
  }

  const response = new server[kServerResponse](request, {
    highWaterMark: socket.writableHighWaterMark,
    rejectNonStandardBodyWrites: server.rejectNonStandardBodyWrites,
  });
  response._keepAliveTimeout = server.keepAliveTimeout;
  response._maxRequestsPerSocket = server.maxRequestsPerSocket;
  response._onPendingData = state.onPendingData;
  response[kState] = state;
  response.shouldKeepAlive = keepAlive;
  response[kUniqueHeaders] = server[kUniqueHeaders];
  if (socket._httpMessage) state.outgoing.push(response);
  else response.assignSocket(socket);
  response.on('finish', responseFinished);

  if (request.httpVersionMajor === 1 && request.httpVersionMinor === 1) {
    if (server.requireHostHeader && rawHeader(request, 'host') === undefined) {
      response.writeHead(400, ['Connection', 'close']);
      response.end();
      return;
    }
    const limit = server.maxRequestsPerSocket;
    if (typeof limit === 'number' && limit > 0) {
      state.requests++;
      response.maxRequestsOnConnectionReached = limit <= state.requests;
      if (limit < state.requests) {
        server.emit('dropRequest', request, socket);
        response.writeHead(503);
        response.end();
        return;
      }
    }
    const expect = rawHeader(request, 'expect');
    if (expect !== undefined) {
      if (common.continueExpression.test(expect)) {
        response._expect_continue = true;
        if (server.listenerCount('checkContinue') > 0) {
          server.emit('checkContinue', request, response);
        } else {
          response.writeContinue();
          server.emit('request', request, response);
        }
      } else if (server.listenerCount('checkExpectation') > 0) {
        server.emit('checkExpectation', request, response);
      } else {
        response.writeHead(417);
        response.end();
      }
      return;
    }
  }
  server.emit('request', request, response);
}

// The first value of a header, without making `headers`.
function rawHeader(request, name) {
  const raw = request.rawHeaders;
  for (let i = 0; i < raw.length; i += 2) {
    if (raw[i].length === name.length && raw[i].toLowerCase() === name) {
      return raw[i + 1];
    }
  }
  return undefined;
}

function responseFinished() {
  const state = this[kState];
  const { server, socket } = state;
  const request = this.req;
  state.incoming.shift();
  // Nobody is reading the request's body: read it away.
  if (!request._consuming && !request._readableState.resumeScheduled) {
    request._dump();
  }
  this.detachSocket(socket);
  nextTick(emitClose, this);
  if (this._last) {
    socket.destroySoon?.() ?? socket.end();
  } else if (state.outgoing.length === 0) {
    const allowance = (value, fallback) =>
      (Number.isFinite(value) && value >= 0 ? value : fallback);
    const timeout = allowance(server.keepAliveTimeout, 0);
    if (timeout && typeof socket.setTimeout === 'function') {
      socket.setTimeout(
        timeout + allowance(server.keepAliveTimeoutBuffer, 1000));
      state.keepAliveTimeoutSet = true;
    }
  } else {
    state.outgoing.shift().assignSocket(socket);
  }
}

module.exports = {
  STATUS_CODES,
  Server,
  ServerResponse,
  connectionListener,
  httpServerPreClose,
  kCheckingInterval,
  kIncomingMessage,
  kServerResponse,
  setupConnectionsTracking,
  storeHTTPOptions,
};
