// Node's `readline/promises`: an Interface whose question() gives a promise,
// and Readline, which gathers cursor moves until commit().
'use strict';

const {
  Interface: Base, kQuestion, kQuestionCancel, AbortError, validateAbortSignal,
} = require('internal/readline/interface');
const {
  lineSequence, columnSequence, moveSequence,
} = require('internal/readline/cursor');
const { codes } = require('internal/errors');
const Writable = require('internal/streams/writable');
const { nextTick } = require('process');

const { Number, Promise } = globalThis;
const { isInteger: NumberIsInteger } = Number;

function checkInteger(value, name) {
  if (typeof value !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'number', value);
  }
  if (!NumberIsInteger(value)) {
    throw new codes.ERR_OUT_OF_RANGE(name, 'an integer', value);
  }
}

class Interface extends Base {
  question(query, options) {
    const signal = options?.signal;
    return new Promise((resolve, reject) => {
      let callback = resolve;
      if (signal) {
        validateAbortSignal(signal, 'options.signal');
        const aborted = () =>
          new AbortError(undefined, { cause: signal.reason });
        if (signal.aborted) {
          reject(aborted());
          return;
        }
        const onAbort = () => {
          this[kQuestionCancel]();
          reject(aborted());
        };
        signal.addEventListener('abort', onAbort, { once: true });
        callback = (answer) => {
          signal.removeEventListener('abort', onAbort);
          resolve(answer);
        };
      }
      this[kQuestion](query, callback);
    });
  }
}

class Readline {
  #stream;
  #autoCommit = false;
  #pending = [];

  constructor(stream, options = undefined) {
    if (!(stream instanceof Writable)) {
      throw new codes.ERR_INVALID_ARG_TYPE('stream', 'Writable', stream);
    }
    this.#stream = stream;
    if (options?.autoCommit != null) {
      if (typeof options.autoCommit !== 'boolean') {
        throw new codes.ERR_INVALID_ARG_TYPE(
          'options.autoCommit', 'boolean', options.autoCommit);
      }
      this.#autoCommit = options.autoCommit;
    }
  }

  #add(sequence) {
    if (this.#autoCommit) nextTick(() => this.#stream.write(sequence));
    else this.#pending.push(sequence);
    return this;
  }

  cursorTo(x, y = undefined) {
    checkInteger(x, 'x');
    if (y != null) checkInteger(y, 'y');
    return this.#add(columnSequence(x, y));
  }

  moveCursor(dx, dy) {
    checkInteger(dx, 'dx');
    checkInteger(dy, 'dy');
    return this.#add(moveSequence(dx, dy));
  }

  clearLine(dir) {
    checkInteger(dir, 'dir');
    if (dir < -1 || dir > 1) {
      throw new codes.ERR_OUT_OF_RANGE('dir', '>= -1 && <= 1', dir);
    }
    return this.#add(lineSequence(dir));
  }

  clearScreenDown() {
    return this.#add('\x1b[0J');
  }

  commit() {
    return new Promise((resolve) => {
      this.#stream.write(this.#pending.join(''), resolve);
      this.#pending = [];
    });
  }

  rollback() {
    this.#pending = [];
    return this;
  }
}

function createInterface(input, output, completer, terminal) {
  return new Interface(input, output, completer, terminal);
}

module.exports = { Interface, Readline, createInterface };
