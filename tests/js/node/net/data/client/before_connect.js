'use strict';
const net = require('net');
const socket = new net.Socket();
socket.setEncoding('utf8');
let text = '';
socket.on('data', (chunk) => { text += chunk; });
socket.on('end', () => console.log(text, socket.bytesRead, socket.bytesWritten));
socket.cork();
socket.connect(Number(process.env.ECHO), '127.0.0.1');
socket.write('one ');
socket.write('two ', 'latin1', () => console.log('two written'));
socket.uncork();
console.log(socket.writableLength, socket.bytesWritten);
socket.end('three', () => console.log('end callback'));
socket.on('close', () => {
  socket.write('four', (error) => console.log(error.code, error.message));
  socket.on('error', (error) => console.log('error', error.code));
});
