// The js.node milestone (ADR 0042): minimist through require(), on fixed
// argument lists and on process.argv.
'use strict';
const minimist = require('minimist');

const cases = [
  ['-x', '3', '-y', '4', '-n5', '-abc', '--beep=boop', 'foo', 'bar', 'baz'],
  ['--no-color', '--flag', '--num', '-12', '--', '--not-an-option'],
  ['-v', '-v', '--name', 'a', '--name', 'b', 'positional'],
  ['--a.b.c', 'deep', '--x', '0x10', '-T', 'true'],
];
for (const args of cases) {
  console.log(JSON.stringify(minimist(args)));
}
console.log(JSON.stringify(minimist(['--port', '80', '-h', 'host', '-q'], {
  string: ['port'], boolean: ['q'], alias: { h: 'host' }, default: { verbose: false },
})));
console.log(JSON.stringify(minimist(['--x', 'y', '--', 'z'], { '--': true })));
console.log(JSON.stringify(minimist(process.argv.slice(2))));
