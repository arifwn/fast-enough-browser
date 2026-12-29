// OutgoingMessage: what a ClientRequest and a ServerResponse share. It holds
// headers until the first byte goes, frames the body (Content-Length or
// chunked) and keeps what is written before a socket is its own.
'use strict';

const { Stream } = require('internal/streams/legacy');
const { getDefaultHighWaterMark } = require('internal/streams/state');
const { Buffer } = require('buffer');
const { nextTick } = require('process');
const { codes } = require('internal/errors');
const { isToken, hasInvalidHeaderChar, chunkExpression } =
  require('internal/http/common');

const { Array, Date, Math, Object, Set, Symbol, Uint8Array } = globalThis;

const kOutHeaders = Symbol('kOutHeaders');
const kNeedDrain = Symbol('kNeedDrain');
const kSocket = Symbol('kSocket');
const kCorked = Symbol('kCorked');
const kChunks = Symbol('kChunks');
const kChunksLength = Symbol('kChunksLength');
const kUniqueHeaders = Symbol('kUniqueHeaders');
const kBytesWritten = Symbol('kBytesWritten');
const kErrored = Symbol('kErrored');
const kWritableFinished = Symbol('kWritableFinished');
const kEndCallbacks = Symbol('kEndCallbacks');
const kFlushError = Symbol('kFlushError');
const kHighWaterMark = Symbol('kHighWaterMark');
const kRejectBodyWrites = Symbol('kRejectBodyWrites');

const nop = () => {};
const closeExpression = /(?:^|\W)close(?:$|\W)/i;
const crlf = Buffer.from('\r\n');

let dateValue = null;
let dateSecond = 0;

// The `Date` header line, made once a second.
function dateLine() {
  const now = Date.now();
  const second = Math.floor(now / 1000);
  if (second !== dateSecond) {
    dateSecond = second;
    dateValue = `Date: ${new Date(now).toUTCString()}\r\n`;
  }
  return dateValue;
}

function OutgoingMessage(options) {
  Stream.call(this);
  this.outputData = [];
  this.outputSize = 0;
  this.writable = true;
  this.destroyed = false;
  this._last = false;
  this.chunkedEncoding = false;
  this.shouldKeepAlive = true;
  this.maxRequestsOnConnectionReached = false;
  this._defaultKeepAlive = true;
  this.useChunkedEncodingByDefault = true;
  this.sendDate = false;
  this._removedConnection = false;
  this._removedContLen = false;
  this._removedTE = false;
  this.strictContentLength = false;
  this[kBytesWritten] = 0;
  this._contentLength = null;
  this._hasBody = true;
  this._trailer = '';
  this[kNeedDrain] = false;
  this.finished = false;
  this._headerSent = false;
  this[kCorked] = 0;
  this[kChunks] = [];
  this[kChunksLength] = 0;
  this._closed = false;
  this[kSocket] = null;
  this._header = null;
  this[kOutHeaders] = null;
  this._keepAliveTimeout = 0;
  this._onPendingData = nop;
  this[kErrored] = null;
  this[kWritableFinished] = false;
  this[kEndCallbacks] = null;
  this[kFlushError] = null;
  this[kHighWaterMark] = options?.highWaterMark ?? getDefaultHighWaterMark();
  this[kRejectBodyWrites] = options?.rejectNonStandardBodyWrites ?? false;
}

Object.setPrototypeOf(OutgoingMessage.prototype, Stream.prototype);
Object.setPrototypeOf(OutgoingMessage, Stream);

function getter(name, get, set) {
  Object.defineProperty(OutgoingMessage.prototype, name,
                        { configurable: true, enumerable: false, get, set });
}

