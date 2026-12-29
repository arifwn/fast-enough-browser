// Argument checks several built-ins share, as Node's internal/validators.
'use strict';

const { codes } = require('internal/errors');

// Node duck-types a signal: any object with an `aborted` property will do,
// so a signal from another realm or library is accepted.
function validateAbortSignal(signal, name) {
  if (signal !== undefined &&
      (signal === null || typeof signal !== 'object' || !('aborted' in signal))) {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'AbortSignal', signal);
  }
}

module.exports = { validateAbortSignal };
