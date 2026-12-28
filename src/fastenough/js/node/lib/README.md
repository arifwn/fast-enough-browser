Node's built-in modules, written in JS for `fastenough.js.node`. Each file
is a CommonJS body with the parameters `(exports, require, module,
internalBinding)`: `path.js` is `require('path')`, `internal/*.js` the
internal modules that programs cannot reach. They are our own code, written
from Node's documentation and its observed behaviour (Node 26.15.0), not
copied from Node's `lib/`. See `../runtime.py`.