getter('errored', function () { return this[kErrored]; });
getter('closed', function () { return this._closed; });
getter('writableFinished', function () { return this[kWritableFinished]; });
getter('writableObjectMode', () => false);
getter('writableCorked', function () { return this[kCorked]; });
getter('writableEnded', function () { return this.finished; });
getter('writableNeedDrain', function () {
  return !this.destroyed && !this.finished && this[kNeedDrain];
});
getter('writableHighWaterMark', function () {
  return this[kSocket] ? this[kSocket].writableHighWaterMark
    : this[kHighWaterMark];
});
getter('writableLength', function () {
  let buffered = this[kChunksLength];
  if (buffered !== 0) {
    buffered += buffered.toString(16).length + 4 +
      (!this._headerSent && this._header !== null ? this._header.length : 0);
  }
  return this.outputSize + buffered +
    (this[kSocket] ? this[kSocket].writableLength : 0);
});
getter('headersSent', function () { return !!this._header; });
getter('connection', function () { return this[kSocket]; },
       function (value) { this.socket = value; });
getter('socket', function () { return this[kSocket]; }, function (value) {
  for (let i = 0; i < this[kCorked]; i++) {
    value?.cork();
    this[kSocket]?.uncork();
  }
  this[kSocket] = value;
});

// Headers ----------------------------------------------------------------

function validateHeaderName(name, label) {
  if (typeof name !== 'string' || !isToken(name)) {
    throw new codes.ERR_INVALID_HTTP_TOKEN(label || 'Header name', name);
  }
}

function validateHeaderValue(name, value) {
  if (value === undefined) {
    throw new codes.ERR_HTTP_INVALID_HEADER_VALUE(value, name);
  }
  if (hasInvalidHeaderChar(value)) {
    throw new codes.ERR_INVALID_CHAR('header content', name);
  }
}

function assertUnsent(message, action) {
  if (message._header) throw new codes.ERR_HTTP_HEADERS_SENT(action);
}

// Headers set one at a time are kept by lower case name as [name, value].
OutgoingMessage.prototype.setHeader = function setHeader(name, value) {
  assertUnsent(this, 'set');
  validateHeaderName(name);
  validateHeaderValue(name, value);
  let headers = this[kOutHeaders];
  if (headers === null) this[kOutHeaders] = headers = Object.create(null);
  headers[name.toLowerCase()] = [name, value];
  return this;
};

OutgoingMessage.prototype.setHeaders = function setHeaders(headers) {
  assertUnsent(this, 'set');
  if (!headers || Array.isArray(headers) ||
      typeof headers.keys !== 'function' || typeof headers.get !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE('headers', ['Headers', 'Map'],
                                         headers);
  }
  let cookies = null;
  for (const [key, value] of headers) {
    if (key === 'set-cookie') {
      cookies ??= [];
      if (Array.isArray(value)) cookies.push(...value);
      else cookies.push(value);
    } else {
      this.setHeader(key, value);
    }
  }
  if (cookies !== null) this.setHeader('set-cookie', cookies);
  return this;
};

OutgoingMessage.prototype.appendHeader = function appendHeader(name, value) {
  assertUnsent(this, 'append');
  validateHeaderName(name);
  validateHeaderValue(name, value);
  const entry = this[kOutHeaders]?.[name.toLowerCase()];
  if (!entry) return this.setHeader(name, value);
  if (!Array.isArray(entry[1])) entry[1] = [entry[1]];
  if (Array.isArray(value)) entry[1].push(...value);
  else entry[1].push(value);
  return this;
};

function validateName(name) {
  if (typeof name !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE('name', 'string', name);
  }
}

OutgoingMessage.prototype.getHeader = function getHeader(name) {
  validateName(name);
  return this[kOutHeaders]?.[name.toLowerCase()]?.[1];
};

OutgoingMessage.prototype.hasHeader = function hasHeader(name) {
  validateName(name);
  return !!this[kOutHeaders]?.[name.toLowerCase()];
};

OutgoingMessage.prototype.getHeaderNames = function getHeaderNames() {
  return this[kOutHeaders] === null ? [] : Object.keys(this[kOutHeaders]);
};

OutgoingMessage.prototype.getRawHeaderNames = function getRawHeaderNames() {
  const headers = this[kOutHeaders];
  return headers === null ? []
    : Object.keys(headers).map((key) => headers[key][0]);
};

