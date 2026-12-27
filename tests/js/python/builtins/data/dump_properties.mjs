// Writes properties.json: name, length and attributes of the built-ins, from Node.
// node tests/js/python/builtins/data/dump_properties.mjs > .../properties.json
const families = {
  Boolean, "Boolean.prototype": Boolean.prototype,
  Number, "Number.prototype": Number.prototype,
  BigInt, "BigInt.prototype": BigInt.prototype,
  Math,
  String, "String.prototype": String.prototype,
  Object, "Object.prototype": Object.prototype,
  Array, "Array.prototype": Array.prototype,
  JSON,
  Date, "Date.prototype": Date.prototype,
};
// Post-ES2025 additions and what the collections step installs.
const skip = new Set([
  "Math.sumPrecise", "JSON.rawJSON", "JSON.isRawJSON", "Array.fromAsync",
  "Error.isError", "Date.prototype.toTemporalInstant",
  ...["match", "matchAll", "replace", "replaceAll", "search", "split"].map(
    (n) => `String.prototype.${n}`),
]);
const out = {};
for (const [family, object] of Object.entries(families)) {
  const rows = Object.create(null); // or "__proto__" would be lost
  for (const key of Reflect.ownKeys(object)) {
    const name = typeof key === "symbol" ? `[${key.description}]` : key;
    if (skip.has(`${family}.${name}`)) continue;
    const d = Object.getOwnPropertyDescriptor(object, key);
    const flags = (d.writable ? "w" : "") + (d.enumerable ? "e" : "") +
      (d.configurable ? "c" : "");
    const row = { flags };
    const f = d.value ?? d.get;
    if (typeof f === "function") {
      row.name = f.name;
      row.length = f.length;
    }
    if (d.get) row.accessor = true;
    rows[name] = row;
  }
  out[family] = rows;
}
console.log(JSON.stringify(out, null, 1));
