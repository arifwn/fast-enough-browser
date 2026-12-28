// require('sys'), Node's old name for util.
'use strict';

require('process').emitWarning(
  'sys is deprecated. Use `node:util` instead.', 'DeprecationWarning',
  'DEP0025');

module.exports = require('util');
