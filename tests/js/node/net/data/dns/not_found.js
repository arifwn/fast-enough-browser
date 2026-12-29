'use strict';
const net = require('net');
const socket = net.connect(80, 'nothing.invalid');
socket.on('lookup', (error, address, family, host) => {
  console.log('lookup', error.code, address, family, host);
});
socket.on('error', (error) => console.log(error.message));
socket.on('close', (hadError) => {
  console.log('close', hadError);
  listen();
});
function listen() {
  const server = net.createServer();
  server.on('error', (error) => console.log(error.message, server.listening));
  server.listen(0, 'nothing.invalid');
}
