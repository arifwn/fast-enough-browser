// The errors the `tls` binding reports, shaped as Node's
// (`internal/tls/errors`).
'use strict';

const { Object, JSON, Error } = globalThis;
const { parse } = JSON;
const { defineProperty } = Object;

// `text` is the binding's JSON of a failure.
function fromBinding(text) {
  const { code, message, library, reason, verify } = parse(text);
  const error = new Error(message);
  // Node's order: library, reason, code.
  for (const [key, value] of [
    ['library', library], ['reason', reason], ['code', code],
  ]) {
    if (value === null) continue;
    defineProperty(error, key, {
      configurable: true, enumerable: true, writable: true, value,
    });
  }
  return { error, verify };
}

// The other end went away before the handshake was over.
function disconnected(message) {
  const error = new Error(message);
  error.code = 'ECONNRESET';
  return error;
}

module.exports = { disconnected, fromBinding };
