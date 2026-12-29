// WHATWG AbortController and AbortSignal (`internal/abort_controller`).
'use strict';

const { codes } = require('internal/errors');
const { DOMException } = require('internal/web/dom_exception');
const {
  Event,
  EventTarget,
  initEventTargetSlots,
  markTrustedEvent,
} = require('internal/event_target');
const { inspect } = require('internal/util/inspect');

const { defineProperty: ObjectDefineProperty } = Object;
const { isInteger: NumberIsInteger } = Number;
const SymbolIterator = Symbol.iterator;
const SymbolToStringTag = Symbol.toStringTag;
const customInspect = Symbol.for('nodejs.util.inspect.custom');

const kConstructToken = Symbol('kConstructToken');
const kAborted = Symbol('kAborted');
const kReason = Symbol('kReason');
const kOnAbort = Symbol('kOnAbort');
const kOnAbortListener = Symbol('kOnAbortListener');
const kSignal = Symbol('kSignal');
const kDependentCleanups = Symbol('kDependentCleanups');

const MAX_TIMEOUT = 4294967295;

function isAbortSignal(value) {
  return value !== null && typeof value === 'object' && kAborted in value;
}

function checkAbortSignal(self) {
  if (!isAbortSignal(self)) {
    throw new codes.ERR_INVALID_THIS('AbortSignal');
  }
}

function isAbortController(value) {
  return value !== null && typeof value === 'object' && kSignal in value;
}

function checkAbortController(self) {
  if (!isAbortController(self)) {
    throw new codes.ERR_INVALID_THIS('AbortController');
  }
}

function makeAbortError() {
  return new DOMException('This operation was aborted', 'AbortError');
}

function makeTimeoutError() {
  return new DOMException('The operation was aborted due to timeout', 'TimeoutError');
}

function triggerAbort(signal, reason) {
  if (signal[kAborted]) return;
  signal[kAborted] = true;
  signal[kReason] = reason !== undefined ? reason : makeAbortError();

  const cleanups = signal[kDependentCleanups];
  if (cleanups !== null) {
    signal[kDependentCleanups] = null;
    for (let i = 0; i < cleanups.length; i++) {
      cleanups[i]();
    }
  }

  const event = new Event('abort');
  markTrustedEvent(event);
  signal.dispatchEvent(event);
}

class AbortSignal extends EventTarget {
  constructor(token = undefined) {
    if (token !== kConstructToken) {
      throw new codes.ERR_ILLEGAL_CONSTRUCTOR();
    }
    super();
    this[kAborted] = false;
    this[kReason] = undefined;
    this[kOnAbort] = null;
    this[kOnAbortListener] = null;
    this[kDependentCleanups] = null;
  }

  get aborted() {
    checkAbortSignal(this);
    return this[kAborted];
  }

  get reason() {
    checkAbortSignal(this);
    return this[kReason];
  }

  get onabort() {
    checkAbortSignal(this);
    return this[kOnAbort];
  }

  set onabort(handler) {
    checkAbortSignal(this);
    const valid = typeof handler === 'function' ||
      (handler !== null && typeof handler === 'object');
    if (!valid) {
      if (this[kOnAbortListener] !== null) {
        this.removeEventListener('abort', this[kOnAbortListener]);
        this[kOnAbortListener] = null;
      }
      this[kOnAbort] = null;
      return;
    }
    this[kOnAbort] = handler;
    if (this[kOnAbortListener] === null) {
      const wrapper = (event) => {
        const fn = this[kOnAbort];
        if (typeof fn === 'function') {
          fn.call(this, event);
        } else if (fn !== null && typeof fn === 'object' && typeof fn.handleEvent === 'function') {
          fn.handleEvent(event);
        }
      };
      this[kOnAbortListener] = wrapper;
      this.addEventListener('abort', wrapper);
    }
  }

  throwIfAborted() {
    checkAbortSignal(this);
    if (this[kAborted]) {
      throw this[kReason];
    }
  }

