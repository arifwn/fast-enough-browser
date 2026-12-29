// Node's pipeline (`internal/streams/pipeline`).
'use strict';

const { codes } = require('internal/errors');
const { nextTick } = require('process');
const eos = require('internal/streams/end_of_stream');
const { destroyer } = require('internal/streams/destroy');
const Readable = require('internal/streams/readable');
const PassThrough = require('internal/streams/passthrough');
const Duplex = require('internal/streams/duplex');
const { validateAbortSignal } = require('internal/streams/add_abort_signal');
const {
  AbortError,
  isClosed,
  isIterable,
  isNodeStream,
  isReadableNodeStream,
  isWritableNodeStream,
  nop,
  willEmitClose,
} = require('internal/streams/utils');

const { Array, Promise } = globalThis;
const { isArray: ArrayIsArray } = Array;

function isCloseEmitted(stream) {
  const r = stream._readableState;
  const w = stream._writableState;
  if (r || w) {
    return Boolean(r?.closeEmitted || w?.closeEmitted);
  }
  return isClosed(stream);
}
function popCallback(streams) {
  if (typeof streams[streams.length - 1] !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'streams[stream.length - 1]',
      'function',
      streams[streams.length - 1]
    );
  }
  return streams.pop();
}

function makeAsyncIterable(val) {
  if (isIterable(val)) {
    return val;
  }
  if (isReadableNodeStream(val)) {
    return val;
  }
  throw new codes.ERR_INVALID_ARG_TYPE(
    'val',
    ['Readable', 'Iterable', 'AsyncIterable'],
    val
  );
}

function pump(iterable, writable, finish, { end } = { end: true }) {
  let error = false;
  let aborted = false;

  const ondestroy = (err) => {
    if (error) return;
    error = true;
    aborted = true;
    if (typeof writable.destroy === 'function') {
      writable.destroy(err);
    }
  };

  (async () => {
    try {
      for await (const chunk of iterable) {
        if (aborted || writable.destroyed) return;
        if (!writable.write(chunk)) {
          await new Promise((resolve, reject) => {
            function onDrain() {
              cleanup();
              resolve();
            }
            function onClose() {
              cleanup();
              reject(new codes.ERR_STREAM_PREMATURE_CLOSE());
            }
            function onError(err) {
              cleanup();
              reject(err);
            }
            function cleanup() {
              writable.removeListener('drain', onDrain);
              writable.removeListener('close', onClose);
              writable.removeListener('error', onError);
            }
            writable.on('drain', onDrain);
            writable.on('close', onClose);
            writable.on('error', onError);
          });
        }
      }
      if (!aborted && !writable.destroyed && end !== false) {
        writable.end();
      }
      finish(null);
    } catch (err) {
      ondestroy(err);
      finish(err);
    }
  })();

  return ondestroy;
}

function wrapTransformFn(fn, signal) {
  let inputStream;
  let outputPromise;
  const pt = new PassThrough({ objectMode: true });

  const duplex = new Duplex({
    objectMode: true,
    read() {
      if (inputStream) {
        // Output is pulled via Readable.from below; this wrapper bridges pipe().
      }
    },
    write(chunk, encoding, cb) {
      if (pt.write(chunk, encoding)) {
        cb();
      } else {
        pt.once('drain', cb);
      }
    },
    final(cb) {
      pt.end(cb);
    },
    destroy(err, cb) {
      pt.destroy(err);
      cb(err);
    },
  });

  // Connect fn(pt) -> duplex's readable side asynchronously.
  (async () => {
    try {
      const iter = await fn(pt, { signal });
      if (iter == null || !isIterable(iter)) {
        duplex.push(null);
        return;
      }
      for await (const chunk of iter) {
        if (duplex.destroyed) return;
        if (chunk === null) {
          throw new codes.ERR_STREAM_NULL_VALUES();
        }
        if (!duplex.push(chunk)) {
          await new Promise((resolve) => {
            const origRead = duplex._read;
            const done = () => {
              duplex._read = origRead;
              duplex.removeListener('close', done);
              resolve();
            };
            duplex._read = done;
            duplex.once('close', done);
          });
        }
      }
      if (!duplex.destroyed) {
        duplex.push(null);
      }
    } catch (err) {
      duplex.destroy(err);
    }
  })();

  return duplex;
}

function pipe(src, dst, finish, { end } = { end: true }) {
  src.pipe(dst, { end });

  // Propagate stream.destroy() if src is a legacy stream without autoDestroy.
  if (src._readableState && dst._writableState) {
    return eos(dst, { readable: false }, finish);
  }
  return nop;
}

function pipeline(...streams) {
  const callback = popCallback(streams);
  if (streams.length === 1 && ArrayIsArray(streams[0])) {
    streams = streams[0];
  }
  if (streams.length < 2) {
    throw new codes.ERR_MISSING_ARGS('streams');
  }
  return pipelineImpl(streams, callback);
}

