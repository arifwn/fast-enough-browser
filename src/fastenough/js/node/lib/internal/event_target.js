// WHATWG Event, CustomEvent, and EventTarget (`internal/event_target`).
'use strict';

const timersBinding = internalBinding('timers');
const { codes } = require('internal/errors');
const { inspect } = require('internal/util/inspect');

const {
  create: ObjectCreate,
  defineProperty: ObjectDefineProperty,
} = Object;
const { apply: ReflectApply } = Reflect;
const uncurry = Function.prototype.bind.bind(Function.prototype.call);
const arrayPush = uncurry(Array.prototype.push);
const arraySlice = uncurry(Array.prototype.slice);
const arraySplice = uncurry(Array.prototype.splice);
const SymbolToStringTag = Symbol.toStringTag;
const customInspect = Symbol.for('nodejs.util.inspect.custom');

const timeOrigin = timersBinding.now();

const kType = Symbol('kType');
const kBubbles = Symbol('kBubbles');
const kCancelable = Symbol('kCancelable');
const kComposed = Symbol('kComposed');
const kDefaultPrevented = Symbol('kDefaultPrevented');
const kStopPropagation = Symbol('kStopPropagation');
const kStopImmediate = Symbol('kStopImmediate');
const kInPassive = Symbol('kInPassive');
const kDispatch = Symbol('kDispatch');
const kTarget = Symbol('kTarget');
const kCurrentTarget = Symbol('kCurrentTarget');
const kPhase = Symbol('kPhase');
const kTimeStamp = Symbol('kTimeStamp');
const kIsTrusted = Symbol('kIsTrusted');
const kDetail = Symbol('kDetail');
const kListeners = Symbol('kListeners');

const NONE = 0;
const CAPTURING_PHASE = 1;
const AT_TARGET = 2;
const BUBBLING_PHASE = 3;

function isEvent(value) {
  return value !== null && typeof value === 'object' && value[kType] !== undefined;
}

function checkEvent(self) {
  if (!isEvent(self)) {
    throw new codes.ERR_INVALID_THIS('Event');
  }
}

function isEventTarget(value) {
  return value !== null && typeof value === 'object' && value[kListeners] !== undefined;
}

function checkEventTarget(self) {
  if (!isEventTarget(self)) {
    throw new codes.ERR_INVALID_THIS('EventTarget');
  }
}

function reportListenerError(err) {
  const proc = require('process');
  proc.nextTick(() => {
    throw err;
  });
}

class Event {
  constructor(type, options = undefined) {
    if (arguments.length === 0) {
      throw new codes.ERR_MISSING_ARGS('type');
    }
    if (options !== undefined && options !== null && typeof options !== 'object') {
      throw new codes.ERR_INVALID_ARG_TYPE('options', 'object', options);
    }
    this[kType] = `${type}`;
    this[kBubbles] = Boolean(options?.bubbles);
    this[kCancelable] = Boolean(options?.cancelable);
    this[kComposed] = Boolean(options?.composed);
    this[kDefaultPrevented] = false;
    this[kStopPropagation] = false;
    this[kStopImmediate] = false;
    this[kInPassive] = false;
    this[kDispatch] = false;
    this[kTarget] = null;
    this[kCurrentTarget] = null;
    this[kPhase] = NONE;
    this[kTimeStamp] = timersBinding.now() - timeOrigin;
    this[kIsTrusted] = false;
  }

  get type() {
    checkEvent(this);
    return this[kType];
  }

  get bubbles() {
    checkEvent(this);
    return this[kBubbles];
  }

  get cancelable() {
    checkEvent(this);
    return this[kCancelable];
  }

  get composed() {
    checkEvent(this);
    return this[kComposed];
  }

  get defaultPrevented() {
    checkEvent(this);
    return this[kDefaultPrevented];
  }

  get timeStamp() {
    checkEvent(this);
    return this[kTimeStamp];
  }

  get isTrusted() {
    checkEvent(this);
    return this[kIsTrusted];
  }

  get target() {
    checkEvent(this);
    return this[kTarget];
  }

  get srcElement() {
    checkEvent(this);
    return this[kTarget];
  }

  get currentTarget() {
    checkEvent(this);
    return this[kCurrentTarget];
  }

  get eventPhase() {
    checkEvent(this);
    return this[kPhase];
  }

  get returnValue() {
    checkEvent(this);
    return !this[kDefaultPrevented];
  }

  set returnValue(value) {
    checkEvent(this);
    if (!value) {
      this.preventDefault();
    }
  }

  get cancelBubble() {
    checkEvent(this);
    return this[kStopPropagation];
  }

  set cancelBubble(value) {
    checkEvent(this);
    if (value) {
      this[kStopPropagation] = true;
    }
  }

  preventDefault() {
    checkEvent(this);
    if (this[kCancelable] && !this[kInPassive]) {
      this[kDefaultPrevented] = true;
    }
  }

