// fs.ReadStream, fs.WriteStream, createReadStream, createWriteStream
// (`internal/fs/streams`).
'use strict';

const { Buffer } = require('buffer');
const Readable = require('internal/streams/readable');
const Writable = require('internal/streams/writable');
const { codes } = require('internal/errors');
const { nextTick } = require('process');

const {
  Math,
  Number,
  Object,
} = globalThis;
const { min: MathMin } = Math;
const {
  isInteger: NumberIsInteger,
  MAX_SAFE_INTEGER,
} = Number;
const { setPrototypeOf: ObjectSetPrototypeOf } = Object;

function getOptions(options, defaultOptions) {
  if (options === undefined || options === null) return { ...defaultOptions };
  if (typeof options === 'string') {
    return { ...defaultOptions, encoding: options };
  }
  if (typeof options === 'object') {
    return { ...defaultOptions, ...options };
  }
  throw new codes.ERR_INVALID_ARG_TYPE(
    'options',
    ['string', 'Object'],
    options
  );
}

function validateOffset(value, name, max = MAX_SAFE_INTEGER) {
  if (typeof value !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'number', value);
  }
  if (!NumberIsInteger(value)) {
    throw new codes.ERR_OUT_OF_RANGE(name, 'an integer', value);
  }
  if (value < 0 || value > max) {
    throw new codes.ERR_OUT_OF_RANGE(name, `>= 0 && <= ${max}`, value);
  }
}

function closeFd(stream, fsImpl, err, cb) {
  if (typeof stream.fd !== 'number') {
    cb(err);
    return;
  }
  const fd = stream.fd;
  stream.fd = null;
  fsImpl.close(fd, (er) => {
    cb(er || err);
  });
}

function ReadStream(path, options) {
  if (!(this instanceof ReadStream)) {
    return new ReadStream(path, options);
  }

  const opts = getOptions(options, {
    highWaterMark: 64 * 1024,
    flags: 'r',
    encoding: null,
    fd: null,
    mode: 0o666,
    autoClose: true,
    emitClose: true,
    start: undefined,
    end: Infinity,
  });

  const fsImpl = opts.fs || require('fs');
  this._fs = fsImpl;

  if (opts.fd == null) {
    this.path = fsImpl._validatePath ? fsImpl._validatePath(path) : path;
  } else {
    this.path = path;
  }

  this.fd = opts.fd === undefined ? null : opts.fd;
  this.flags = opts.flags === undefined ? 'r' : opts.flags;
  this.mode = opts.mode === undefined ? 0o666 : opts.mode;
  this.start = opts.start;
  this.end = opts.end === undefined ? Infinity : opts.end;
  this.autoClose = opts.autoClose !== false;
  this.bytesRead = 0;
  this.pos = undefined;

  if (this.start !== undefined) {
    validateOffset(this.start, 'start');
    this.pos = this.start;
  }
  if (this.end !== Infinity) {
    validateOffset(this.end, 'end');
    if (this.start !== undefined && this.start > this.end) {
      throw new codes.ERR_OUT_OF_RANGE(
        'start',
        `<= "end" (here: ${this.end})`,
        this.start
      );
    }
  }

  opts.autoDestroy = this.autoClose;
  opts.emitClose = opts.emitClose !== false;

  Readable.call(this, opts);
}

ObjectSetPrototypeOf(ReadStream.prototype, Readable.prototype);
ObjectSetPrototypeOf(ReadStream, Readable);

ReadStream.prototype._construct = function (callback) {
  if (typeof this.fd === 'number') {
    callback();
    return;
  }

  this._fs.open(this.path, this.flags, this.mode, (er, fd) => {
    if (er) {
      callback(er);
      return;
    }
    this.fd = fd;
    this.emit('open', fd);
    this.emit('ready');
    callback();
  });
};

ReadStream.prototype._read = function (n) {
  n = this.pos !== undefined
    ? MathMin(this.end - this.pos + 1, n)
    : n;

  if (n <= 0) {
    this.push(null);
    return;
  }

  const buf = Buffer.allocUnsafeSlow(n);
  this._fs.read(this.fd, buf, 0, n, this.pos ?? null, (er, bytesRead) => {
    if (er) {
      this.destroy(er);
      return;
    }
    if (bytesRead > 0) {
      if (this.pos !== undefined) {
        this.pos += bytesRead;
      }
      this.bytesRead += bytesRead;
      this.push(bytesRead === n ? buf : buf.subarray(0, bytesRead));
    } else {
      this.push(null);
    }
  });
};

