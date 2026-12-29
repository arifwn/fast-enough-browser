// Stream destruction and construction lifecycle (`internal/streams/destroy`).
'use strict';

const { codes } = require('internal/errors');
const { nextTick } = require('process');
const { kIsDestroyed, kIsErrored, kOnConstructed, kOnDestroy } =
  require('internal/streams/utils');

const { Symbol } = globalThis;
const kDestroy = Symbol('kDestroy');
const kConstruct = Symbol('kConstruct');

function checkError(err, w, r) {
  if (err) {
    // Avoid V8 optimization issues / keep error flags consistent.
    if (r) r.errored = err;
    if (w) w.errored = err;
  }
}

function emitErrorAndCloseNT(stream, err) {
  emitErrorNT(stream, err);
  emitCloseNT(stream);
}

function emitCloseNT(stream) {
  const r = stream._readableState;
  const w = stream._writableState;

  if (w) {
    w.closed = true;
    if (typeof w[kOnDestroy] === 'function') {
      w[kOnDestroy]();
    }
  }
  if (r) r.closed = true;

  if ((!w || w.emitClose) && (!r || r.emitClose)) {
    if (r && r.closeEmitted) return;
    if (w && w.closeEmitted) return;
    if (r) r.closeEmitted = true;
    if (w) w.closeEmitted = true;
    stream.emit('close');
  }
}

function emitErrorNT(stream, err) {
  const r = stream._readableState;
  const w = stream._writableState;

  if (w && w.errorEmitted) return;
  if (r && r.errorEmitted) return;

  if (w) {
    w.errorEmitted = true;
    if (typeof w[kOnDestroy] === 'function') {
      w[kOnDestroy](err);
    }
  }
  if (r) r.errorEmitted = true;

  stream.emit('error', err);
}

function destroy(err, cb) {
  const r = this._readableState;
  const w = this._writableState;
  const s = w || r;

  if ((w && w.destroyed) || (r && r.destroyed)) {
    if (typeof cb === 'function') {
      cb();
    }
    return this;
  }

  checkError(err, w, r);

  if (w) {
    w.destroyed = true;
  }
  if (r) {
    r.destroyed = true;
  }

  // If still constructing, wait until _construct completes before calling _destroy.
  if (s && !s.constructed) {
    this.once(kDestroy, function (er) {
      _destroy(this, err || er, cb);
    });
  } else {
    _destroy(this, err, cb);
  }

  return this;
}

function _destroy(self, err, cb) {
  let called = false;

  function onDestroy(err) {
    if (called) return;
    called = true;

    const r = self._readableState;
    const w = self._writableState;

    checkError(err, w, r);

    if (w) {
      w.closed = true;
    }
    if (r) {
      r.closed = true;
    }

    if (typeof cb === 'function') {
      cb(err);
    }

    if (err) {
      nextTick(emitErrorAndCloseNT, self, err);
    } else {
      nextTick(emitCloseNT, self);
    }
  }

  self._destroy(err || null, onDestroy);
}

function undestroy() {
  const r = this._readableState;
  const w = this._writableState;

  if (r) {
    r.constructed = true;
    r.closed = false;
    r.closeEmitted = false;
    r.destroyed = false;
    r.errored = null;
    r.errorEmitted = false;
    r.reading = false;
    r.ended = r.readable !== false ? false : r.ended;
    r.endEmitted = r.readable !== false ? false : r.endEmitted;
  }

  if (w) {
    w.constructed = true;
    w.destroyed = false;
    w.closed = false;
    w.closeEmitted = false;
    w.errored = null;
    w.errorEmitted = false;
    w.finalCalled = false;
    w.prefinished = false;
    w.ended = w.writable !== false ? false : w.ended;
    w.ending = w.writable !== false ? false : w.ending;
    w.finished = w.writable !== false ? false : w.finished;
  }
}

function errorOrDestroy(stream, err, sync = false) {
  const r = stream._readableState;
  const w = stream._writableState;

  if ((w && w.destroyed) || (r && r.destroyed)) {
    return stream;
  }

  if ((r && r.autoDestroy) || (w && w.autoDestroy)) {
    stream.destroy(err);
  } else if (err) {
    if (r) r.errored = err;
    if (w) w.errored = err;
    if (sync) {
      emitErrorNT(stream, err);
    } else {
      nextTick(emitErrorNT, stream, err);
    }
  }
  return stream;
}

function construct(stream, cb) {
  if (typeof stream._construct !== 'function') {
    return;
  }

  const r = stream._readableState;
  const w = stream._writableState;

  if (r) r.constructed = false;
  if (w) w.constructed = false;

  stream.once(kConstruct, cb);

  if (stream.listenerCount(kConstruct) > 1) {
    return;
  }

  nextTick(constructNT, stream);
}

function constructNT(stream) {
  let called = false;

  function onConstruct(err) {
    if (called) {
      errorOrDestroy(stream, err ?? new codes.ERR_MULTIPLE_CALLBACK());
      return;
    }
    called = true;

    const r = stream._readableState;
    const w = stream._writableState;
    const s = w || r;

    if (r) r.constructed = true;
    if (w) w.constructed = true;

    if (s && s.destroyed) {
      stream.emit(kDestroy, err);
    } else if (err) {
      errorOrDestroy(stream, err, true);
    } else {
      stream.emit(kConstruct);
    }
  }

  try {
    stream._construct(onConstruct);
  } catch (err) {
    onConstruct(err);
  }
}

function isRequest(stream) {
  return stream && stream.setHeader && typeof stream.abort === 'function';
}

function destroyer(stream, err) {
  if (!stream) return;
  if (isRequest(stream)) return stream.abort();
  if (isRequest(stream.req)) return stream.req.abort();
  if (typeof stream.destroy === 'function') return stream.destroy(err);
  if (typeof stream.close === 'function') return stream.close();
}

module.exports = {
  construct,
  destroy,
  destroyer,
  errorOrDestroy,
  undestroy,
  kConstruct,
  kDestroy,
};
