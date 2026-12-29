// TextEncoderStream and TextDecoderStream (`internal/webstreams/encoding`),
// from the Encoding Standard, over TextEncoder, TextDecoder and
// TransformStream.
'use strict';

const { TextDecoder, TextEncoder } = require('internal/encoding');
const { TransformStream } = require('internal/webstreams/transformstream');
const {
  codes,
  customInspect,
  defineInterface,
  inspectAs,
  invalidThis,
  uncurry,
} = require('internal/webstreams/util');
const { isAnyArrayBuffer, isArrayBufferView } = require('internal/util/types');

const Uint8ArrayCtor = Uint8Array;
const charCodeAt = uncurry(String.prototype.charCodeAt);
const slice = uncurry(String.prototype.slice);
const encode = uncurry(TextEncoder.prototype.encode);
const decode = uncurry(TextDecoder.prototype.decode);

const kState = Symbol('kState');

function stateOf(value, type) {
  if (value === null || typeof value !== 'object' || !(kState in value) ||
      value[kState].type !== type) {
    throw invalidThis(type);
  }
  return value[kState];
}

class TextEncoderStream {
  constructor() {
    const encoder = new TextEncoder();
    // A high surrogate that ended a chunk, waiting for its other half.
    let pending = '';
    const transform = new TransformStream({
      transform(chunk, controller) {
        let text = pending + `${chunk}`;
        pending = '';
        if (text.length === 0) return;
        const last = charCodeAt(text, text.length - 1);
        if (last >= 0xd800 && last <= 0xdbff) {
          pending = slice(text, text.length - 1);
          text = slice(text, 0, text.length - 1);
        }
        if (text.length > 0) controller.enqueue(encode(encoder, text));
      },
      flush(controller) {
        if (pending !== '') {
          controller.enqueue(new Uint8ArrayCtor([0xef, 0xbf, 0xbd]));
        }
      },
    });
    this[kState] = { type: 'TextEncoderStream', transform };
  }

  get encoding() {
    stateOf(this, 'TextEncoderStream');
    return 'utf-8';
  }

  get readable() {
    return stateOf(this, 'TextEncoderStream').transform.readable;
  }

  get writable() {
    return stateOf(this, 'TextEncoderStream').transform.writable;
  }

  [customInspect](depth, options) {
    stateOf(this, 'TextEncoderStream');
    return inspectAs(this, {
      encoding: this.encoding,
      readable: this.readable,
      writable: this.writable,
    }, depth, options);
  }
}
// Node gives the text streams no class string.
defineInterface(TextEncoderStream, undefined, ['encoding', 'readable', 'writable']);

class TextDecoderStream {
  constructor(encoding = 'utf-8', options = undefined) {
    const decoder = new TextDecoder(encoding, options);
    const transform = new TransformStream({
      transform(chunk, controller) {
        if (!isArrayBufferView(chunk) && !isAnyArrayBuffer(chunk)) {
          throw new codes.ERR_INVALID_ARG_TYPE(
            'input', ['ArrayBuffer', 'ArrayBufferView'], chunk);
        }
        const text = decode(decoder, chunk, { stream: true });
        if (text !== '') controller.enqueue(text);
      },
      flush(controller) {
        const text = decode(decoder);
        if (text !== '') controller.enqueue(text);
      },
    });
    this[kState] = { type: 'TextDecoderStream', transform, decoder };
  }

  get encoding() {
    return stateOf(this, 'TextDecoderStream').decoder.encoding;
  }

  get fatal() {
    return stateOf(this, 'TextDecoderStream').decoder.fatal;
  }

  get ignoreBOM() {
    return stateOf(this, 'TextDecoderStream').decoder.ignoreBOM;
  }

  get readable() {
    return stateOf(this, 'TextDecoderStream').transform.readable;
  }

  get writable() {
    return stateOf(this, 'TextDecoderStream').transform.writable;
  }

  [customInspect](depth, options) {
    stateOf(this, 'TextDecoderStream');
    return inspectAs(this, {
      encoding: this.encoding,
      fatal: this.fatal,
      ignoreBOM: this.ignoreBOM,
      readable: this.readable,
      writable: this.writable,
    }, depth, options);
  }
}
defineInterface(TextDecoderStream, undefined, ['encoding', 'fatal', 'ignoreBOM', 'readable', 'writable']);

module.exports = { TextDecoderStream, TextEncoderStream };
