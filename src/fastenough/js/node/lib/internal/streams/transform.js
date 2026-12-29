// Node's Transform stream (`internal/streams/transform`).
'use strict';

const Duplex = require('internal/streams/duplex');
const { codes } = require('internal/errors');
const destroyImpl = require('internal/streams/destroy');

const { Object } = globalThis;
const { setPrototypeOf: ObjectSetPrototypeOf } = Object;

function TransformState(stream) {
  this.afterTransform = afterTransform.bind(undefined, stream);
  this.transforming = false;
  this.writecb = null;
  this.pendingWriteCb = null;
}

function afterTransform(stream, er, data) {
  const ts = stream._transformState;
  ts.transforming = false;

  const cb = ts.writecb;
  if (cb === null) {
    destroyImpl.errorOrDestroy(stream, new codes.ERR_MULTIPLE_CALLBACK());
    return;
  }

  ts.writecb = null;

  if (data !== null && data !== undefined) {
    stream.push(data);
  }

  if (er) {
    cb(er);
    return;
  }

  const rs = stream._readableState;
  const ws = stream._writableState;
  rs.reading = false;

  if (ws.ending || rs.needReadable || rs.length < rs.highWaterMark) {
    cb();
  } else {
    ts.pendingWriteCb = cb;
  }
}

function Transform(options) {
  if (!(this instanceof Transform)) {
    return new Transform(options);
  }

  Duplex.call(this, options);

  this._transformState = new TransformState(this);
  this._readableState.needReadable = true;
  this._readableState.sync = false;

  this.on('prefinish', prefinish);

  if (options) {
    if (typeof options.transform === 'function') {
      this._transform = options.transform;
    }
    if (typeof options.flush === 'function') {
      this._flush = options.flush;
    }
  }
}

ObjectSetPrototypeOf(Transform.prototype, Duplex.prototype);
ObjectSetPrototypeOf(Transform, Duplex);

function final(cb) {
  if (typeof this._flush === 'function' && !this._readableState.destroyed) {
    this._flush((er, data) => {
      if (er) {
        if (cb) cb(er);
        else this.destroy(er);
        return;
      }
      if (data !== null && data !== undefined) {
        this.push(data);
      }
      this.push(null);
      if (cb) cb();
    });
  } else {
    this.push(null);
    if (cb) cb();
  }
}

// A stream with its own `_final` still has its `_flush` run, as Node does.
function prefinish() {
  if (this._final !== final) final.call(this);
}

Transform.prototype._final = final;

Transform.prototype._transform = function (chunk, encoding, callback) {
  throw new codes.ERR_METHOD_NOT_IMPLEMENTED('_transform()');
};

Transform.prototype._write = function (chunk, encoding, callback) {
  const ts = this._transformState;
  ts.writecb = callback;
  ts.transforming = true;
  this._transform(chunk, encoding, ts.afterTransform);
};

Transform.prototype._read = function () {
  const ts = this._transformState;
  if (ts.pendingWriteCb !== null) {
    const cb = ts.pendingWriteCb;
    ts.pendingWriteCb = null;
    cb();
  }
};

Transform.prototype._destroy = function (err, cb) {
  Duplex.prototype._destroy.call(this, err, cb);
};

module.exports = Transform;
