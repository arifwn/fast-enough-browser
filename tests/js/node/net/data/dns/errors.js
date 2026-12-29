'use strict';
const dns = require('dns');
dns.lookup('nothing.invalid', (error, ...rest) => {
  console.log(error.message, error.code, error.errno, error.syscall,
              error.hostname, JSON.stringify(Object.keys(error)), rest.length);
});
const calls = [
  () => dns.lookup(1, () => {}),
  () => dns.lookup('localhost'),
  () => dns.lookup('localhost', 5, () => {}),
  () => dns.lookup('localhost', 'x', () => {}),
  () => dns.lookup('localhost', { family: 'x' }, () => {}),
  () => dns.lookup('localhost', { all: 1 }, () => {}),
  () => dns.lookup('localhost', { hints: 1 }, () => {}),
  () => dns.lookup('localhost', { order: 'x' }, () => {}),
  () => dns.lookup('', () => {}),
  () => dns.lookup(undefined, () => {}),
  () => dns.lookup(null, {}, () => {}),
  () => dns.setDefaultResultOrder('x'),
  () => dns.lookupService('x', 1, () => {}),
  () => dns.lookupService('127.0.0.1', 70000, () => {}),
  () => dns.lookupService('127.0.0.1'),
  () => dns.promises.lookup(1),
];
for (const call of calls) {
  try {
    call();
  } catch (error) {
    console.log(error.name, error.code, error.message);
  }
}
