// Node's EventEmitter and events module helpers.
'use strict';

const { codes } = require('internal/errors');
const { validateAbortSignal } = require('internal/validators');

const { apply: ReflectApply, ownKeys: ReflectOwnKeys } = Reflect;
const {
  create: ObjectCreate,
  defineProperty: ObjectDefineProperty,
  getPrototypeOf: ObjectGetPrototypeOf,
} = Object;
const {
  push: arrayPush,
  shift: arrayShift,
  slice: arraySlice,
  splice: arraySplice,
  unshift: arrayUnshift,
} = Array.prototype;
const { isNaN: NumberIsNaN } = Number;
const PromiseCtor = Promise;

const kErrorMonitor = Symbol('events.errorMonitor');
const kCaptureRejection = Symbol.for('nodejs.rejection');

let defaultMaxListeners = 10;
let captureRejections = false;

class AbortError extends Error {
  constructor(message = 'The operation was aborted', options = undefined) {
    super(message, options);
    ObjectDefineProperty(this, 'code', {
      value: 'ABORT_ERR',
      enumerable: true,
      writable: true,
      configurable: true,
    });
    ObjectDefineProperty(this, 'name', {
      value: 'AbortError',
      enumerable: true,
      writable: true,
      configurable: true,
    });
  }
}

function checkListener(listener) {
  if (typeof listener !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE('listener', 'function', listener);
  }
}

function checkMaxListeners(n, name) {
  if (typeof n !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'number', n);
  }
  if (NumberIsNaN(n) || n < 0) {
    throw new codes.ERR_OUT_OF_RANGE(name, '>= 0', n);
  }
}

function emitterName(target) {
  if (
    target !== null &&
    typeof target === 'object' &&
    target.constructor &&
    target.constructor.name
  ) {
    return `[${target.constructor.name}]`;
  }
  return '[EventEmitter]';
}

function EventEmitter(opts) {
  EventEmitter.init.call(this, opts);
}

EventEmitter.EventEmitter = EventEmitter;
EventEmitter.usingDomains = false;
EventEmitter.errorMonitor = kErrorMonitor;
EventEmitter.captureRejectionSymbol = kCaptureRejection;

ObjectDefineProperty(EventEmitter, 'defaultMaxListeners', {
  enumerable: true,
  get() {
    return defaultMaxListeners;
  },
  set(arg) {
    checkMaxListeners(arg, 'defaultMaxListeners');
    defaultMaxListeners = arg;
  },
});

ObjectDefineProperty(EventEmitter, 'captureRejections', {
  enumerable: true,
  get() {
    return captureRejections;
  },
  set(arg) {
    if (typeof arg !== 'boolean') {
      throw new codes.ERR_INVALID_ARG_TYPE(
        'EventEmitter.captureRejections',
        'boolean',
        arg
      );
    }
    captureRejections = arg;
  },
});

EventEmitter.init = function init() {
  if (
    this._events === undefined ||
    this._events === ObjectGetPrototypeOf(this)._events
  ) {
    this._events = ObjectCreate(null);
    this._eventsCount = 0;
  }
  this._maxListeners = this._maxListeners;
};

EventEmitter.prototype._events = undefined;
EventEmitter.prototype._eventsCount = 0;
EventEmitter.prototype._maxListeners = undefined;

function _getMaxListeners(that) {
  if (that._maxListeners === undefined) {
    return EventEmitter.defaultMaxListeners;
  }
  return that._maxListeners;
}

EventEmitter.prototype.setMaxListeners = function setMaxListeners(n) {
  checkMaxListeners(n, 'setMaxListeners');
  this._maxListeners = n;
  return this;
};

EventEmitter.prototype.getMaxListeners = function getMaxListeners() {
  return _getMaxListeners(this);
};

