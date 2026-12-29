// require('dns'): names looked up as the system does it (`getaddrinfo`).
// The `resolve*` functions would need a DNS client and are refused.
'use strict';

const shared = require('internal/net/dns');

const { Object, Symbol } = globalThis;
const custom = Symbol.for('nodejs.util.promisify.custom');

Object.defineProperty(shared.lookup, custom, {
  configurable: true, value: shared.lookupPromise,
});
Object.defineProperty(shared.lookupService, custom, {
  configurable: true, value: shared.lookupServicePromise,
});

module.exports = {
  lookup: shared.lookup,
  lookupService: shared.lookupService,
  getDefaultResultOrder: shared.getDefaultResultOrder,
  setDefaultResultOrder: shared.setDefaultResultOrder,
  ADDRCONFIG: shared.ADDRCONFIG,
  ALL: shared.ALL,
  V4MAPPED: shared.V4MAPPED,
  ...shared.errorCodes,
};
shared.addUnsupported(module.exports, 'dns.');
Object.defineProperty(module.exports, 'promises', {
  configurable: true,
  enumerable: true,
  get: () => require('dns/promises'),
});