OutgoingMessage.prototype.getHeaders = function getHeaders() {
  const headers = this[kOutHeaders];
  const result = Object.create(null);
  for (const key in headers) result[key] = headers[key][1];
  return result;
};

OutgoingMessage.prototype.removeHeader = function removeHeader(name) {
  validateName(name);
  assertUnsent(this, 'remove');
  const key = name.toLowerCase();
  if (key === 'connection') this._removedConnection = true;
  else if (key === 'content-length') this._removedContLen = true;
  else if (key === 'transfer-encoding') this._removedTE = true;
  else if (key === 'date') this.sendDate = false;
  if (this[kOutHeaders] !== null) delete this[kOutHeaders][key];
};

OutgoingMessage.prototype._renderHeaders = function _renderHeaders() {
  assertUnsent(this, 'render');
  const result = {};
  const headers = this[kOutHeaders];
  for (const key in headers) result[headers[key][0]] = headers[key][1];
  return result;
};

// The head ---------------------------------------------------------------

// One line, and what it says about the connection and the body.
function storeLine(message, state, name, value) {
  state.header += `${name}: ${value}\r\n`;
  if (name.length < 4 || name.length > 17) return;
  switch (name.toLowerCase()) {
    case 'connection':
      state.connection = true;
      message._removedConnection = false;
      if (closeExpression.test(value)) message._last = true;
      else message.shouldKeepAlive = true;
      break;
    case 'transfer-encoding':
      state.encoding = true;
      message._removedTE = false;
      if (chunkExpression.test(value)) message.chunkedEncoding = true;
      break;
    case 'content-length':
      state.length = true;
      message._contentLength = +value;
      message._removedContLen = false;
      break;
    case 'date': state.date = true; break;
    case 'expect': state.expect = true; break;
    case 'trailer': state.trailer = true; break;
    case 'keep-alive': message._defaultKeepAlive = false; break;
  }
}

// One header, which may be a list of lines (or one joined line, for cookies).
function storeHeader(message, state, name, value, validate) {
  if (validate) validateHeaderName(name);
  if (name.length === 19 && message._contentLength &&
      name.toLowerCase() === 'content-disposition') {
    // As Node: a file name is sent in latin1, not utf8 with the body.
    value = Array.isArray(value)
      ? value.map((each) => Buffer.from(each, 'latin1'))
      : Buffer.from(value, 'latin1');
  }
  const lines = Array.isArray(value) ? value : null;
  if (lines !== null &&
      !((lines.length < 2 || name.toLowerCase() !== 'cookie') &&
        !message[kUniqueHeaders]?.has(name.toLowerCase()))) {
    value = lines.join('; ');
  } else if (lines !== null) {
    for (const each of lines) {
      if (validate) validateHeaderValue(name, each);
      storeLine(message, state, name, each);
    }
    return;
  }
  if (validate) validateHeaderValue(name, value);
  storeLine(message, state, name, value);
}

// `Connection` and `Keep-Alive`, unless the program set them.
function connectionLines(message) {
  const keep = message.shouldKeepAlive &&
    (message._contentLength !== null || message.useChunkedEncodingByDefault ||
     message.agent);
  if (!keep) {
    message._last = true;
    return 'Connection: close\r\n';
  }
  if (message.maxRequestsOnConnectionReached) return 'Connection: close\r\n';
  const timeout = message._keepAliveTimeout;
  if (!timeout || !message._defaultKeepAlive) {
    return 'Connection: keep-alive\r\n';
  }
  const max = ~~message._maxRequestsPerSocket;
  return 'Connection: keep-alive\r\n' +
    `Keep-Alive: timeout=${Math.floor(timeout / 1000)}` +
    `${max > 0 ? `, max=${max}` : ''}\r\n`;
}

