// require('http').
'use strict';

const { IncomingMessage } = require('internal/http/incoming');
const { methods } = require('internal/http/common');

module.exports = {
  IncomingMessage,
  METHODS: methods,
};