ReadStream.prototype._destroy = function (err, cb) {
  closeFd(this, this._fs, err, cb);
};

ReadStream.prototype.close = function (cb) {
  if (typeof cb === 'function') {
    if (this.closed) {
      nextTick(cb);
      return;
    }
    this.on('close', cb);
  }
  if (!this.autoClose) {
    closeFd(this, this._fs, null, () => {
      if (typeof cb === 'function') {
        this.removeListener('close', cb);
        cb();
      }
    });
    return;
  }
  this.destroy();
};

function createReadStream(path, options) {
  return new ReadStream(path, options);
}

function WriteStream(path, options) {
  if (!(this instanceof WriteStream)) {
    return new WriteStream(path, options);
  }

  const opts = getOptions(options, {
    highWaterMark: 16 * 1024,
    flags: 'w',
    defaultEncoding: 'utf8',
    fd: null,
    mode: 0o666,
    autoClose: true,
    emitClose: true,
    start: undefined,
  });

  if (opts.encoding !== undefined) {
    opts.defaultEncoding = opts.encoding;
  }

  const fsImpl = opts.fs || require('fs');
  this._fs = fsImpl;

  if (opts.fd == null) {
    this.path = fsImpl._validatePath ? fsImpl._validatePath(path) : path;
  } else {
    this.path = path;
  }

  this.fd = opts.fd === undefined ? null : opts.fd;
  this.flags = opts.flags === undefined ? 'w' : opts.flags;
  this.mode = opts.mode === undefined ? 0o666 : opts.mode;
  this.start = opts.start;
  this.autoClose = opts.autoClose !== false;
  this.bytesWritten = 0;
  this.pos = undefined;

  if (this.start !== undefined) {
    validateOffset(this.start, 'start');
    this.pos = this.start;
  }

  opts.autoDestroy = this.autoClose;
  opts.emitClose = opts.emitClose !== false;

  Writable.call(this, opts);
}

ObjectSetPrototypeOf(WriteStream.prototype, Writable.prototype);
ObjectSetPrototypeOf(WriteStream, Writable);

WriteStream.prototype._construct = function (callback) {
  if (typeof this.fd === 'number') {
    callback();
    return;
  }

  this._fs.open(this.path, this.flags, this.mode, (er, fd) => {
    if (er) {
      callback(er);
      return;
    }
    this.fd = fd;
    this.emit('open', fd);
    this.emit('ready');
    callback();
  });
};

function writeAll(stream, data, offset, length, cb) {
  stream._fs.write(
    stream.fd,
    data,
    offset,
    length,
    stream.pos ?? null,
    (er, bytes) => {
      if (er) {
        cb(er);
        return;
      }
      stream.bytesWritten += bytes;
      if (stream.pos !== undefined) {
        stream.pos += bytes;
      }
      if (bytes === length) {
        cb();
      } else {
        writeAll(stream, data, offset + bytes, length - bytes, cb);
      }
    }
  );
}

WriteStream.prototype._write = function (data, encoding, cb) {
  const buf = typeof data === 'string' ? Buffer.from(data, encoding) : data;
  writeAll(this, buf, 0, buf.length, cb);
};

WriteStream.prototype._writev = function (chunks, cb) {
  const bufs = new Array(chunks.length);
  for (let i = 0; i < chunks.length; i++) {
    const entry = chunks[i];
    bufs[i] =
      typeof entry.chunk === 'string'
        ? Buffer.from(entry.chunk, entry.encoding)
        : entry.chunk;
  }
  const combined = Buffer.concat(bufs);
  writeAll(this, combined, 0, combined.length, cb);
};

WriteStream.prototype._destroy = function (err, cb) {
  closeFd(this, this._fs, err, cb);
};

WriteStream.prototype.close = function (cb) {
  if (typeof cb === 'function') {
    if (this.closed) {
      nextTick(cb);
      return;
    }
    this.on('close', cb);
  }
  if (!this.autoClose) {
    closeFd(this, this._fs, null, () => {
      if (typeof cb === 'function') {
        this.removeListener('close', cb);
        cb();
      }
    });
    return;
  }
  this.destroy();
};

function createWriteStream(path, options) {
  return new WriteStream(path, options);
}

module.exports = {
  ReadStream,
  WriteStream,
  createReadStream,
  createWriteStream,
};
