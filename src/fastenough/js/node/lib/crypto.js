// Node's `crypto`, as far as js.node has it (`docs/modules/js.md`,
// "js.node: crypto"). The byte work is Python's (`bindings/crypto.py`).
'use strict';

const {
  Hash, Hmac, createHash, createHmac, getHashes, hash,
} = require('internal/crypto/hash');

module.exports = {
  createHash,
  createHmac,
  getHashes,
  hash,
  Hash,
  Hmac,
};
