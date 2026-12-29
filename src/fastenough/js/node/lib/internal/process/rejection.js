// The error Node makes of a rejection reason that is not an error.
'use strict';

const { apply } = Reflect;
const toTag = Object.prototype.toString;
const { defineProperty } = Object;
// `Error` and `String` come from the loop, taken before the program ran:
// this module loads only when a rejection is not handled, by which time the
// program may have replaced the globals.

function reasonText(reason, String) {
  switch (typeof reason) {
    case 'symbol':
      return String(reason);
    case 'object':
      if (reason === null) return 'null';
      break;
    case 'function':
      break;
    default:
      return `${reason}`;
  }
  try {
    if (typeof reason === 'function') return String(reason);
    if (reason.toString === toTag) {
      const name = reason.constructor?.name;
      if (typeof name === 'string' && name !== '') return `#<${name}>`;
    }
    return apply(toTag, reason, []);
  } catch {
    return '[object Object]';
  }
}

module.exports = (reason, Error, String) => {
  const error = new Error(
    'This error originated either by throwing inside of an async function ' +
    'without a catch block, or by rejecting a promise which was not handled ' +
    'with .catch(). The promise rejected with the reason ' +
    `"${reasonText(reason, String)}".`);
  defineProperty(error, 'name', {
    value: 'UnhandledPromiseRejection', writable: true, configurable: true,
  });
  error.code = 'ERR_UNHANDLED_REJECTION';
  error.stack = `${error.name}: ${error.message}`;
  return error;
};
