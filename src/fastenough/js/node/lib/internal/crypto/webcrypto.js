// The Web Crypto object: `globalThis.crypto` and `require('crypto').webcrypto`
// (`internal/crypto/webcrypto`). There is no `subtle`. It does not load
// `lib/crypto.js`.
'use strict';

const { codes } = require('internal/errors');
const random = require('internal/crypto/random');

const kConstruct = Symbol('kConstruct');
let check;

class Crypto {
  #brand = true;

  constructor(key) {
    if (key !== kConstruct) throw new codes.ERR_ILLEGAL_CONSTRUCTOR();
  }

  static {
    check = (value) => {
      if (value === null || typeof value !== 'object' || !(#brand in value)) {
        throw new codes.ERR_INVALID_THIS('Crypto');
      }
    };
  }
}

// Methods as Web IDL has them: enumerable.
const methods = {
  getRandomValues(array) {
    check(this);
    return random.getRandomValues(array);
  },
  randomUUID(options = undefined) {
    check(this);
    return random.randomUUID(options);
  },
};

for (const key of ['getRandomValues', 'randomUUID']) {
  Object.defineProperty(Crypto.prototype, key, {
    configurable: true, enumerable: true, writable: true, value: methods[key],
  });
}
Object.defineProperty(Crypto.prototype, Symbol.toStringTag, {
  configurable: true, value: 'Crypto',
});

module.exports = { crypto: new Crypto(kConstruct) };
