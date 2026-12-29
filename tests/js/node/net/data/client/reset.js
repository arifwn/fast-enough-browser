'use strict';
const net = require('net');
const socket = net.connect(Number(process.env.RESET), '127.0.0.1', () => {
  socket.write('x');
});
socket.on('data', () => console.log('data'));
socket.on('end', () => console.log('end'));
socket.on('error', (error) => {
  console.log('error', error.message, error.code, error.syscall);
});
socket.on('close', (hadError) => console.log('close', hadError));
