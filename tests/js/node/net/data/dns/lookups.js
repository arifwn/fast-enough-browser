'use strict';
const dns = require('dns');
const show = (label) => (...values) => {
  console.log(label, JSON.stringify(values));
};
const steps = [
  (done) => dns.lookup('localhost', done),
  (done) => dns.lookup('localhost', 4, done),
  (done) => dns.lookup('localhost', 6, done),
  (done) => dns.lookup('localhost', { family: 'IPv4' }, done),
  (done) => dns.lookup('localhost', { family: 'IPv6' }, done),
  (done) => dns.lookup('localhost', { family: 0, all: true }, done),
  (done) => dns.lookup('localhost', { all: true, order: 'ipv4first' }, done),
  (done) => dns.lookup('localhost', { all: true, order: 'ipv6first' }, done),
  (done) => dns.lookup('localhost', { all: true, verbatim: false }, done),
  (done) => dns.lookup('localhost', { hints: dns.ADDRCONFIG }, done),
  (done) => dns.lookup('localhost',
                       { family: 6, hints: dns.V4MAPPED | dns.ALL }, done),
  (done) => dns.lookup('127.0.0.1', done),
  (done) => dns.lookup('::1', { family: 4 }, done),
  (done) => dns.lookup('fe80::1', { all: true }, done),
];
function next(i) {
  if (i === steps.length) return;
  let returned = false;
  steps[i]((...values) => {
    show(i)(...values, returned);
    next(i + 1);
  });
  returned = true;
}
next(0);