// Make `_header` from the first line and `headers`: what `setHeader` kept, a
// flat or paired array, or a plain object.
OutgoingMessage.prototype._storeHeader = function (firstLine, headers) {
  const state = {
    header: firstLine, connection: false, length: false, encoding: false,
    date: false, expect: false, trailer: false,
  };
  if (headers) {
    if (headers === this[kOutHeaders]) {
      for (const key in headers) {
        storeHeader(this, state, headers[key][0], headers[key][1], false);
      }
    } else if (Array.isArray(headers)) {
      if (headers.length && Array.isArray(headers[0])) {
        for (const [name, value] of headers) {
          storeHeader(this, state, name, value, true);
        }
      } else {
        if (headers.length % 2 !== 0) {
          throw new codes.ERR_INVALID_ARG_VALUE('headers', headers);
        }
        for (let i = 0; i < headers.length; i += 2) {
          storeHeader(this, state, headers[i], headers[i + 1], true);
        }
      }
    } else {
      for (const key in headers) {
        if (Object.hasOwn(headers, key)) {
          storeHeader(this, state, key, headers[key], true);
        }
      }
    }
  }
  if (this.sendDate && !state.date) state.header += dateLine();
  // 204 and 304 have no body, so chunked framing would break the connection.
  if (this.chunkedEncoding &&
      (this.statusCode === 204 || this.statusCode === 304)) {
    this.chunkedEncoding = false;
    this.shouldKeepAlive = false;
  }
  if (this._removedConnection) {
    this._last = !this.shouldKeepAlive;
  } else if (!state.connection) {
    if (state.length && this._contentLength === null) this._contentLength = 0;
    state.header += connectionLines(this);
  }
  if (!state.length && !state.encoding) {
    if (!this._hasBody) {
      this.chunkedEncoding = false;
    } else if (!this.useChunkedEncodingByDefault) {
      this._last = true;
    } else if (!state.trailer && !this._removedContLen &&
               typeof this._contentLength === 'number') {
      state.header += `Content-Length: ${this._contentLength}\r\n`;
    } else if (!this._removedTE) {
      state.header += 'Transfer-Encoding: chunked\r\n';
      this.chunkedEncoding = true;
    } else {
      this._last = true;
    }
  }
  if (this.chunkedEncoding !== true && state.trailer) {
    throw new codes.ERR_HTTP_TRAILER_INVALID();
  }
  this._header = `${state.header}\r\n`;
  this._headerSent = false;
  // With `Expect` the head goes before the body is written.
  if (state.expect) this._send('');
};

OutgoingMessage.prototype._implicitHeader = function _implicitHeader() {
  throw new codes.ERR_METHOD_NOT_IMPLEMENTED('_implicitHeader()');
};

OutgoingMessage.prototype.flushHeaders = function flushHeaders() {
  if (!this._header) this._implicitHeader();
  this._send('');
};

// Writing ----------------------------------------------------------------

// Put the head before the first piece of the body.
OutgoingMessage.prototype._send = function _send(data, encoding, callback) {
  if (!this._headerSent && this._header !== null) {
    if (typeof data === 'string' &&
        (!encoding || encoding === 'utf8' || encoding === 'latin1')) {
      data = this._header + data;
    } else {
      const header = this._header;
      this.outputData.unshift({
        data: header, encoding: 'latin1', callback: null,
      });
      this.outputSize += header.length;
      this._onPendingData(header.length);
    }
    this._headerSent = true;
  }
  return this._writeRaw(data, encoding, callback);
};

OutgoingMessage.prototype._writeRaw = function (data, encoding, callback) {
  const socket = this[kSocket];
  if (socket?.destroyed) return false;
  if (typeof encoding === 'function') {
    callback = encoding;
    encoding = null;
  }
  // A response behind another one of a pipeline waits for its turn.
  if (socket && socket._httpMessage === this && socket.writable) {
    if (this.outputData.length) this._flushOutput(socket);
    return socket.write(data, encoding, callback);
  }
  this.outputData.push({ data, encoding, callback });
  this.outputSize += data.length;
  this._onPendingData(data.length);
  return this.outputSize < this[kHighWaterMark];
};

