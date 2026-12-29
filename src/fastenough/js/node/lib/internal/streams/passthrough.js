// Node's PassThrough stream (`internal/streams/passthrough`).
'use strict';

const Transform = require('internal/streams/transform');

const { Object } = globalThis;
const { setPrototypeOf: ObjectSetPrototypeOf } = Object;

function PassThrough(options) {
  if (!(this instanceof PassThrough)) {
    return new PassThrough(options);
  }
  Transform.call(this, options);
}

ObjectSetPrototypeOf(PassThrough.prototype, Transform.prototype);
ObjectSetPrototypeOf(PassThrough, Transform);

PassThrough.prototype._transform = function (chunk, encoding, cb) {
  cb(null, chunk);
};

module.exports = PassThrough;
