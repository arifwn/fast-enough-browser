// require('dns/promises').
'use strict';

const shared = require('internal/net/dns');

module.exports = {
  lookup: shared.lookupPromise,
  lookupService: shared.lookupServicePromise,
  getDefaultResultOrder: shared.getDefaultResultOrder,
  setDefaultResultOrder: shared.setDefaultResultOrder,
  ...shared.errorCodes,
};
shared.addUnsupported(module.exports, 'dns.promises.');
