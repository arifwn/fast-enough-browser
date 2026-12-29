// A Duplex over a pipe, FIFO, socket or terminal file descriptor, read and
// written without blocking (bindings/stream_wrap.py): what Node's stream
// base over a libuv handle gives its pipes and TTYs.
'use strict';

const Duplex = require('internal/streams/duplex');
const { Buffer } = require('buffer');
const { codes } = require('internal/errors');
const { nextTick } = require('process');
const binding = internalBinding('stream_wrap');

const { Symbol } = globalThis;

const kHandle = Symbol('kHandle');
const kPaused = Symbol('kPaused');
const kWanted = Symbol('kWanted');
const kEnded = Symbol('kEnded');
const kOnRead = Symbol('kOnRead');
const kPending = Symbol('kPending');
const kBytesRead = Symbol('kBytesRead');
const kBytesDispatched = Symbol('kBytesDispatched');
const kStandard = Symbol('kStandard');

function start(stream) {
  if (stream[kWanted] && (!stream[kPaused] || stream[kStandard]) && !stream[kEnded] && stream[kHandle]) {
    binding.readStart(stream[kHandle], stream[kOnRead]);
  }
}

function stop(stream) {
  if (stream[kHandle]) binding.readStop(stream[kHandle]);
}

class Stream extends Duplex {
  // An `fd` of 0, 1 or 2 means the program's stream; it is not closed.
  constructor(fd, options) {
    super({ allowHalfOpen: false, ...options });
    this[kStandard] = fd <= 2;
    this[kPaused] = false;
    this[kWanted] = false;
    this[kEnded] = false;
    this[kPending] = null;
    this[kBytesRead] = 0;
    this[kBytesDispatched] = 0;
    this[kHandle] = binding.open(fd);
    this[kOnRead] = (error, data) => {
      if (error !== null) {
        this.destroy(error);
      } else if (data === null) {
        this[kEnded] = true;
        this.push(null);
      } else {
        const chunk = Buffer.from(data);
        this[kBytesRead] += chunk.length;
        if (!this.push(chunk)) {
          this[kWanted] = false;
          stop(this);
        }
      }
    };
  }

  _read() {
    this[kWanted] = true;
    start(this);
  }

  // `pause()` stops reading the descriptor at once, until something asks
  // for data. On standard input the stream's own read-ahead counts as that,
  // as in Node; elsewhere only `resume()`, `read()` or 'readable' do.
  pause() {
    this[kPaused] = true;
    stop(this);
    return super.pause();
  }

  resume() {
    this[kPaused] = false;
    const result = super.resume();
    start(this);
    return result;
  }

  read(size) {
    if (size !== 0 && this[kPaused]) {
      this[kPaused] = false;
      start(this);
    }
    return super.read(size);
  }

  on(name, listener) {
    const result = super.on(name, listener);
    if (name === 'readable' && this[kPaused]) {
      this[kPaused] = false;
      start(this);
    }
    return result;
  }

  _write(chunk, encoding, callback) {
    if (!this[kHandle]) {
      callback(new codes.ERR_STREAM_DESTROYED('write'));
      return;
    }
    const data = typeof chunk === 'string' ? Buffer.from(chunk, encoding) : chunk;
    this[kBytesDispatched] += data.byteLength;
    const done = (error) => {
      this[kPending] = null;
      callback(error);
    };
    let written;
    try {
      written = binding.write(this[kHandle], data, done);
    } catch (error) {
      callback(error);
      return;
    }
    if (written) callback();
    else this[kPending] = callback;
  }

  _writev(chunks, callback) {
    const buffers = [];
    for (let i = 0; i < chunks.length; i++) {
      const { chunk, encoding } = chunks[i];
      buffers[i] = typeof chunk === 'string' ? Buffer.from(chunk, encoding) : chunk;
    }
    this._write(Buffer.concat(buffers), 'buffer', callback);
  }

  _final(callback) {
    try {
      if (this[kHandle]) binding.shutdown(this[kHandle], this._readableState.readable !== false);
    } catch (error) {
      callback(error);
      return;
    }
    callback();
  }

  _destroy(error, callback) {
    if (this[kHandle]) {
      binding.close(this[kHandle]);
      this[kHandle] = 0;
    }
    const pending = this[kPending];
    if (pending !== null) {
      this[kPending] = null;
      nextTick(pending, error || new codes.ERR_STREAM_DESTROYED('write'));
    }
    callback(error);
  }

  get bytesRead() {
    return this[kBytesRead];
  }

  // As `net.Socket`: what is handed over, written yet or not.
  get bytesWritten() {
    let bytes = this[kBytesDispatched];
    const buffered = this.writableBuffer;
    for (let i = 0; buffered && i < buffered.length; i++) {
      const { chunk, encoding } = buffered[i];
      bytes += typeof chunk === 'string' ? Buffer.byteLength(chunk, encoding) : chunk.length;
    }
    return bytes;
  }

  ref() {
    if (this[kHandle]) binding.setRef(this[kHandle], true);
    return this;
  }

  unref() {
    if (this[kHandle]) binding.setRef(this[kHandle], false);
    return this;
  }

  // The descriptor, for handing to a child process; -1 once closed.
  get _fileno() {
    return this[kHandle] ? binding.fileno(this[kHandle]) : -1;
  }
}

module.exports = { Stream };
