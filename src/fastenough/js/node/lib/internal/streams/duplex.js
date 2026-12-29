// Node's Duplex stream (`internal/streams/duplex`).
'use strict';

const Readable = require('internal/streams/readable');
const Writable = require('internal/streams/writable');
const { codes } = require('internal/errors');
const { nextTick } = require('process');
const { isIterable, isNodeStream, nop } = require('internal/streams/utils');

const {
  Object,
  Promise,
  Symbol,
} = globalThis;
const {
  defineProperties: ObjectDefineProperties,
  defineProperty: ObjectDefineProperty,
  getOwnPropertyDescriptor: ObjectGetOwnPropertyDescriptor,
  getOwnPropertyNames: ObjectGetOwnPropertyNames,
  setPrototypeOf: ObjectSetPrototypeOf,
} = Object;

function Duplex(options) {
  if (!(this instanceof Duplex)) {
    return new Duplex(options);
  }

  Readable.call(this, options);
  Writable.call(this, options);
  this.allowHalfOpen = true;

  if (options) {
    if (options.readable === false) {
      this._readableState.readable = false;
      this._readableState.ended = true;
      this._readableState.endEmitted = true;
    }
    if (options.writable === false) {
      this._writableState.writable = false;
      this._writableState.ending = true;
      this._writableState.ended = true;
      this._writableState.finished = true;
    }
    if (options.allowHalfOpen === false) {
      this.allowHalfOpen = false;
    }
    if (options.signal) {
      const { addAbortSignalNoValidate } = require('internal/streams/add_abort_signal');
      addAbortSignalNoValidate(options.signal, this);
    }
  }
}

ObjectSetPrototypeOf(Duplex.prototype, Readable.prototype);
ObjectSetPrototypeOf(Duplex, Readable);

// Copy Writable.prototype methods onto Duplex.prototype.
const keys = ObjectGetOwnPropertyNames(Writable.prototype);
for (let i = 0; i < keys.length; i++) {
  const method = keys[i];
  if (!(method in Duplex.prototype)) {
    const desc = ObjectGetOwnPropertyDescriptor(Writable.prototype, method);
    if (desc && typeof desc.value === 'function') {
      Duplex.prototype[method] = desc.value;
    }
  }
}

function onend() {
  if (this._writableState.ended) {
    return;
  }
  nextTick(onEndNT, this);
}

function onEndNT(self) {
  self.end();
}

ObjectDefineProperties(Duplex.prototype, {
  writable: ObjectGetOwnPropertyDescriptor(Writable.prototype, 'writable'),
  writableHighWaterMark: ObjectGetOwnPropertyDescriptor(
    Writable.prototype,
    'writableHighWaterMark'
  ),
  writableObjectMode: ObjectGetOwnPropertyDescriptor(
    Writable.prototype,
    'writableObjectMode'
  ),
  writableBuffer: ObjectGetOwnPropertyDescriptor(
    Writable.prototype,
    'writableBuffer'
  ),
  writableLength: ObjectGetOwnPropertyDescriptor(
    Writable.prototype,
    'writableLength'
  ),
  writableFinished: ObjectGetOwnPropertyDescriptor(
    Writable.prototype,
    'writableFinished'
  ),
  writableCorked: ObjectGetOwnPropertyDescriptor(
    Writable.prototype,
    'writableCorked'
  ),
  writableEnded: ObjectGetOwnPropertyDescriptor(
    Writable.prototype,
    'writableEnded'
  ),
  writableNeedDrain: ObjectGetOwnPropertyDescriptor(
    Writable.prototype,
    'writableNeedDrain'
  ),
  writableAborted: ObjectGetOwnPropertyDescriptor(
    Writable.prototype,
    'writableAborted'
  ),
  destroyed: {
    configurable: true,
    get() {
      if (
        this._readableState === undefined ||
        this._writableState === undefined
      ) {
        return false;
      }
      return this._readableState.destroyed && this._writableState.destroyed;
    },
    set(value) {
      if (this._readableState && this._writableState) {
        this._readableState.destroyed = value;
        this._writableState.destroyed = value;
      }
    },
  },
  closed: {
    configurable: true,
    get() {
      return Boolean(
        this._readableState?.closed && this._writableState?.closed
      );
    },
  },
  errored: {
    configurable: true,
    get() {
      const r = this._readableState;
      const w = this._writableState;
      return (r && r.errored) || (w && w.errored) || null;
    },
  },
  allowHalfOpen: {
    configurable: true,
    get() {
      return this._readableState?.allowHalfOpen ?? true;
    },
    set(value) {
      if (!this._readableState) return;
      const prev = this._readableState.allowHalfOpen;
      this._readableState.allowHalfOpen = Boolean(value);
      if (prev !== false && !value) {
        this.once('end', onend);
      } else if (prev === false && value) {
        this.removeListener('end', onend);
      }
    },
  },
});