function _addListener(target, type, listener, prepend) {
  checkListener(listener);

  let events = target._events;
  let existing;

  if (events === undefined) {
    events = target._events = ObjectCreate(null);
    target._eventsCount = 0;
  } else {
    if (events.newListener !== undefined) {
      target.emit('newListener', type, listener.listener || listener);
      // Re-fetch in case a newListener handler replaced _events.
      events = target._events;
    }
    existing = events[type];
  }

  if (existing === undefined) {
    events[type] = listener;
    ++target._eventsCount;
  } else {
    if (typeof existing === 'function') {
      existing = events[type] = prepend
        ? [listener, existing]
        : [existing, listener];
    } else if (prepend) {
      ReflectApply(arrayUnshift, existing, [listener]);
    } else {
      ReflectApply(arrayPush, existing, [listener]);
    }

    const m = _getMaxListeners(target);
    if (m > 0 && existing.length > m && !existing.warned) {
      existing.warned = true;
      const w = new Error(
        `Possible EventEmitter memory leak detected. ${existing.length} ` +
        `${String(type)} listeners added to ${emitterName(target)}. ` +
        `MaxListeners is ${m}. Use emitter.setMaxListeners() to increase limit`
      );
      w.name = 'MaxListenersExceededWarning';
      w.emitter = target;
      w.type = type;
      w.count = existing.length;
      // process does not exist yet on js-node-lib (runtime adds it); only
      // emit the warning if globalThis.process is present.
      if (
        typeof globalThis.process === 'object' &&
        globalThis.process !== null &&
        typeof globalThis.process.emitWarning === 'function'
      ) {
        globalThis.process.emitWarning(w);
      }
    }
  }

  return target;
}

function onceWrap(target, type, listener) {
  let fired = false;
  function wrapper(...args) {
    if (!fired) {
      target.removeListener(type, wrapper);
      fired = true;
      return ReflectApply(listener, target, args);
    }
  }
  wrapper.listener = listener;
  return wrapper;
}

EventEmitter.prototype.addListener = function addListener(type, listener) {
  return _addListener(this, type, listener, false);
};

EventEmitter.prototype.on = EventEmitter.prototype.addListener;

EventEmitter.prototype.prependListener = function prependListener(type, listener) {
  return _addListener(this, type, listener, true);
};

EventEmitter.prototype.once = function once(type, listener) {
  checkListener(listener);
  this.on(type, onceWrap(this, type, listener));
  return this;
};

EventEmitter.prototype.prependOnceListener = function prependOnceListener(type, listener) {
  checkListener(listener);
  this.prependListener(type, onceWrap(this, type, listener));
  return this;
};

EventEmitter.prototype.removeListener = function removeListener(type, listener) {
  checkListener(listener);

  const events = this._events;
  if (events === undefined) return this;

  const list = events[type];
  if (list === undefined) return this;

  if (list === listener || list.listener === listener) {
    if (--this._eventsCount === 0) {
      this._events = ObjectCreate(null);
    } else {
      delete events[type];
      if (events.removeListener !== undefined) {
        this.emit('removeListener', type, list.listener || listener);
      }
    }
  } else if (typeof list !== 'function') {
    let position = -1;
    let originalListener;
    for (let i = list.length - 1; i >= 0; --i) {
      if (list[i] === listener || list[i].listener === listener) {
        originalListener = list[i].listener;
        position = i;
        break;
      }
    }
    if (position < 0) return this;

    if (position === 0) {
      ReflectApply(arrayShift, list, []);
    } else {
      ReflectApply(arraySplice, list, [position, 1]);
    }
    if (list.length === 1) {
      events[type] = list[0];
    }
    if (events.removeListener !== undefined) {
      this.emit('removeListener', type, originalListener || listener);
    }
  }

  return this;
};

EventEmitter.prototype.off = EventEmitter.prototype.removeListener;