OutgoingMessage.prototype._flushOutput = function _flushOutput(socket) {
  const output = this.outputData;
  if (output.length === 0) return undefined;
  socket.cork();
  let result;
  for (const { data, encoding, callback } of output) {
    result = socket.write(data, encoding, callback);
  }
  socket.uncork();
  this.outputData = [];
  this._onPendingData(-this.outputSize);
  this.outputSize = 0;
  return result;
};

// The socket is this message's now.
OutgoingMessage.prototype._flush = function _flush() {
  const socket = this[kSocket];
  if (!socket?.writable) return;
  const result = this._flushOutput(socket);
  if (this.finished) {
    this._finish();
  } else if (this[kNeedDrain] && result !== false) {
    this[kNeedDrain] = false;
    this.emit('drain');
  }
};

OutgoingMessage.prototype._finish = function _finish() {
  this.emit('prefinish');
};

OutgoingMessage.prototype.cork = function cork() {
  this[kCorked]++;
  this[kSocket]?.cork();
};

// Chunks written while corked go as one chunk.
OutgoingMessage.prototype.uncork = function uncork() {
  this[kCorked]--;
  const socket = this[kSocket];
  try {
    const pieces = this[kChunks];
    if (this[kCorked] || pieces.length === 0) return;
    const length = this[kChunksLength];
    this[kChunks] = [];
    this[kChunksLength] = 0;
    if (this.destroyed || socket?.destroyed) {
      const error = this[kErrored] || socket?._writableState?.errored ||
        new codes.ERR_STREAM_DESTROYED('write');
      for (let i = 2; i < pieces.length; i += 3) {
        if (pieces[i] !== nop) nextTick(pieces[i], error);
      }
      return;
    }
    const callbacks = [];
    this._send(`${length.toString(16)}\r\n`, 'latin1', null);
    for (let i = 0; i < pieces.length; i += 3) {
      this._send(pieces[i], pieces[i + 1], null);
      callbacks.push(pieces[i + 2]);
    }
    this._send(crlf, null, (error) => {
      for (const callback of callbacks) callback(error);
      if (!error && this.writableNeedDrain && !this.destroyed &&
          this.writableLength === 0) {
        this[kNeedDrain] = false;
        this.emit('drain');
      }
    });
  } finally {
    socket?.uncork();
  }
  if (this[kNeedDrain] && this.writableLength === 0) {
    this[kNeedDrain] = false;
    this.emit('drain');
  }
};

function corkTick(message) {
  if (message[kCorked]) message.uncork();
}

function emitError(message, error, callback) {
  callback(error);
  if (!message.destroyed) message.emit('error', error);
}

function byteLength(chunk, encoding) {
  return typeof chunk === 'string' ? Buffer.byteLength(chunk, encoding)
    : chunk.byteLength;
}

// Whether the promised Content-Length is checked against what is written.
function strictLength(message) {
  return message.strictContentLength && message._contentLength != null &&
    message._hasBody && !message._removedContLen && !message.chunkedEncoding &&
    !message.hasHeader('transfer-encoding');
}

