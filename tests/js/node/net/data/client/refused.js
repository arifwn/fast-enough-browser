'use strict';
const net = require('net');
const socket = net.connect(1, '127.0.0.1');
socket.on('connect', () => console.log('not here'));
socket.on('error', (error) => {
  console.log(error.message, error.errno, error.code, error.syscall,
              error.address, error.port, JSON.stringify(Object.keys(error)));
  console.log(socket.destroyed, socket.connecting, socket.readyState);
});
socket.on('close', (hadError) => console.log('close', hadError));
socket.write('queued', (error) => console.log('write', error && error.code));
const pipe = net.connect('/nonexistent/socket');
pipe.on('error', (error) => {
  console.log(error.message, error.errno, JSON.stringify(Object.keys(error)));
});