EventEmitter.prototype.removeAllListeners = function removeAllListeners(type) {
  const events = this._events;
  if (events === undefined) return this;

  if (events.removeListener === undefined) {
    if (arguments.length === 0) {
      this._events = ObjectCreate(null);
      this._eventsCount = 0;
    } else if (events[type] !== undefined) {
      if (--this._eventsCount === 0) {
        this._events = ObjectCreate(null);
      } else {
        delete events[type];
      }
    }
    return this;
  }

  if (arguments.length === 0) {
    const keys = ReflectOwnKeys(events);
    for (let i = 0; i < keys.length; ++i) {
      const key = keys[i];
      if (key === 'removeListener') continue;
      this.removeAllListeners(key);
    }
    this.removeAllListeners('removeListener');
    this._events = ObjectCreate(null);
    this._eventsCount = 0;
    return this;
  }

  const listeners = events[type];
  if (typeof listeners === 'function') {
    this.removeListener(type, listeners);
  } else if (listeners !== undefined) {
    for (let i = listeners.length - 1; i >= 0; --i) {
      this.removeListener(type, listeners[i]);
    }
  }
  return this;
};

EventEmitter.prototype.emit = function emit(type, ...args) {
  let doError = type === 'error';
  const events = this._events;
  if (events !== undefined) {
    if (doError && events[kErrorMonitor] !== undefined) {
      ReflectApply(EventEmitter.prototype.emit, this, [kErrorMonitor, ...args]);
    }
    doError = doError && events.error === undefined;
  } else if (!doError) {
    return false;
  }

  if (doError) {
    let er;
    if (args.length > 0) er = args[0];
    if (er instanceof Error) {
      throw er;
    }
    const err = new codes.ERR_UNHANDLED_ERROR(er);
    err.context = er;
    throw err;
  }

  const handler = events[type];
  if (handler === undefined) return false;

  if (typeof handler === 'function') {
    ReflectApply(handler, this, args);
  } else {
    const len = handler.length;
    const listeners = ReflectApply(arraySlice, handler, []);
    for (let i = 0; i < len; ++i) {
      ReflectApply(listeners[i], this, args);
    }
  }
  return true;
};

function _listeners(target, type, unwrap) {
  const events = target._events;
  if (events === undefined) return [];
  const evlistener = events[type];
  if (evlistener === undefined) return [];
  if (typeof evlistener === 'function') {
    return unwrap ? [evlistener.listener || evlistener] : [evlistener];
  }
  const len = evlistener.length;
  const out = new Array(len);
  for (let i = 0; i < len; ++i) {
    const fn = evlistener[i];
    out[i] = unwrap ? fn.listener || fn : fn;
  }
  return out;
}

EventEmitter.prototype.listeners = function listeners(type) {
  return _listeners(this, type, true);
};

EventEmitter.prototype.rawListeners = function rawListeners(type) {
  return _listeners(this, type, false);
};

EventEmitter.prototype.listenerCount = function listenerCount(type, listener) {
  const events = this._events;
  if (events === undefined) return 0;
  const evlistener = events[type];
  if (typeof evlistener === 'function') {
    if (listener !== undefined) {
      return evlistener === listener || evlistener.listener === listener ? 1 : 0;
    }
    return 1;
  }
  if (evlistener !== undefined) {
    if (listener !== undefined) {
      let count = 0;
      for (let i = 0; i < evlistener.length; ++i) {
        const fn = evlistener[i];
        if (fn === listener || fn.listener === listener) {
          ++count;
        }
      }
      return count;
    }
    return evlistener.length;
  }
  return 0;
};

EventEmitter.prototype.eventNames = function eventNames() {
  return this._eventsCount > 0 ? ReflectOwnKeys(this._events) : [];
};

function isEventTarget(emitter) {
  return (
    emitter !== null &&
    typeof emitter === 'object' &&
    typeof emitter.addEventListener === 'function'
  );
}

function isEventEmitter(emitter) {
  return (
    emitter !== null &&
    typeof emitter === 'object' &&
    typeof emitter.on === 'function'
  );
}


