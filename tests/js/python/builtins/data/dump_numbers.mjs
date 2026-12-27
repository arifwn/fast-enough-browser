// Writes numbers.json: what Node prints for a spread of doubles.
// node tests/js/python/builtins/data/dump_numbers.mjs > .../numbers.json
let seed = 12345n;
const next = () => (seed = (seed * 6364136223846793005n + 1442695040888963407n) % (1n << 64n));
const view = new DataView(new ArrayBuffer(8));
const values = [0, -0, 1, -1, 0.5, 1.5, 2.5, -2.5, 0.05, 0.005, 1.005, 1.45, 8.345,
  10, 100, 123.456, -123.456, 0.000001, 0.0000001, -0.0000001, 1e20, 1e21, 1.5e21,
  1e100, 1e-100, 5e-324, 1.7976931348623157e308, 2 ** 53, 2 ** 53 - 1, 4294967296,
  99.995, 9.999999, 999999.5, 0.1, 0.2, 0.3, 1 / 3, Math.PI, NaN, Infinity, -Infinity];
for (let i = 0; i < 60; i++) {
  view.setBigUint64(0, next());
  const d = view.getFloat64(0);
  if (Number.isFinite(d)) values.push(d);
  values.push(Number(next() % 1000000000n) / Number(10n ** (next() % 12n)));
}
const rows = [];
for (const x of values) {
  rows.push([Object.is(x, -0) ? "-0" : String(x),
    [0, 1, 2, 5, 20, 100].map((f) => x.toFixed(f)),
    [null, 0, 1, 4, 16, 50].map((f) => x.toExponential(f === null ? undefined : f)),
    [1, 2, 5, 17, 100].map((p) => x.toPrecision(p)),
    [2, 7, 16, 36].map((r) => x.toString(r))]);
}
console.log("[\n" + rows.map((r) => JSON.stringify(r)).join(",\n") + "\n]");
