// Run by make.mjs under Node, and by the test under fastenough.js, in a tree
// made from resolve-tree.json: what each case in cases.json resolves to and
// what importing it gives, one JSON line each.
import fs from 'node:fs';

const cases = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const root = import.meta.dirname;
const out = (x) => console.log(JSON.stringify(x).replaceAll(root, '<root>'));
const failure = (e) => [e.constructor.name, e.code ?? null, e.message];

for (const specifier of cases) {
  let resolved;
  try { resolved = import.meta.resolve(specifier); } catch (e) { resolved = failure(e); }
  let imported;
  try {
    const ns = await import(specifier);
    imported = ['ok', typeof ns.default === 'string' ? ns.default : null];
  } catch (e) {
    imported = failure(e);
  }
  out([specifier, resolved, imported]);
}

for (const [specifier, attributes] of [
  ['./j.json', { type: 'json' }],
  ['./a.mjs', { type: 'json' }],
  ['./j.json', { type: 'css' }],
  ['node:fs', { type: 'json' }],
  ['data:application/json,[1]', { type: 'json' }],
  ['data:application/json,[1]', undefined],
]) {
  try {
    const ns = await import(specifier, attributes && { with: attributes });
    out([specifier, attributes ?? null, ns.default]);
  } catch (e) {
    out([specifier, attributes ?? null, failure(e)]);
  }
}