function pipelineImpl(streams, callback, options) {
  if (!ArrayIsArray(streams)) {
    throw new codes.ERR_INVALID_ARG_TYPE('streams', 'Array', streams);
  }
  if (streams.length < 2) {
    throw new codes.ERR_MISSING_ARGS('streams');
  }

  const signal = options?.signal;
  const end = options?.end !== false;
  if (signal !== undefined) {
    validateAbortSignal(signal, 'options.signal');
  }

  let error;
  let value;
  const destroys = [];
  let finishCount = 0;

  let aborter;
  function abortAll(err) {
    if (!error) {
      error = err;
    }
    while (destroys.length > 0) {
      destroys.shift()(err);
    }
  }

  if (signal) {
    aborter = () => {
      abortAll(new AbortError(undefined, { cause: signal.reason }));
    };
    signal.addEventListener('abort', aborter, { once: true });
  }

  let done = false;
  function finish(err) {
    if (done) return;
    const firstError = !error;
    if (err && firstError) {
      error = err;
    }

    if (firstError && err) {
      while (destroys.length > 0) {
        destroys.shift()(err);
      }
    }

    if (finishCount > 0) {
      finishCount--;
    }

    if (finishCount === 0) {
      done = true;
      if (signal && aborter && typeof signal.removeEventListener === 'function') {
        signal.removeEventListener('abort', aborter);
      }
      callback(error, value);
    }
  }

  const normalized = [];
  let ret;

  try {
    for (let i = 0; i < streams.length; i++) {
      const stream = streams[i];
      const isFirst = i === 0;
      const isLast = i === streams.length - 1;

      if (isNodeStream(stream)) {
        normalized.push(stream);
        finishCount++;
        destroys.push(((s) => (err) => destroyer(s, err))(stream));
        eos(
          stream,
          {
            readable: !isLast,
            writable: !isFirst,
          },
          (err) => {
            if (err && willEmitClose(stream) && !isCloseEmitted(stream)) {
              if (!error) error = err;
              while (destroys.length > 0) {
                destroys.shift()(error);
              }
              stream.once('close', () => finish(err));
              return;
            }
            finish(err);
          }
        );
      } else if (typeof stream === 'function') {
        if (isFirst) {
          const produced = stream({ signal });
          if (isNodeStream(produced)) {
            normalized.push(produced);
            finishCount++;
            destroys.push(((s) => (err) => destroyer(s, err))(produced));
            eos(produced, { readable: true, writable: false }, finish);
          } else if (isIterable(produced)) {
            const r = Readable.from(produced);
            normalized.push(r);
            finishCount++;
            destroys.push((err) => destroyer(r, err));
            eos(r, { readable: true, writable: false }, finish);
          } else {
            throw new codes.ERR_INVALID_RETURN_VALUE(
              'Iterable, AsyncIterable or Stream',
              'stream',
              produced
            );
          }
        } else if (isLast) {
          const prev = normalized[normalized.length - 1];
          finishCount++;
          const pt = new PassThrough({ objectMode: prev._readableState?.objectMode });
          normalized.push(pt);
          destroys.push((err) => destroyer(pt, err));

          (async () => {
            try {
              const result = await stream(pt, { signal });
              if (result !== null && result !== undefined && isIterable(result)) {
                for await (const _ of result) {
                  // Drain trailing async generator output.
                }
              } else {
                value = result;
              }
              finish(null);
            } catch (err) {
              finish(err);
            }
          })();
        } else {
          const t = wrapTransformFn(stream, signal);
          normalized.push(t);
          finishCount++;
          destroys.push((err) => destroyer(t, err));
          eos(t, { readable: true, writable: true }, finish);
        }
      } else if (isIterable(stream)) {
        if (isFirst) {
          const r = Readable.from(stream);
          normalized.push(r);
          finishCount++;
          destroys.push((err) => destroyer(r, err));
          eos(r, { readable: true, writable: false }, finish);
        } else {
          throw new codes.ERR_INVALID_ARG_TYPE(
            'stream',
            ['Stream', 'Function'],
            stream
          );
        }
      } else {
        throw new codes.ERR_INVALID_ARG_TYPE(
          `streams[${i}]`,
          ['Stream', 'Iterable', 'AsyncIterable', 'Function'],
          stream
        );
      }
    }

    for (let i = 0; i < normalized.length - 1; i++) {
      const src = normalized[i];
      const dst = normalized[i + 1];
      const isLastPair = i === normalized.length - 2;
      src.pipe(dst, { end: isLastPair ? end : true });
    }

    if (signal?.aborted) {
      nextTick(aborter);
    }
  } catch (err) {
    while (destroys.length > 0) {
      destroys.shift()();
    }
    throw err;
  }

  return normalized[normalized.length - 1];
}

module.exports = { pipeline, pipelineImpl };