function write(message, chunk, encoding, callback, fromEnd) {
  if (typeof callback !== 'function') callback = nop;
  if (chunk === null) {
    throw new codes.ERR_STREAM_NULL_VALUES();
  } else if (typeof chunk !== 'string' && !(chunk instanceof Uint8Array)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'chunk', ['string', 'Buffer', 'Uint8Array'], chunk);
  }
  let failure;
  if (message.finished) failure = new codes.ERR_STREAM_WRITE_AFTER_END();
  else if (message.destroyed) failure = new codes.ERR_STREAM_DESTROYED('write');
  if (failure) {
    if (message.destroyed) nextTick(callback, failure);
    else nextTick(emitError, message, failure, callback);
    return false;
  }
  if (message.strictContentLength) {
    const length = byteLength(chunk, encoding);
    const total = message[kBytesWritten] + length;
    if (strictLength(message) &&
        (fromEnd ? total !== message._contentLength
          : total > message._contentLength)) {
      throw new codes.ERR_HTTP_CONTENT_LENGTH_MISMATCH(total,
                                                       message._contentLength);
    }
    message[kBytesWritten] = total;
  }
  if (!message._header) {
    if (fromEnd) message._contentLength = byteLength(chunk, encoding);
    message._implicitHeader();
  }
  if (!message._hasBody) {
    if (message[kRejectBodyWrites]) throw new codes.ERR_HTTP_BODY_NOT_ALLOWED();
    nextTick(callback);
    return true;
  }
  if (message.chunkedEncoding && typeof chunk === 'string' && encoding &&
      !Buffer.isEncoding(encoding)) {
    throw new codes.ERR_UNKNOWN_ENCODING(encoding);
  }
  // Writes of one tick go to the socket together.
  if (!fromEnd && message.socket && !message.socket.writableCorked) {
    message.cork();
    nextTick(corkTick, message);
  }
  if (message.chunkedEncoding && chunk.length !== 0) {
    const length = byteLength(chunk, encoding);
    if (message[kCorked]) {
      message[kChunks].push(chunk, encoding, callback);
      message[kChunksLength] += length;
      return message.writableLength < message.writableHighWaterMark;
    }
    message._send(`${length.toString(16)}\r\n`, 'latin1', null);
    message._send(chunk, encoding, null);
    return message._send(crlf, null, callback);
  }
  if (message.chunkedEncoding && message[kCorked] &&
      message[kChunks].length !== 0) {
    message[kChunks].push(chunk, encoding, callback);
    return message.writableLength < message.writableHighWaterMark;
  }
  return message._send(chunk, encoding, callback);
}

OutgoingMessage.prototype.write = function (chunk, encoding, callback) {
  if (typeof encoding === 'function') {
    callback = encoding;
    encoding = null;
  }
  const result = write(this, chunk, encoding, callback, false);
  if (!result) this[kNeedDrain] = true;
  return result;
};

OutgoingMessage.prototype.addTrailers = function addTrailers(headers) {
  this._trailer = '';
  const pairs = Array.isArray(headers);
  for (const key of Object.keys(headers)) {
    const [name, value] = pairs ? headers[key] : [key, headers[key]];
    validateHeaderName(name, 'Trailer name');
    const many = Array.isArray(value);
    const lines = many && value.length > 1 &&
      !this[kUniqueHeaders]?.has(name.toLowerCase())
      ? value : [many ? value.join('; ') : value];
    for (const line of lines) {
      if (hasInvalidHeaderChar(line)) {
        throw new codes.ERR_INVALID_CHAR('trailer content', name);
      }
      this._trailer += `${name}: ${line}\r\n`;
    }
  }
};

// Ending -----------------------------------------------------------------

function flushEndCallbacks(message, error) {
  const callbacks = message[kEndCallbacks];
  if (callbacks === null) return;
  message[kEndCallbacks] = null;
  for (const callback of callbacks) callback(error);
}

function queueEndCallback(message, callback) {
  if (message[kWritableFinished]) {
    callback(new codes.ERR_STREAM_ALREADY_FINISHED('end'));
  } else if (message[kFlushError] !== null) {
    nextTick(callback, message[kFlushError]);
  } else {
    (message[kEndCallbacks] ??= []).push(callback);
  }
}

// The last write is done.
function onFinish(message, error) {
  const socket = message[kSocket];
  if (error || message[kErrored] || socket?.errored || socket?._hadError) {
    message[kFlushError] = error ?? message[kErrored] ?? socket?.errored ??
      new codes.ERR_STREAM_DESTROYED('end');
    flushEndCallbacks(message, message[kFlushError]);
    return;
  }
  message[kWritableFinished] = true;
  flushEndCallbacks(message, null);
  message.emit('finish');
}

