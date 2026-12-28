// Writes compiled_sources.json: one ES module as Babel, TypeScript, esbuild
// and terser turn it into CommonJS. Run where @babel/core,
// @babel/plugin-transform-modules-commonjs, typescript, esbuild and terser are
// installed: node make_compiled_sources.js > compiled_sources.json
'use strict';

const babel = require('@babel/core');
const ts = require('typescript');
const terser = require('terser');

const source = `export * from './dep';
export { a, b as c } from './third';
export const x = 1, y = 2;
export function f() { return x / y; }
export default class K {}
`;

(async () => {
  const out = {};
  out.babel = babel.transformSync(source, {
    babelrc: false,
    configFile: false,
    plugins: ['@babel/plugin-transform-modules-commonjs'],
  }).code;
  out.typescript = ts.transpileModule(source, {
    compilerOptions: { module: 1, target: 2, esModuleInterop: true },
  }).outputText;
  out['typescript-tslib'] = ts.transpileModule(source, {
    compilerOptions: { module: 1, target: 9, importHelpers: true },
  }).outputText;
  out.esbuild = require('esbuild').transformSync(source, { format: 'cjs' }).code;
  out['babel-minified'] = (await terser.minify(out.babel)).code;
  out['typescript-minified'] = (await terser.minify(out.typescript)).code;
  process.stdout.write(`${JSON.stringify(out, null, 1)}\n`);
})();
