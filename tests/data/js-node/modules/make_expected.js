// Writes resolve_expected.json: what Node's require.resolve gives for every
// request of resolve_cases.json, each case in its own temporary tree.
// Run with Node: `node tests/data/js-node/modules/make_expected.js`.
'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');
const { createRequire } = require('module');

const cases = JSON.parse(
  fs.readFileSync(path.join(__dirname, 'resolve_cases.json'), 'utf8'));
const expected = {};

for (const [name, { tree, requests }] of Object.entries(cases)) {
  const root = fs.realpathSync(
    fs.mkdtempSync(path.join(os.tmpdir(), 'resolve-')));
  for (const [file, content] of Object.entries(tree)) {
    const full = path.join(root, file);
    fs.mkdirSync(path.dirname(full), { recursive: true });
    if (typeof content === 'string') fs.writeFileSync(full, content);
    else fs.symlinkSync(content.symlink, full);
  }
  // Paths under the tree are written `<root>/...`.
  const shorten = (text) => text.split(root).join('<root>');
  expected[name] = requests.map(([from, request]) => {
    try {
      const resolve = createRequire(path.join(root, from)).resolve;
      return { from, request, result: shorten(resolve(request)) };
    } catch (error) {
      return {
        from,
        request,
        code: error.code,
        name: error.name,
        message: shorten(error.message.split('\nRequire stack:')[0]),
        stack: error.requireStack !== undefined,
        ...(error.path === undefined ? {} : { path: shorten(error.path) }),
        ...(error.requestPath === undefined
          ? {} : { requestPath: shorten(error.requestPath) }),
      };
    }
  });
  fs.rmSync(root, { recursive: true });
}

fs.writeFileSync(path.join(__dirname, 'resolve_expected.json'),
                 `${JSON.stringify(expected, null, 1)}\n`);
