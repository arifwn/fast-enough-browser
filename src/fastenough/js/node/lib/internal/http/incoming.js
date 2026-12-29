// IncomingMessage: a request a server received, or a response a client did,
// as a Readable of the body.
'use strict';

const Readable = require('internal/streams/readable');
const finished = require('internal/streams/end_of_stream');
const { nextTick } = require('process');

const { Object, Symbol } = globalThis;

const kHeaders = Symbol('kHeaders');
const kHeadersCount = Symbol('kHeadersCount');
const kHeadersDistinct = Symbol('kHeadersDistinct');
const kTrailers = Symbol('kTrailers');
const kTrailersCount = Symbol('kTrailersCount');
const kTrailersDistinct = Symbol('kTrailersDistinct');
const kAbort = Symbol('kAbort');

// How a header that comes twice is joined. Every other name joins with ", ".
const FIRST = 0;
const COOKIE = 1;
const LIST = 2;
const merges = Object.create(null);
for (const name of [
  'age', 'authorization', 'content-length', 'content-type', 'etag', 'expires',
  'from', 'host', 'if-modified-since', 'if-unmodified-since', 'last-modified',
  'location', 'max-forwards', 'proxy-authorization', 'referer',
  'retry-after', 'server', 'user-agent',
]) merges[name] = FIRST;
merges.cookie = COOKIE;
merges['set-cookie'] = LIST;

function IncomingMessage(socket) {
  Readable.call(this);
  if (socket) {
    const mark = socket.readableHighWaterMark;
    if (this._readableState.highWaterMark !== mark) {
      this._readableState.highWaterMark = mark;
    }
  }
  // Nothing is read until somebody asks.
  this._readableState.readingMore = true;
  this.socket = socket;
  this.httpVersionMajor = null;
  this.httpVersionMinor = null;
  this.httpVersion = null;
  this.complete = false;
  this[kHeaders] = null;
  this[kHeadersCount] = 0;
  this.rawHeaders = [];
  this[kTrailers] = null;
  this[kTrailersCount] = 0;
  this.rawTrailers = [];
  this.joinDuplicateHeaders = false;
  this.aborted = false;
  this.upgrade = null;
  this.url = '';
  this.method = null;
  this.statusCode = null;
  this.statusMessage = null;
  this.client = socket;
  this._consuming = false;
  this._dumped = false;
  this[kAbort] = null;
}

Object.setPrototypeOf(IncomingMessage.prototype, Readable.prototype);
Object.setPrototypeOf(IncomingMessage, Readable);

Object.defineProperty(IncomingMessage.prototype, 'connection', {
  get() { return this.socket; },
  set(value) { this.socket = value; },
});

// An object made from the raw list the first time it is read.
function lazy(name, key, raw, count, add, make) {
  Object.defineProperty(IncomingMessage.prototype, name, {
    get() {
      if (!this[key]) {
        const target = this[key] = make();
        const source = this[raw];
        for (let i = 0; i < this[count]; i += 2) {
          this[add](source[i], source[i + 1], target);
        }
      }
      return this[key];
    },
    set(value) { this[key] = value; },
  });
}

const plain = () => ({});
const bare = () => Object.create(null);
lazy('headers', kHeaders, 'rawHeaders', kHeadersCount, '_addHeaderLine', plain);
lazy('headersDistinct', kHeadersDistinct, 'rawHeaders', kHeadersCount,
     '_addHeaderLineDistinct', bare);
lazy('trailers', kTrailers, 'rawTrailers', kTrailersCount, '_addHeaderLine',
     plain);
lazy('trailersDistinct', kTrailersDistinct, 'rawTrailers', kTrailersCount,
     '_addHeaderLineDistinct', bare);

// The head's headers, or (once it is complete) the trailers.
IncomingMessage.prototype._addHeaderLines = function (lines, count) {
  if (!lines.length) return;
  if (this.complete) {
    this.rawTrailers = lines;
    this[kTrailersCount] = count;
    this._fill(this[kTrailers], lines, count);
  } else {
    this.rawHeaders = lines;
    this[kHeadersCount] = count;
    this._fill(this[kHeaders], lines, count);
  }
};