async function once(emitter, name, options = undefined) {
  if (options !== undefined && (options === null || typeof options !== 'object')) {
    throw new codes.ERR_INVALID_ARG_TYPE('options', 'object', options);
  }
  const signal = options ? options.signal : undefined;
  validateAbortSignal(signal, 'options.signal');

  const eventTarget = !isEventEmitter(emitter) && isEventTarget(emitter);
  if (!eventTarget && !isEventEmitter(emitter)) {
    throw new codes.ERR_INVALID_ARG_TYPE('emitter', 'EventEmitter', emitter);
  }

  if (signal && signal.aborted) {
    throw new AbortError(undefined, { cause: signal.reason });
  }

  return await new PromiseCtor((resolve, reject) => {
    let settled = false;
    let errorListener;
    let onAbort;

    function eventListener(...args) {
      if (settled) return;
      settled = true;
      cleanup();
      resolve(args);
    }

    function cleanup() {
      if (eventTarget) {
        if (typeof emitter.removeEventListener === 'function') {
          emitter.removeEventListener(name, eventListener);
        }
      } else {
        if (typeof emitter.removeListener === 'function') {
          emitter.removeListener(name, eventListener);
          if (errorListener !== undefined) {
            emitter.removeListener('error', errorListener);
          }
        }
      }
      if (signal && onAbort && typeof signal.removeEventListener === 'function') {
        signal.removeEventListener('abort', onAbort);
      }
    }

    if (signal) {
      onAbort = () => {
        if (settled) return;
        settled = true;
        cleanup();
        reject(new AbortError(undefined, { cause: signal.reason }));
      };
      signal.addEventListener('abort', onAbort, { once: true });
    }

    if (eventTarget) {
      emitter.addEventListener(name, eventListener, { once: true });
    } else {
      if (name !== 'error') {
        errorListener = (err) => {
          if (settled) return;
          settled = true;
          cleanup();
          reject(err);
        };
        emitter.once('error', errorListener);
      }
      emitter.once(name, eventListener);
    }
  });
}

function listenerCount(emitter, eventName) {
  if (!isEventEmitter(emitter) && !isEventTarget(emitter)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'emitter',
      ['EventEmitter', 'EventTarget'],
      emitter
    );
  }
  if (typeof emitter.listenerCount === 'function') {
    return emitter.listenerCount(eventName);
  }
  return 0;
}

function getEventListeners(emitter, name) {
  if (!isEventEmitter(emitter) && !isEventTarget(emitter)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'emitter',
      ['EventEmitter', 'EventTarget'],
      emitter
    );
  }
  if (typeof emitter.listeners === 'function') {
    return emitter.listeners(name);
  }
  return [];
}

function getMaxListeners(emitter) {
  if (!isEventEmitter(emitter) && !isEventTarget(emitter)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'emitter',
      ['EventEmitter', 'EventTarget'],
      emitter
    );
  }
  if (typeof emitter.getMaxListeners === 'function') {
    return emitter.getMaxListeners();
  }
  return defaultMaxListeners;
}

function setMaxListeners(n = defaultMaxListeners, ...eventTargets) {
  checkMaxListeners(n, 'setMaxListeners');
  for (let i = 0; i < eventTargets.length; ++i) {
    const target = eventTargets[i];
    if (typeof target?.setMaxListeners === 'function') {
      target.setMaxListeners(n);
    } else if (!isEventTarget(target)) {
      throw new codes.ERR_INVALID_ARG_TYPE(
        'eventTargets',
        ['EventEmitter', 'EventTarget'],
        target
      );
    }
  }
}

// events.on: an async iterator over an event, as Node's. `highWaterMark`
// and `lowWaterMark` (pausing a stream source) are not supported.
const AsyncIteratorPrototype = ObjectGetPrototypeOf(
  ObjectGetPrototypeOf(async function* () {}).prototype);