  [customInspect](depth, options) {
    checkAbortSignal(this);
    if (depth < 0) return '[AbortSignal]';
    const next = {
      ...options,
      depth: options.depth === null ? null : options.depth - 1,
    };
    return `AbortSignal ${inspect({ aborted: this[kAborted] }, next)}`;
  }

  static abort(reason = undefined) {
    const signal = new AbortSignal(kConstructToken);
    signal[kAborted] = true;
    signal[kReason] = reason !== undefined ? reason : makeAbortError();
    return signal;
  }

  static timeout(delay) {
    if (typeof delay !== 'number') {
      throw new codes.ERR_INVALID_ARG_TYPE('delay', 'number', delay);
    }
    if (!NumberIsInteger(delay)) {
      throw new codes.ERR_OUT_OF_RANGE('delay', 'an integer', delay);
    }
    if (delay < 0 || delay > MAX_TIMEOUT) {
      throw new codes.ERR_OUT_OF_RANGE('delay', `>= 0 && <= ${MAX_TIMEOUT}`, delay);
    }
    const signal = new AbortSignal(kConstructToken);
    const timers = require('internal/timers/main');
    const handle = timers.setTimeout(() => {
      triggerAbort(signal, makeTimeoutError());
    }, delay);
    handle.unref();
    return signal;
  }

  static any(signals) {
    if (
      signals === null ||
      typeof signals !== 'object' ||
      typeof signals[SymbolIterator] !== 'function'
    ) {
      throw new codes.ERR_INVALID_ARG_TYPE('signals', 'Iterable', signals);
    }
    const list = [];
    let idx = 0;
    for (const sig of signals) {
      if (!isAbortSignal(sig)) {
        throw new codes.ERR_INVALID_ARG_TYPE(`signals[${idx}]`, 'AbortSignal', sig);
      }
      list[idx++] = sig;
    }

    for (let i = 0; i < list.length; i++) {
      if (list[i][kAborted]) {
        return AbortSignal.abort(list[i][kReason]);
      }
    }

    const composite = new AbortSignal(kConstructToken);
    if (list.length === 0) return composite;

    const cleanups = [];
    composite[kDependentCleanups] = cleanups;
    for (let i = 0; i < list.length; i++) {
      const src = list[i];
      const onSrcAbort = () => {
        triggerAbort(composite, src[kReason]);
      };
      src.addEventListener('abort', onSrcAbort, { once: true });
      cleanups[cleanups.length] = () => {
        src.removeEventListener('abort', onSrcAbort);
      };
    }
    return composite;
  }
}

ObjectDefineProperty(AbortSignal.prototype, SymbolToStringTag, {
  value: 'AbortSignal',
  configurable: true,
});
for (const prop of ['aborted', 'reason', 'onabort', 'throwIfAborted']) {
  ObjectDefineProperty(AbortSignal.prototype, prop, {
    enumerable: true,
    configurable: true,
  });
}

class AbortController {
  constructor() {
    this[kSignal] = new AbortSignal(kConstructToken);
  }

  get signal() {
    checkAbortController(this);
    return this[kSignal];
  }

  abort(reason = undefined) {
    checkAbortController(this);
    triggerAbort(this[kSignal], reason);
  }

  [customInspect](depth, options) {
    checkAbortController(this);
    if (depth < 0) return '[AbortController]';
    const next = {
      ...options,
      depth: options.depth === null ? null : options.depth,
    };
    return `AbortController ${inspect({ signal: this[kSignal] }, next)}`;
  }
}

ObjectDefineProperty(AbortController.prototype, SymbolToStringTag, {
  value: 'AbortController',
  configurable: true,
});
for (const prop of ['signal', 'abort']) {
  ObjectDefineProperty(AbortController.prototype, prop, {
    enumerable: true,
    configurable: true,
  });
}

module.exports = {
  AbortController,
  AbortSignal,
  initEventTargetSlots,
};
