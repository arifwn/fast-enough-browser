'use strict';
const net = require('net');
const socket = net.connect(Number(process.env.ECHO), '127.0.0.1', () => {
  socket.write('a', () => console.log('written'));
  socket.destroy(new Error('mine'));
  console.log(socket.destroyed, socket.readyState);
});
socket.on('error', (error) => console.log('error', error.message));
socket.on('close', (hadError) => console.log('close', hadError));
