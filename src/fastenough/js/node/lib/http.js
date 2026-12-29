// require('http').
'use strict';

const agents = require('internal/http/agent');
const { ClientRequest } = require('internal/http/client');
const { IncomingMessage } = require('internal/http/incoming');
const {
  OutgoingMessage,
  validateHeaderName,
  validateHeaderValue,
} = require('internal/http/outgoing');
const common = require('internal/http/common');

const { Object } = globalThis;

function request(url, options, callback) {
  return new ClientRequest(url, options, callback);
}

function get(url, options, callback) {
  const req = request(url, options, callback);
  req.end();
  return req;
}

function isValidHeaderName(name) {
  return typeof name === 'string' && common.isToken(name);
}

function isValidHeaderValue(value) {
  return value !== undefined && !common.hasInvalidHeaderChar(value);
}

module.exports = {
  Agent: agents.Agent,
  ClientRequest,
  IncomingMessage,
  METHODS: common.methods,
  OutgoingMessage,
  STATUS_CODES: require('internal/http/status'),
  get,
  isValidHeaderName,
  isValidHeaderValue,
  request,
  validateHeaderName,
  validateHeaderValue,
};

Object.defineProperty(module.exports, 'maxHeaderSize', {
  enumerable: true,
  configurable: true,
  get: () => 16 * 1024,
});

Object.defineProperty(module.exports, 'globalAgent', {
  enumerable: true,
  configurable: true,
  get: () => agents.globalAgent,
  set: (agent) => { agents.globalAgent = agent; },
});
