// require('stream/consumers'): a whole stream as one value. Anything async
// iterable (or iterable) will do, so Web streams and Node streams both.
'use strict';

const { codes } = require('internal/errors');
const { Buffer } = require('buffer');
const { isAnyArrayBuffer, isArrayBufferView } = require('internal/util/types');

const ArrayBufferCtor = ArrayBuffer;
const Uint8ArrayCtor = Uint8Array;
const StringCtor = String;
const { parse } = JSON;

// The bytes of a chunk as a Blob part has them: a buffer's own, else the
// UTF-8 of its string.
function bytesOf(chunk, encoder) {
  if (isArrayBufferView(chunk)) {
    return new Uint8ArrayCtor(chunk.buffer, chunk.byteOffset, chunk.byteLength);
  }
  if (isAnyArrayBuffer(chunk)) return new Uint8ArrayCtor(chunk);
  return encoder.encode(StringCtor(chunk));
}

async function arrayBuffer(stream) {
  const { TextEncoder } = require('internal/encoding');
  const encoder = new TextEncoder();
  const parts = [];
  let length = 0;
  for await (const chunk of stream) {
    // A copy: the source may use its buffer again.
    const part = new Uint8ArrayCtor(bytesOf(chunk, encoder));
    parts.push(part);
    length += part.byteLength;
  }
  const result = new ArrayBufferCtor(length);
  const view = new Uint8ArrayCtor(result);
  let offset = 0;
  for (let i = 0; i < parts.length; i++) {
    view.set(parts[i], offset);
    offset += parts[i].byteLength;
  }
  return result;
}

async function blob() {
  // There is no Blob yet.
  throw new codes.ERR_NOT_SUPPORTED_YET('stream/consumers.blob');
}

async function buffer(stream) {
  return Buffer.from(await arrayBuffer(stream));
}

async function bytes(stream) {
  return new Uint8ArrayCtor(await arrayBuffer(stream));
}

async function text(stream) {
  const { TextDecoder } = require('internal/encoding');
  const decoder = new TextDecoder();
  let result = '';
  for await (const chunk of stream) {
    if (typeof chunk === 'string') {
      result += chunk;
    } else {
      if (!isArrayBufferView(chunk) && !isAnyArrayBuffer(chunk)) {
        throw new codes.ERR_INVALID_ARG_TYPE(
          'input', ['ArrayBuffer', 'ArrayBufferView'], chunk);
      }
      result += decoder.decode(chunk, { stream: true });
    }
  }
  return result + decoder.decode();
}

async function json(stream) {
  return parse(await text(stream));
}

module.exports = { arrayBuffer, blob, buffer, bytes, text, json };
