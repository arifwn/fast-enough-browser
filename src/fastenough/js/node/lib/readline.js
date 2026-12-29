// Node's `readline` module: createInterface over any input, the cursor escapes
// and emitKeypressEvents. The work is internal/readline/'s.
'use strict';

const {
  Interface: Base, kQuestion, kQuestionCancel, AbortError, validateAbortSignal,
} = require('internal/readline/interface');
const {
  clearLine, clearScreenDown, cursorTo, moveCursor,
} = require('internal/readline/cursor');
const { emitKeypressEvents } = require('internal/readline/keys');

const { Promise, Symbol } = globalThis;
const kPromisify = Symbol.for('nodejs.util.promisify.custom');

class Interface extends Base {
  question(query, options, callback) {
    callback = typeof options === 'function' ? options : callback;
    const signal = options?.signal;
    if (signal) {
      validateAbortSignal(signal, 'options.signal');
      if (signal.aborted) return;
      const answered = callback;
      const onAbort = () => this[kQuestionCancel]();
      signal.addEventListener('abort', onAbort, { once: true });
      callback = typeof answered !== 'function' ? answered : (answer) => {
        signal.removeEventListener('abort', onAbort);
        answered(answer);
      };
    }
    if (typeof callback === 'function') this[kQuestion](query, callback);
  }
}

Interface.prototype.question[kPromisify] = function question(query, options) {
  const signal = options?.signal;
  if (signal?.aborted) {
    return Promise.reject(new AbortError(undefined, { cause: signal.reason }));
  }
  return new Promise((resolve, reject) => {
    let callback = resolve;
    if (signal) {
      const onAbort = () => {
        this[kQuestionCancel]();
        reject(new AbortError(undefined, { cause: signal.reason }));
      };
      signal.addEventListener('abort', onAbort, { once: true });
      callback = (answer) => {
        signal.removeEventListener('abort', onAbort);
        resolve(answer);
      };
    }
    this[kQuestion](query, callback);
  });
};

function createInterface(input, output, completer, terminal) {
  return new Interface(input, output, completer, terminal);
}

module.exports = {
  Interface,
  clearLine,
  clearScreenDown,
  createInterface,
  cursorTo,
  emitKeypressEvents,
  moveCursor,
};
Object.defineProperty(module.exports, 'promises', {
  configurable: true,
  enumerable: true,
  get: () => require('readline/promises'),
});
