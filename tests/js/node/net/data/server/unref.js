'use strict';
const net = require('net');
const server = net.createServer(() => {});
server.unref();
server.listen(0, () => console.log('not waited for'));
const late = net.createServer();
late.listen(0, () => {
  console.log('listening');
  late.unref();
});
process.on('exit', () => console.log('exit', server.listening, late.listening));
