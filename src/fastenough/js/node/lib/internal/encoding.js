// WHATWG TextEncoder and TextDecoder (`internal/encoding`).
'use strict';

const binding = internalBinding('encoding');
const { codes } = require('internal/errors');
const { inspect } = require('internal/util/inspect');
const { isAnyArrayBuffer, isArrayBufferView, isUint8Array } = require(
  'internal/util/types'
);

const {
  defineProperty: ObjectDefineProperty,
  getOwnPropertyDescriptor: ObjectGetOwnPropertyDescriptor,
} = Object;
const uncurry = Function.prototype.bind.bind(Function.prototype.call);
const strTrim = uncurry(String.prototype.trim);
const strToLowerCase = uncurry(String.prototype.toLowerCase);
const arrayIncludes = uncurry(Array.prototype.includes);
const Uint8ArrayCtor = Uint8Array;
const customInspect = Symbol.for('nodejs.util.inspect.custom');
const toStringTag = Symbol.toStringTag;

const kEncoderBrand = Symbol('kTextEncoder');
const kEncoding = Symbol('kEncoding');
const kFatal = Symbol('kFatal');
const kIgnoreBOM = Symbol('kIgnoreBOM');
const kStreamFn = Symbol('kStreamFn');

const replacementLabels = [
  'replacement', 'csiso2022kr', 'hz-gb-2312', 'iso-2022-cn',
  'iso-2022-cn-ext', 'iso-2022-kr',
];

function checkOptions(options, name = 'options') {
  if (options === undefined || options === null) return {};
  if (typeof options !== 'object') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'object', options);
  }
  return options;
}

class TextEncoder {
  constructor() {
    this[kEncoderBrand] = true;
  }

  get encoding() {
    if (!this || !this[kEncoderBrand]) {
      throw new TypeError('Receiver must be an instance of class TextEncoder');
    }
    return 'utf-8';
  }

  encode(input = '') {
    if (!this || !this[kEncoderBrand]) {
      throw new TypeError('Receiver must be an instance of class TextEncoder');
    }
    const text = `${input}`;
    if (text.length === 0) return new Uint8ArrayCtor(0);
    return new Uint8ArrayCtor(binding.encodeUtf8(text));
  }

  encodeInto(src, dest) {
    if (!this || !this[kEncoderBrand]) {
      throw new TypeError('Receiver must be an instance of class TextEncoder');
    }
    if (typeof src !== 'string') {
      throw new codes.ERR_INVALID_ARG_TYPE('src', 'string', src);
    }
    if (!isUint8Array(dest)) {
      throw new codes.ERR_INVALID_ARG_TYPE('dest', 'Uint8Array', dest);
    }
    return binding.encodeInto(src, dest);
  }

  [customInspect](depth, options) {
    if (!this || !this[kEncoderBrand]) {
      throw new codes.ERR_INVALID_THIS('TextEncoder');
    }
    if (depth < 0) return '[TextEncoder]';
    const next = {
      ...options,
      depth: options.depth === null ? null : options.depth - 1,
    };
    return `TextEncoder ${inspect({ encoding: 'utf-8' }, next)}`;
  }
}

ObjectDefineProperty(TextEncoder.prototype, toStringTag, {
  value: 'TextEncoder',
  configurable: true,
});
ObjectDefineProperty(
  ObjectGetOwnPropertyDescriptor(TextEncoder.prototype, 'encoding').get,
  'name',
  { value: 'get encoding', configurable: true }
);
ObjectDefineProperty(TextEncoder.prototype, 'encoding', {
  enumerable: true,
  configurable: true,
});

class TextDecoder {
  constructor(encoding = 'utf-8', options = undefined) {
    const label = `${encoding}`;
    const opts = checkOptions(options);
    const resolved = binding.resolveEncoding(label);
    if (resolved === undefined) {
      const lowered = strToLowerCase(strTrim(label));
      if (arrayIncludes(replacementLabels, lowered)) {
        throw new codes.ERR_ENCODING_NOT_SUPPORTED('replacement');
      }
      throw new codes.ERR_ENCODING_NOT_SUPPORTED(label);
    }
    this[kEncoding] = resolved;
    this[kFatal] = Boolean(opts.fatal);
    this[kIgnoreBOM] = Boolean(opts.ignoreBOM);
    this[kStreamFn] = null;
  }

  get encoding() {
    if (!this || typeof this[kEncoding] !== 'string') {
      throw new codes.ERR_INVALID_THIS('TextDecoder');
    }
    return this[kEncoding];
  }

  get fatal() {
    if (!this || typeof this[kEncoding] !== 'string') {
      throw new codes.ERR_INVALID_THIS('TextDecoder');
    }
    return this[kFatal];
  }

  get ignoreBOM() {
    if (!this || typeof this[kEncoding] !== 'string') {
      throw new codes.ERR_INVALID_THIS('TextDecoder');
    }
    return this[kIgnoreBOM];
  }

  decode(input = undefined, options = undefined) {
    if (!this || typeof this[kEncoding] !== 'string') {
      throw new codes.ERR_INVALID_THIS('TextDecoder');
    }
    const opts = checkOptions(options);
    const stream = Boolean(opts.stream);
    let bytes = null;
    if (input !== undefined) {
      if (!isAnyArrayBuffer(input) && !isArrayBufferView(input)) {
        throw new codes.ERR_INVALID_ARG_TYPE(
          'input',
          ['SharedArrayBuffer', 'ArrayBuffer', 'ArrayBufferView'],
          input
        );
      }
      bytes = input;
    }

    let result;
    if (this[kStreamFn] === null && !stream) {
      result = binding.decode(
        this[kEncoding], bytes, this[kFatal], this[kIgnoreBOM]
      );
    } else {
      if (this[kStreamFn] === null) {
        this[kStreamFn] = binding.createDecoder(
          this[kEncoding], this[kFatal], this[kIgnoreBOM]
        );
      }
      result = this[kStreamFn](bytes, stream);
      if (!stream || result === null) {
        this[kStreamFn] = null;
      }
    }
    if (result === null) {
      throw new codes.ERR_ENCODING_INVALID_ENCODED_DATA(this[kEncoding]);
    }
    return result;
  }

  [customInspect](depth, options) {
    if (!this || typeof this[kEncoding] !== 'string') {
      throw new codes.ERR_INVALID_THIS('TextDecoder');
    }
    if (depth < 0) return '[TextDecoder]';
    const next = {
      ...options,
      depth: options.depth === null ? null : options.depth - 1,
    };
    return `TextDecoder ${inspect({
      encoding: this[kEncoding],
      fatal: this[kFatal],
      ignoreBOM: this[kIgnoreBOM],
    }, next)}`;
  }
}

ObjectDefineProperty(TextDecoder.prototype, toStringTag, {
  value: 'TextDecoder',
  configurable: true,
});
for (const prop of ['encoding', 'fatal', 'ignoreBOM']) {
  ObjectDefineProperty(TextDecoder.prototype, prop, {
    enumerable: true,
    configurable: true,
  });
}

module.exports = { TextEncoder, TextDecoder };
