// Readable.from(iterable, opts) (`internal/streams/from`).
'use strict';

const { codes } = require('internal/errors');
const { Buffer } = require('buffer');
const { nextTick } = require('process');

const { Promise, Symbol, TypeError } = globalThis;
const SymbolIterator = Symbol.iterator;
const SymbolAsyncIterator = Symbol.asyncIterator;
const PromiseResolve = Promise.resolve.bind(Promise);

function from(Readable, iterable, opts) {
  let iterator;
  if (typeof iterable === 'string' || iterable instanceof Buffer) {
    return new Readable({
      objectMode: true,
      ...opts,
      read() {
        this.push(iterable);
        this.push(null);
      },
    });
  }

  let isAsync;
  if (iterable && iterable[SymbolAsyncIterator]) {
    isAsync = true;
    iterator = iterable[SymbolAsyncIterator]();
  } else if (iterable && iterable[SymbolIterator]) {
    isAsync = false;
    iterator = iterable[SymbolIterator]();
  } else {
    throw new codes.ERR_INVALID_ARG_TYPE('iterable', ['Iterable'], iterable);
  }

  const readable = new Readable({
    objectMode: true,
    highWaterMark: 1,
    ...opts,
  });

  // Reading state to avoid concurrent calls to next().
  let reading = false;
  let needToClose = false;

  readable._read = function () {
    if (!reading) {
      reading = true;
      next();
    }
  };

  readable._destroy = function (error, cb) {
    needToClose = true;
    close(error).then(
      () => {
        nextTick(cb, error);
      },
      (e) => {
        nextTick(cb, e || error);
      }
    );
  };

  async function close(error) {
    const hadError = error !== undefined && error !== null;
    const hasThrow = typeof iterator.throw === 'function';
    if (hadError && hasThrow) {
      const { value, done } = await iterator.throw(error);
      await value;
      if (done) return;
    }
    if (typeof iterator.return === 'function') {
      const { value } = await iterator.return();
      await value;
    }
  }

  async function next() {
    for (;;) {
      try {
        const { value, done } = isAsync
          ? await iterator.next()
          : iterator.next();

        if (done) {
          reading = false;
          readable.push(null);
          return;
        }

        const res =
          value && typeof value.then === 'function' ? await value : value;

        if (needToClose || readable.destroyed) {
          reading = false;
          return;
        }

        if (res === null) {
          reading = false;
          throw new codes.ERR_STREAM_NULL_VALUES();
        }

        if (readable.push(res)) {
          continue;
        }

        reading = false;
        return;
      } catch (err) {
        reading = false;
        readable.destroy(err);
        return;
      }
    }
  }

  return readable;
}

module.exports = from;