// Add to an object that was read already.
IncomingMessage.prototype._fill = function (target, lines, count) {
  if (!target) return;
  for (let i = 0; i < count; i += 2) {
    this._addHeaderLine(lines[i], lines[i + 1], target);
  }
};

IncomingMessage.prototype._addHeaderLine = function (field, value, target) {
  field = field.toLowerCase();
  const merge = merges[field];
  if (merge === LIST) {
    if (target[field] !== undefined) target[field].push(value);
    else target[field] = [value];
  } else if (merge === FIRST && !this.joinDuplicateHeaders) {
    if (target[field] === undefined) target[field] = value;
  } else if (typeof target[field] === 'string') {
    target[field] += (merge === COOKIE ? '; ' : ', ') + value;
  } else {
    target[field] = value;
  }
};

IncomingMessage.prototype._addHeaderLineDistinct =
  function (field, value, target) {
    field = field.toLowerCase();
    if (!target[field]) target[field] = [value];
    else target[field].push(value);
  };

// `signal` aborts when the connection closes before the message is over.
Object.defineProperty(IncomingMessage.prototype, 'signal', {
  configurable: true,
  get() {
    if (this[kAbort] === null) {
      const { AbortController } = require('internal/abort_controller');
      const controller = new AbortController();
      const state = this[kAbort] = {
        controller, socket: null, listener: null, detached: false,
      };
      const socket = this.socket;
      if ((this.destroyed && (!this.readableEnded || !this.complete)) ||
          socket?.destroyed) {
        controller.abort();
      } else if (socket) {
        state.socket = socket;
        state.listener = () => {
          detachAbort(this);
          controller.abort();
        };
        socket.once('close', state.listener);
      }
    }
    return this[kAbort].controller.signal;
  },
});

function detachAbort(message) {
  const state = message[kAbort];
  if (state === null) return;
  if (state.socket !== null && state.listener !== null) {
    state.socket.removeListener('close', state.listener);
  }
  state.socket = state.listener = null;
}

IncomingMessage.prototype.setTimeout = function (msecs, callback) {
  if (callback) this.on('timeout', callback);
  this.socket.setTimeout(msecs);
  return this;
};

IncomingMessage.prototype._read = function () {
  if (!this._consuming) {
    this._readableState.readingMore = false;
    this._consuming = true;
  }
  // The socket was stopped when `push` said the buffer was full.
  const socket = this.socket;
  if (socket && !socket._paused && socket.readable) socket.resume();
};

function reportDestroy(message, error, callback) {
  if (message.listenerCount('error') === 0) callback();
  else callback(error);
}

IncomingMessage.prototype._destroy = function (error, callback) {
  if (!this.readableEnded || !this.complete) {
    this.aborted = true;
    this.emit('aborted');
    if (this[kAbort] !== null) {
      detachAbort(this);
      this[kAbort].controller.abort();
    }
  }
  const socket = this.socket;
  if (socket && !socket.destroyed && this.aborted) {
    socket.destroy(error);
    const cleanup = finished(socket, (failure) => {
      if (failure?.code === 'ERR_STREAM_PREMATURE_CLOSE') failure = null;
      cleanup();
      nextTick(reportDestroy, this, failure || error, callback);
    });
  } else if (error == null && !this.aborted) {
    callback();
  } else {
    nextTick(reportDestroy, this, error, callback);
  }
};

// Read the body away: nobody wants it, and the connection goes on.
IncomingMessage.prototype._dump = function () {
  if (this._dumped) return;
  this._dumped = true;
  this.removeAllListeners('data');
  if (this.complete && !this.destroyed && this.readableLength === 0) {
    this.read(0);
  } else {
    this.resume();
  }
};

module.exports = { IncomingMessage, detachAbort, kHeadersCount };
