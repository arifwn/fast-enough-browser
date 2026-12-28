// require('timers/promises').
'use strict';

const timers = require('internal/timers/main');
const { codes } = require('internal/errors');

// Taken now: the program may replace them later.
const { Error, Promise } = globalThis;
const reject = Promise.reject.bind(Promise);

function abortError(signal) {
  const error = new Error('The operation was aborted', {
    cause: signal.reason,
  });
  error.name = 'AbortError';
  error.code = 'ABORT_ERR';
  return error;
}

function checkOptions(options) {
  if (options === null || typeof options !== 'object') {
    throw new codes.ERR_INVALID_ARG_TYPE('options', 'object', options);
  }
  const { signal, ref = true } = options;
  if (signal !== undefined && (signal === null || !('aborted' in signal))) {
    throw new codes.ERR_INVALID_ARG_TYPE('options.signal', 'AbortSignal',
                                         signal);
  }
  if (typeof ref !== 'boolean') {
    throw new codes.ERR_INVALID_ARG_TYPE('options.ref', 'boolean', ref);
  }
  return { signal, ref };
}

// A promise that `start(done)` resolves, and the signal rejects.
function once(start, clear, value, options) {
  let checked;
  try {
    checked = checkOptions(options);
  } catch (error) {
    return reject(error);
  }
  const { signal, ref } = checked;
  if (signal?.aborted) return reject(abortError(signal));
  return new Promise((resolve, fail) => {
    let handle;
    const abort = () => {
      clear(handle);
      fail(abortError(signal));
    };
    handle = start(() => {
      signal?.removeEventListener('abort', abort);
      resolve(value);
    });
    if (!ref) handle.unref();
    signal?.addEventListener('abort', abort, { once: true });
  });
}

function setTimeout(after, value, options = {}) {
  return once((done) => timers.setTimeout(done, after), timers.clearTimeout,
              value, options);
}

function setImmediate(value, options = {}) {
  return once((done) => timers.setImmediate(done), timers.clearImmediate,
              value, options);
}

async function* setInterval(after, value, options = {}) {
  const { signal, ref } = checkOptions(options);
  if (signal?.aborted) throw abortError(signal);
  let pending = 0;
  let wake = null;
  const interval = timers.setInterval(() => {
    pending++;
    wake?.();
  }, after);
  if (!ref) interval.unref();
  const abort = () => wake?.();
  signal?.addEventListener('abort', abort, { once: true });
  try {
    while (!signal?.aborted) {
      if (pending === 0) {
        await new Promise((resolve) => { wake = resolve; });
        wake = null;
      }
      for (; pending > 0 && !signal?.aborted; pending--) yield value;
    }
    throw abortError(signal);
  } finally {
    timers.clearInterval(interval);
    signal?.removeEventListener('abort', abort);
  }
}

module.exports = {
  setTimeout,
  setImmediate,
  setInterval,
  scheduler: {
    wait: (delay, options) => setTimeout(delay, undefined, options),
    yield: () => setImmediate(),
  },
};
