// Timeout and Immediate, and setTimeout and the others
// (`internal/timers/main`). The loop keeps the queue and calls the runners.
'use strict';

const binding = internalBinding('timers');
const { codes } = require('internal/errors');
const { apply } = Reflect;
// Taken now: the program may replace them later.
const uncurry = Function.prototype.bind.bind(Function.prototype.call);
const { Map, Number, Symbol } = globalThis;
const mapGet = uncurry(Map.prototype.get);
const mapSet = uncurry(Map.prototype.set);
const mapDelete = uncurry(Map.prototype.delete);
const { isNaN } = Number;

const kTimeoutMax = 2 ** 31 - 1;
let lastId = 1;
// Timers by the number that `+timer` gives, while they may still run.
const byId = new Map();

function checkCallback(callback) {
  if (typeof callback !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE('callback', 'function', callback);
  }
}

function warn(message, name) {
  require('process').emitWarning(
    `${message}\nTimeout duration was set to 1.`, name);
}

function duration(after) {
  const given = after;
  after *= 1;
  if (after >= 1 && after <= kTimeoutMax) return after;
  if (after > kTimeoutMax) {
    warn(`${after} does not fit into a 32-bit signed integer.`,
         'TimeoutOverflowWarning');
  } else if (after < 0) {
    warn(`${after} is a negative number.`, 'TimeoutNegativeWarning');
  } else if (isNaN(after) && given !== undefined) {
    warn(`${after} is not a number.`, 'TimeoutNaNWarning');
  }
  return 1;
}

class Timeout {
  constructor(callback, after, args, repeat) {
    this._idleTimeout = duration(after);
    this._onTimeout = callback;
    this._timerArgs = args;
    this._repeat = repeat ? this._idleTimeout : null;
    this._destroyed = false;
    this._ref = true;
    this._id = ++lastId;
    mapSet(byId, this._id, this);
    binding.arm(this, this._idleTimeout, true);
  }

  ref() {
    this._ref = true;
    binding.setRef(this, true);
    return this;
  }

  unref() {
    this._ref = false;
    binding.setRef(this, false);
    return this;
  }

  hasRef() {
    return this._ref;
  }

  refresh() {
    if (!this._destroyed) {
      binding.disarm(this);
      binding.arm(this, this._idleTimeout, this._ref);
    }
    return this;
  }

  close() {
    clearTimeout(this);
    return this;
  }

  [Symbol.toPrimitive]() {
    return this._id;
  }

  [Symbol.dispose ?? Symbol.for('nodejs.dispose')]() {
    clearTimeout(this);
  }
}

class Immediate {
  constructor(callback, args) {
    this._onImmediate = callback;
    this._argv = args;
    this._destroyed = false;
    this._ref = true;
    binding.addImmediate(this, true);
  }

  ref() {
    this._ref = true;
    binding.setRef(this, true);
    return this;
  }

  unref() {
    this._ref = false;
    binding.setRef(this, false);
    return this;
  }

  hasRef() {
    return this._ref;
  }
}

function destroy(timer) {
  timer._destroyed = true;
  mapDelete(byId, timer._id);
}

function runTimer(timer) {
  if (timer._destroyed) return;
  // An interval counts from when its callback starts, as Node's does.
  const start = binding.now();
  try {
    apply(timer._onTimeout, timer, timer._timerArgs);
  } finally {
    if (timer._repeat !== null && !timer._destroyed) {
      binding.disarm(timer);
      const left = start + timer._repeat - binding.now();
      binding.arm(timer, left > 0 ? left : 0, timer._ref);
    } else if (!timer._destroyed) {
      // Kept for `refresh`, but it can no longer be cleared by number.
      mapDelete(byId, timer._id);
    }
  }
}

function runImmediate(immediate) {
  if (immediate._destroyed) return;
  immediate._destroyed = true;
  apply(immediate._onImmediate, immediate, immediate._argv);
}

binding.setRunners(runTimer, runImmediate);

function setTimeout(callback, after, ...args) {
  checkCallback(callback);
  return new Timeout(callback, after, args, false);
}

function setInterval(callback, after, ...args) {
  checkCallback(callback);
  return new Timeout(callback, after, args, true);
}

function setImmediate(callback, ...args) {
  checkCallback(callback);
  return new Immediate(callback, args);
}

function clearTimeout(timer) {
  if (typeof timer === 'number' || typeof timer === 'string') {
    timer = mapGet(byId, Number(timer));
  }
  if (timer instanceof Timeout && !timer._destroyed) {
    destroy(timer);
    binding.disarm(timer);
  }
}

function clearInterval(timer) {
  clearTimeout(timer);
}

function clearImmediate(immediate) {
  if (immediate instanceof Immediate && !immediate._destroyed) {
    immediate._destroyed = true;
    binding.removeImmediate(immediate);
  }
}

module.exports = {
  setTimeout, setInterval, setImmediate,
  clearTimeout, clearInterval, clearImmediate,
};
