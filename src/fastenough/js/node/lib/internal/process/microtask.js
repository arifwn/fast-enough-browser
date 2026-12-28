// queueMicrotask with Node's argument check.
'use strict';

const binding = internalBinding('process');
const { codes } = require('internal/errors');

module.exports = function queueMicrotask(callback) {
  if (typeof callback !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE('callback', 'function', callback);
  }
  binding.enqueueMicrotask(callback);
};