Duplex.from = function from(body) {
  if (isNodeStream(body)) {
    if (body._readableState && body._writableState) {
      return body;
    }
    if (body._readableState) {
      return duplexify({ readable: body });
    }
    return duplexify({ writable: body });
  }

  if (
    body !== null &&
    typeof body === 'object' &&
    ('readable' in body || 'writable' in body)
  ) {
    return duplexify(body);
  }

  if (typeof body === 'string' || body instanceof Uint8Array) {
    const r = Readable.from(body);
    return duplexify({ readable: r });
  }

  if (isIterable(body)) {
    return duplexify({ readable: Readable.from(body) });
  }

  if (typeof body === 'function') {
    const {
      value,
      write,
      final: onFinal,
      destroy,
    } = bodyToDuplex(body);
    return value;
  }

  throw new codes.ERR_INVALID_ARG_TYPE(
    'body',
    ['Readable', 'Writable', 'Duplex', 'Iterable', 'AsyncIterable', 'Object'],
    body
  );
};

function bodyToDuplex(fn) {
  // Minimal support for Duplex.from(fn) if used directly.
  const d = new Duplex({
    objectMode: true,
    read() {},
    write(chunk, encoding, cb) {
      cb();
    },
  });
  return { value: d };
}

function duplexify({ readable, writable }) {
  const r = readable
    ? isNodeStream(readable)
      ? readable
      : Readable.from(readable)
    : null;
  const w = writable || null;

  const objectMode = Boolean(
    (r && r.readableObjectMode) || (w && w.writableObjectMode)
  );

  let reading = false;
  const d = new Duplex({
    readableObjectMode: Boolean(r ? r.readableObjectMode : objectMode),
    writableObjectMode: Boolean(w ? w.writableObjectMode : objectMode),
    readable: Boolean(r),
    writable: Boolean(w),
    read() {
      if (!r || reading) return;
      reading = true;
      let chunk;
      while ((chunk = r.read()) !== null) {
        if (!d.push(chunk)) {
          reading = false;
          return;
        }
      }
      reading = false;
    },
    write(chunk, encoding, cb) {
      if (!w) {
        cb();
        return;
      }
      w.write(chunk, encoding, cb);
    },
    final(cb) {
      if (!w) {
        cb();
        return;
      }
      w.end(cb);
    },
    destroy(err, cb) {
      if (r && !r.destroyed) r.destroy(err);
      if (w && !w.destroyed) w.destroy(err);
      cb(err);
    },
  });

  if (r) {
    r.on('readable', () => {
      if (reading) return;
      reading = true;
      let chunk;
      while ((chunk = r.read()) !== null) {
        if (!d.push(chunk)) {
          reading = false;
          return;
        }
      }
      reading = false;
    });
    r.on('end', () => {
      d.push(null);
    });
    r.on('error', (err) => {
      d.destroy(err);
    });
  }

  if (w) {
    w.on('error', (err) => {
      d.destroy(err);
    });
  }

  return d;
}

// js-node-webstreams.
// The bridges to Web Streams, which are loaded when one is first called.
Duplex.fromWeb = function (pair, options) {
  return require('internal/webstreams/adapters').fromStreamPair(pair, options);
};
Duplex.toWeb = function (duplex, options) {
  return require('internal/webstreams/adapters').toStreamPair(duplex, options);
};

module.exports = Duplex;