  stopPropagation() {
    checkEvent(this);
    this[kStopPropagation] = true;
  }

  stopImmediatePropagation() {
    checkEvent(this);
    this[kStopPropagation] = true;
    this[kStopImmediate] = true;
  }

  composedPath() {
    checkEvent(this);
    const current = this[kCurrentTarget];
    if (current === null) return [];
    const target = this[kTarget];
    return target === null ? [] : [target];
  }

  initEvent(type, bubbles = false, cancelable = false) {
    checkEvent(this);
    if (this[kDispatch]) return;
    this[kType] = `${type}`;
    this[kBubbles] = Boolean(bubbles);
    this[kCancelable] = Boolean(cancelable);
    this[kStopPropagation] = false;
    this[kStopImmediate] = false;
    this[kDefaultPrevented] = false;
    this[kTarget] = null;
    this[kCurrentTarget] = null;
    this[kPhase] = NONE;
  }

  [customInspect](depth, options) {
    checkEvent(this);
    if (depth < 0) return `[${this.constructor.name}]`;
    const next = {
      ...options,
      depth: options.depth === null ? null : options.depth - 1,
    };
    const obj = {
      type: this[kType],
      defaultPrevented: this[kDefaultPrevented],
      cancelable: this[kCancelable],
      timeStamp: this[kTimeStamp],
    };
    return `${this.constructor.name} ${inspect(obj, next)}`;
  }
}

for (const [name, val] of [
  ['NONE', NONE],
  ['CAPTURING_PHASE', CAPTURING_PHASE],
  ['AT_TARGET', AT_TARGET],
  ['BUBBLING_PHASE', BUBBLING_PHASE],
]) {
  const desc = { value: val, enumerable: true, writable: false, configurable: false };
  ObjectDefineProperty(Event, name, desc);
  ObjectDefineProperty(Event.prototype, name, desc);
}

ObjectDefineProperty(Event.prototype, SymbolToStringTag, {
  value: 'Event',
  configurable: true,
});

for (const prop of [
  'type', 'bubbles', 'cancelable', 'composed', 'defaultPrevented',
  'timeStamp', 'isTrusted', 'target', 'srcElement', 'currentTarget',
  'eventPhase', 'returnValue', 'cancelBubble', 'preventDefault',
  'stopPropagation', 'stopImmediatePropagation', 'composedPath', 'initEvent',
]) {
  ObjectDefineProperty(Event.prototype, prop, {
    enumerable: true,
    configurable: true,
  });
}

class CustomEvent extends Event {
  constructor(type, options = undefined) {
    if (arguments.length === 0) {
      throw new codes.ERR_MISSING_ARGS('type');
    }
    super(type, options);
    this[kDetail] = options?.detail ?? null;
  }

  get detail() {
    if (!isEvent(this) || !(kDetail in this)) {
      throw new codes.ERR_INVALID_THIS('CustomEvent');
    }
    return this[kDetail];
  }

  initCustomEvent(type, bubbles = false, cancelable = false, detail = null) {
    if (!isEvent(this) || !(kDetail in this)) {
      throw new codes.ERR_INVALID_THIS('CustomEvent');
    }
    if (this[kDispatch]) return;
    this.initEvent(type, bubbles, cancelable);
    this[kDetail] = detail;
  }
}

ObjectDefineProperty(CustomEvent.prototype, SymbolToStringTag, {
  value: 'CustomEvent',
  configurable: true,
});
for (const prop of ['detail', 'initCustomEvent']) {
  ObjectDefineProperty(CustomEvent.prototype, prop, {
    enumerable: true,
    configurable: true,
  });
}

function parseAddOptions(options) {
  if (typeof options === 'boolean') {
    return { capture: options, once: false, passive: false, signal: undefined };
  }
  if (options === undefined || options === null) {
    return { capture: false, once: false, passive: false, signal: undefined };
  }
  if (typeof options !== 'object') {
    throw new codes.ERR_INVALID_ARG_TYPE('options', 'object', options);
  }
  const signal = options.signal;
  if (
    signal !== undefined &&
    (signal === null ||
      typeof signal !== 'object' ||
      typeof signal.aborted !== 'boolean' ||
      typeof signal.addEventListener !== 'function')
  ) {
    throw new codes.ERR_INVALID_ARG_TYPE('options.signal', 'AbortSignal', signal);
  }
  return {
    capture: Boolean(options.capture),
    once: Boolean(options.once),
    passive: Boolean(options.passive),
    signal,
  };
}

function parseCapture(options) {
  if (typeof options === 'boolean') return options;
  if (options === undefined || options === null) return false;
  if (typeof options !== 'object') {
    throw new codes.ERR_INVALID_ARG_TYPE('options', 'object', options);
  }
  return Boolean(options.capture);
}

function validateListener(listener) {
  if (listener === null || listener === undefined) return false;
  if (typeof listener !== 'function' && typeof listener !== 'object') {
    throw new codes.ERR_INVALID_ARG_TYPE('listener', 'EventListener', listener);
  }
  return true;
}

