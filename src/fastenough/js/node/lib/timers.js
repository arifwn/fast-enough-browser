// require('timers').
'use strict';

const timers = require('internal/timers/main');

const custom = Symbol.for('nodejs.util.promisify.custom');
for (const name of ['setTimeout', 'setImmediate']) {
  Object.defineProperty(timers[name], custom, {
    configurable: true,
    enumerable: true,
    get: () => require('timers/promises')[name],
  });
}

module.exports = { ...timers, promises: undefined };
Object.defineProperty(module.exports, 'promises', {
  configurable: true,
  enumerable: true,
  get: () => require('timers/promises'),
});
