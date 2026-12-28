// require('util').
'use strict';

const {
  inspect, formatWithOptions, stripVTControlCharacters, getStringWidth,
  colorTable,
} = require('internal/util/inspect');
const { isDeepStrictEqual } = require('internal/util/equal');
const types = require('internal/util/types');
const { codes } = require('internal/errors');
const {
  defineProperty, defineProperties, getOwnPropertyDescriptors, setPrototypeOf,
} = Object;
const { apply, construct } = Reflect;

const promisifyCustom = Symbol.for('nodejs.util.promisify.custom');

function checkFunction(value, name) {
  if (typeof value !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'function', value);
  }
}

function promisify(original) {
  checkFunction(original, 'original');
  if (original[promisifyCustom]) {
    const custom = original[promisifyCustom];
    checkFunction(custom, 'util.promisify.custom');
    return defineProperty(custom, promisifyCustom, {
      value: custom, configurable: true,
    });
  }
  function promisified(...args) {
    return new Promise((resolve, reject) => {
      args.push((error, ...values) => {
        if (error) reject(error);
        else resolve(values[0]);
      });
      apply(original, this, args);
    });
  }
  setPrototypeOf(promisified, Object.getPrototypeOf(original));
  defineProperty(promisified, promisifyCustom, {
    value: promisified, configurable: true,
  });
  return defineProperties(promisified, getOwnPropertyDescriptors(original));
}
defineProperty(promisify, 'custom', { value: promisifyCustom });

function callbackify(original) {
  checkFunction(original, 'original');
  function callbackified(...args) {
    const callback = args.pop();
    checkFunction(callback, 'last argument');
    const bound = (...values) => apply(callback, this, values);
    apply(original, this, args).then(
      (value) => queueNextTick(bound, null, value),
      (reason) => {
        if (!reason) {
          const wrapped = new Error('Promise was rejected with a falsy value');
          wrapped.code = 'ERR_FALSY_VALUE_REJECTION';
          wrapped.reason = reason;
          reason = wrapped;
        }
        queueNextTick(bound, reason);
      });
  }
  const descriptors = getOwnPropertyDescriptors(original);
  if (typeof descriptors.length.value === 'number') {
    descriptors.length.value++;
  }
  if (typeof descriptors.name.value === 'string') {
    descriptors.name.value += 'Callbackified';
  }
  setPrototypeOf(callbackified, Object.getPrototypeOf(original));
  return defineProperties(callbackified, descriptors);
}

function queueNextTick(fn, ...args) {
  require('process').nextTick(fn, ...args);
}

function inherits(constructor, superConstructor) {
  checkFunction(constructor, 'ctor');
  checkFunction(superConstructor, 'superCtor');
  if (superConstructor.prototype === undefined) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'superCtor.prototype', 'object', superConstructor.prototype);
  }
  defineProperty(constructor, 'super_', {
    value: superConstructor, writable: true, configurable: true,
  });
  setPrototypeOf(constructor.prototype, superConstructor.prototype);
}

const warned = new Set();

function deprecate(fn, message, code, options) {
  if (code !== undefined && typeof code !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE('code', 'string', code);
  }
  checkFunction(fn, 'fn');
  let called = false;
  function deprecated(...args) {
    if (!called && !(code !== undefined && warned.has(code))) {
      called = true;
      if (code !== undefined) warned.add(code);
      const process = require('process');
      if (!process.noDeprecation) {
        process.emitWarning(message, 'DeprecationWarning', code, deprecated);
      }
    }
    if (new.target) return construct(fn, args, new.target);
    return apply(fn, this, args);
  }
  if (!options || options.modifyPrototype !== false) {
    setPrototypeOf(deprecated, fn);
    if (fn.prototype) deprecated.prototype = fn.prototype;
  }
  return deprecated;
}

function format(...args) {
  return formatWithOptions(undefined, args);
}

function styleText(format, text, options) {
  const names = Array.isArray(format) ? format : [format];
  let open = '';
  let close = '';
  for (const name of names) {
    if (name === 'none') continue;
    const color = colorTable[name];
    if (color === undefined) {
      throw new codes.ERR_INVALID_ARG_VALUE('format', name);
    }
    open += `\u001b[${color[0]}m`;
    close = `\u001b[${color[1]}m${close}`;
  }
  if (typeof text !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE('text', 'string', text);
  }
  if (options?.validateStream ?? true) {
    const stream = options?.stream;
    const binding = internalBinding('stdio');
    const tty = stream === undefined
      ? binding.isTTY(1) : Boolean(stream.isTTY);
    if (!tty) return text;
  }
  return `${open}${text}${close}`;
}

module.exports = {
  format,
  formatWithOptions(options, ...args) {
    if (options === null || typeof options !== 'object') {
      throw new codes.ERR_INVALID_ARG_TYPE('inspectOptions', 'object', options);
    }
    return formatWithOptions(options, args);
  },
  inspect,
  promisify,
  callbackify,
  inherits,
  deprecate,
  isDeepStrictEqual,
  types,
  stripVTControlCharacters,
  styleText,
  isArray: Array.isArray,
  toUSVString: (text) => `${text}`.toWellFormed(),
};

for (const name of ['TextEncoder', 'TextDecoder']) {
  if (typeof globalThis[name] === 'function') {
    module.exports[name] = globalThis[name];
  }
}