class EventTarget {
  constructor() {
    this[kListeners] = ObjectCreate(null);
  }

  addEventListener(type, listener, options = undefined) {
    checkEventTarget(this);
    if (arguments.length < 2) {
      throw new codes.ERR_MISSING_ARGS('type', 'listener');
    }
    const eventType = `${type}`;
    if (!validateListener(listener)) return;
    const opts = parseAddOptions(options);
    if (opts.signal?.aborted) return;

    const map = this[kListeners];
    let list = map[eventType];
    if (list === undefined) {
      list = map[eventType] = [];
    } else {
      for (let i = 0; i < list.length; i++) {
        const entry = list[i];
        if (!entry.removed && entry.listener === listener && entry.capture === opts.capture) {
          return;
        }
      }
    }

    const entry = {
      listener,
      capture: opts.capture,
      once: opts.once,
      passive: opts.passive,
      removed: false,
      signalCleanup: null,
    };
    arrayPush(list, entry);

    if (opts.signal !== undefined) {
      const sig = opts.signal;
      const onAbort = () => {
        this.removeEventListener(eventType, listener, opts.capture);
      };
      sig.addEventListener('abort', onAbort, { once: true });
      entry.signalCleanup = () => {
        sig.removeEventListener('abort', onAbort);
      };
    }
  }

  removeEventListener(type, listener, options = undefined) {
    checkEventTarget(this);
    if (arguments.length < 2) {
      throw new codes.ERR_MISSING_ARGS('type', 'listener');
    }
    const eventType = `${type}`;
    if (!validateListener(listener)) return;
    const capture = parseCapture(options);

    const list = this[kListeners][eventType];
    if (list === undefined) return;
    for (let i = 0; i < list.length; i++) {
      const entry = list[i];
      if (!entry.removed && entry.listener === listener && entry.capture === capture) {
        entry.removed = true;
        arraySplice(list, i, 1);
        if (entry.signalCleanup !== null) {
          entry.signalCleanup();
          entry.signalCleanup = null;
        }
        return;
      }
    }
  }

  dispatchEvent(event) {
    checkEventTarget(this);
    if (arguments.length === 0) {
      throw new codes.ERR_MISSING_ARGS('event');
    }
    if (!isEvent(event)) {
      throw new codes.ERR_INVALID_ARG_TYPE('event', 'Event', event);
    }
    if (event[kDispatch]) {
      throw new codes.ERR_EVENT_RECURSION(event[kType]);
    }

    event[kDispatch] = true;
    event[kTarget] = this;
    event[kCurrentTarget] = this;
    event[kPhase] = AT_TARGET;

    const list = this[kListeners][event[kType]];
    if (list !== undefined && list.length > 0) {
      const snapshot = arraySlice(list);
      for (let i = 0; i < snapshot.length; i++) {
        const entry = snapshot[i];
        if (entry.removed) continue;
        if (entry.once) {
          entry.removed = true;
          const idx = list.indexOf(entry);
          if (idx !== -1) arraySplice(list, idx, 1);
          if (entry.signalCleanup !== null) {
            entry.signalCleanup();
            entry.signalCleanup = null;
          }
        }

        event[kInPassive] = entry.passive;
        try {
          if (typeof entry.listener === 'function') {
            ReflectApply(entry.listener, this, [event]);
          } else if (
            entry.listener !== null &&
            typeof entry.listener === 'object' &&
            typeof entry.listener.handleEvent === 'function'
          ) {
            ReflectApply(entry.listener.handleEvent, entry.listener, [event]);
          }
        } catch (err) {
          reportListenerError(err);
        }
        event[kInPassive] = false;

        if (event[kStopImmediate]) break;
      }
    }

    event[kDispatch] = false;
    event[kCurrentTarget] = null;
    event[kPhase] = NONE;
    event[kStopPropagation] = false;
    event[kStopImmediate] = false;

    return !event[kDefaultPrevented];
  }

  [customInspect](depth, options) {
    checkEventTarget(this);
    if (depth < 0) return `[${this.constructor.name}]`;
    const next = {
      ...options,
      depth: options.depth === null ? null : options.depth - 1,
    };
    return `${this.constructor.name} ${inspect({}, next)}`;
  }
}

ObjectDefineProperty(EventTarget.prototype, SymbolToStringTag, {
  value: 'EventTarget',
  configurable: true,
});
for (const prop of ['addEventListener', 'removeEventListener', 'dispatchEvent']) {
  ObjectDefineProperty(EventTarget.prototype, prop, {
    enumerable: true,
    configurable: true,
  });
}

function initEventTargetSlots(target) {
  target[kListeners] = ObjectCreate(null);
}

function markTrustedEvent(event) {
  event[kIsTrusted] = true;
}

module.exports = {
  Event,
  CustomEvent,
  EventTarget,
  initEventTargetSlots,
  markTrustedEvent,
};
