'use strict';
const dns = require('dns');
const promises = require('dns/promises');
const util = require('util');
(async () => {
  console.log(dns.promises === promises);
  console.log(JSON.stringify(await promises.lookup('localhost')));
  console.log(JSON.stringify(
    await promises.lookup('localhost', { all: true })));
  console.log(JSON.stringify(await promises.lookupService('127.0.0.1', 22)));
  console.log(JSON.stringify(await util.promisify(dns.lookup)('localhost')));
  console.log(JSON.stringify(
    await util.promisify(dns.lookupService)('127.0.0.1', 80)));
  try {
    await promises.lookup('nothing.invalid');
  } catch (error) {
    console.log(error.message, error.code);
  }
  await new Promise((done) => {
    dns.lookupService('127.0.0.1', 22, (...values) => {
      console.log(JSON.stringify(values));
      done();
    });
  });
  console.log(dns.getDefaultResultOrder());
  dns.setDefaultResultOrder('ipv6first');
  console.log(promises.getDefaultResultOrder(),
              JSON.stringify(await promises.lookup('localhost', { all: true })));
})();
console.log(dns.ADDRCONFIG, dns.V4MAPPED, dns.ALL, dns.NOTFOUND, dns.TIMEOUT);
