// Generates wave4_review.json: node tests/js/node/runtime/data/wave4_review.mjs
// Each case runs `node -e CODE`; the table keeps its status, stdout and stderr.
import { spawnSync } from 'child_process';
import { writeFileSync } from 'fs';

const cases = [
  'Error.prepareStackTrace = (e, s) => s.length; console.log([typeof new Error("y").stack])',
  'Error.prepareStackTrace = () => 42; throw new Error("x")',
  'Error.prepareStackTrace = () => [1, { a: [2] }]; console.log({ e: new Error("n") })',
  'Error.prepareStackTrace = () => { throw new Error("inner") }; throw new Error("outer")',
  'Error.prepareStackTrace = () => { throw new Error("inner") }; try { new Error("o").stack } catch (e) { console.log("caught", e.message) }',
  'const e = new Error("x"); Object.defineProperty(e, "stack", { get() { throw 1 } }); throw e',
  'Error.prepareStackTrace = (e, s) => s[0]; const p = Object.getPrototypeOf(new Error("x").stack); console.log(p.constructor.prototype === p, p.constructor.length, require("util").inspect(new Error("y").stack)); try { new p.constructor() } catch (e) { console.log(e.name, e.message) }',
  'const r = []; for (const s of ["*", "a", "abcde", "a=b=", "ab==", "ab=", "  YQ== ", "YQ", "YQ===", "=", "Y Q = =", "_-"]) try { r.push(atob(s)) } catch (e) { r.push([e.name, e.code, e.message]) } console.log(JSON.stringify(r))',
  'const r = []; const q = new QuotaExceededError("m", { quota: 5, requested: 9 }); r.push([Object.getPrototypeOf(QuotaExceededError) === DOMException, q.name, q.code, q.quota, q.requested, Object.prototype.toString.call(q), String(q)]); for (const o of [{ quota: -1 }, { quota: NaN }, { quota: 9, requested: 5 }, { quota: Infinity }, { quota: "3" }, { quota: 2, requested: 2 }]) try { const e = new QuotaExceededError("m", o); r.push([e.quota, e.requested]) } catch (e) { r.push([e.name, e.message]) } try { crypto.getRandomValues(new Uint8Array(70000)) } catch (e) { r.push([e.constructor.name, e.code, e instanceof DOMException]) } console.log(JSON.stringify(r))',
  'console.log(global === globalThis, JSON.stringify(Object.getOwnPropertyDescriptor(globalThis, "global"), (k, v) => k === "value" ? "G" : v))',
];
const table = cases.map((code) => {
  const r = spawnSync(process.execPath, ['-e', code], { encoding: 'utf8' });
  return { code, status: r.status, stdout: r.stdout, stderr: r.stderr };
});
writeFileSync(new URL('./wave4_review.json', import.meta.url), JSON.stringify(table, null, 1) + '\n');