// The whole body in `end` gives a Content-Length. Whether the message is
// then done with that one write.
function lastPiece(message, chunk, encoding) {
  if (typeof chunk !== 'string' && !(chunk instanceof Uint8Array)) return false;
  if (message.destroyed || message.strictContentLength) return false;
  if (!message._header) {
    message._contentLength = byteLength(chunk, encoding);
    message._implicitHeader();
  }
  return !!message._header && message._hasBody && !message.chunkedEncoding;
}

OutgoingMessage.prototype.end = function end(chunk, encoding, callback) {
  if (typeof chunk === 'function') {
    callback = chunk;
    chunk = null;
    encoding = null;
  } else if (typeof encoding === 'function') {
    callback = encoding;
    encoding = null;
  }
  let finish = null;
  if (chunk) {
    if (this.finished) {
      if (!this.destroyed) {
        nextTick(emitError, this, new codes.ERR_STREAM_WRITE_AFTER_END(),
                 typeof callback === 'function' ? callback : nop);
      }
      return this;
    }
    this[kSocket]?.cork();
    if (lastPiece(this, chunk, encoding)) {
      if (typeof callback === 'function') {
        queueEndCallback(this, callback);
        callback = undefined;
      }
      finish = (error) => onFinish(this, error);
    }
    write(this, chunk, encoding, finish, true);
  } else if (this.finished) {
    if (typeof callback === 'function') queueEndCallback(this, callback);
    return this;
  } else if (!this._header) {
    this[kSocket]?.cork();
    this._contentLength = 0;
    this._implicitHeader();
  }
  if (typeof callback === 'function') queueEndCallback(this, callback);
  if (strictLength(this) && this[kBytesWritten] !== this._contentLength) {
    throw new codes.ERR_HTTP_CONTENT_LENGTH_MISMATCH(this[kBytesWritten],
                                                     this._contentLength);
  }
  if (this[kChunks].length !== 0) {
    this[kSocket]?.cork();
    this[kCorked] = 1;
    this.uncork();
  }
  if (finish === null) {
    finish = (error) => onFinish(this, error);
    if (this._hasBody && this.chunkedEncoding) {
      this._send(`0\r\n${this._trailer}\r\n`, 'latin1', finish);
    } else if (!this._headerSent || this.writableLength || chunk) {
      this._send('', 'latin1', finish);
    } else {
      nextTick(finish);
    }
  }
  if (this[kSocket]) {
    this[kSocket]._writableState.corked = 1;
    this[kSocket].uncork();
  }
  this[kCorked] = 1;
  this.uncork();
  this.finished = true;
  if (this.outputData.length === 0 && this[kSocket]?._httpMessage === this) {
    this._finish();
  }
  return this;
};

// The rest ---------------------------------------------------------------

OutgoingMessage.prototype.pipe = function pipe() {
  this.emit('error', new codes.ERR_STREAM_CANNOT_PIPE());
};

OutgoingMessage.prototype.setTimeout = function (msecs, callback) {
  if (callback) this.on('timeout', callback);
  if (this[kSocket]) this[kSocket].setTimeout(msecs);
  else this.once('socket', (socket) => socket.setTimeout(msecs));
  return this;
};

function emitDestroyed(message) {
  if (message._closed) return;
  message._closed = true;
  message.emit('close');
}

OutgoingMessage.prototype.destroy = function destroy(error) {
  if (this.destroyed) return this;
  this.destroyed = true;
  this[kErrored] = error;
  if (this[kChunks].length !== 0) {
    this[kCorked] = 1;
    this.uncork();
  }
  if (this[kSocket]) this[kSocket].destroy(error);
  else nextTick(emitDestroyed, this);
  return this;
};

function uniqueHeaders(list) {
  if (!Array.isArray(list)) return null;
  return new Set(list.map((name) => name.toLowerCase()));
}

module.exports = {
  OutgoingMessage,
  kNeedDrain,
  kOutHeaders,
  kHighWaterMark,
  kUniqueHeaders,
  uniqueHeaders,
  validateHeaderName,
  validateHeaderValue,
};