function on(emitter, event, options = undefined) {
  if (options !== undefined && (options === null || typeof options !== 'object')) {
    throw new codes.ERR_INVALID_ARG_TYPE('options', 'object', options);
  }
  const signal = options ? options.signal : undefined;
  validateAbortSignal(signal, 'options.signal');
  if (signal && signal.aborted) {
    throw new AbortError(undefined, { cause: signal.reason });
  }
  const closeEvents = options && options.close !== undefined ? options.close : [];
  const eventTarget = !isEventEmitter(emitter) && isEventTarget(emitter);
  if (!eventTarget && !isEventEmitter(emitter)) {
    throw new codes.ERR_INVALID_ARG_TYPE('emitter', 'EventEmitter', emitter);
  }

  const unconsumedEvents = [];
  const unconsumedPromises = [];
  let error = null;
  let finished = false;
  const listeners = [];

  function listen(name, handler) {
    if (eventTarget) emitter.addEventListener(name, handler);
    else emitter.on(name, handler);
    ReflectApply(arrayPush, listeners, [[name, handler]]);
  }

  function removeAll() {
    for (let i = 0; i < listeners.length; i++) {
      const [name, handler] = listeners[i];
      if (eventTarget) emitter.removeEventListener(name, handler);
      else emitter.removeListener(name, handler);
    }
    listeners.length = 0;
    if (signal) signal.removeEventListener('abort', abortListener);
  }

  function result(value, done) {
    return { value, done };
  }

  function closeHandler() {
    removeAll();
    finished = true;
    const done = result(undefined, true);
    while (unconsumedPromises.length > 0) ReflectApply(arrayShift, unconsumedPromises, []).resolve(done);
    return PromiseCtor.resolve(done);
  }

  function errorHandler(err) {
    if (unconsumedPromises.length === 0) error = err;
    else ReflectApply(arrayShift, unconsumedPromises, []).reject(err);
    closeHandler();
  }

  function eventHandler(...args) {
    if (finished) return;
    if (unconsumedPromises.length > 0) {
      ReflectApply(arrayShift, unconsumedPromises, []).resolve(result(args, false));
    } else {
      ReflectApply(arrayPush, unconsumedEvents, [args]);
    }
  }

  function abortListener() {
    errorHandler(new AbortError(undefined, { cause: signal.reason }));
  }

  const iterator = {
    __proto__: AsyncIteratorPrototype,
    next() {
      if (unconsumedEvents.length > 0) {
        return PromiseCtor.resolve(
          result(ReflectApply(arrayShift, unconsumedEvents, []), false));
      }
      if (error) {
        const rejected = PromiseCtor.reject(error);
        error = null;
        return rejected;
      }
      if (finished) return closeHandler();
      return new PromiseCtor((resolve, reject) => {
        ReflectApply(arrayPush, unconsumedPromises, [{ resolve, reject }]);
      });
    },
    return() {
      return closeHandler();
    },
    throw(err) {
      if (!(err instanceof Error)) {
        throw new codes.ERR_INVALID_ARG_TYPE('EventEmitter.AsyncIterator', 'Error', err);
      }
      errorHandler(err);
    },
    [Symbol.asyncIterator]() {
      return this;
    },
  };

  listen(event, eventHandler);
  if (event !== 'error' && !eventTarget) listen('error', errorHandler);
  for (let i = 0; i < closeEvents.length; i++) listen(closeEvents[i], closeHandler);
  if (signal) signal.addEventListener('abort', abortListener, { once: true });
  return iterator;
}

EventEmitter.once = once;
EventEmitter.on = on;
EventEmitter.listenerCount = listenerCount;
EventEmitter.getEventListeners = getEventListeners;
EventEmitter.getMaxListeners = getMaxListeners;
EventEmitter.setMaxListeners = setMaxListeners;

module.exports = EventEmitter;
