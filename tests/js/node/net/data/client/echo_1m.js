'use strict';
const net = require('net');
const data = Buffer.alloc(1024 * 1024);
for (let i = 0; i < data.length; i += 4096) data.writeUInt32LE(i, i);
const chunks = [];
const socket = net.connect(Number(process.env.ECHO), '127.0.0.1', () => {
  console.log('callback', socket.connecting, socket.pending, socket.readyState);
  console.log(socket.remoteAddress, socket.remoteFamily, socket.localAddress,
              socket.localFamily, typeof socket.localPort,
              socket.remotePort === Number(process.env.ECHO));
  console.log(JSON.stringify(Object.keys(socket.address())));
});
console.log(socket.connecting, socket.pending, socket.readyState,
            socket.remoteAddress, JSON.stringify(socket.address()));
socket.on('connect', () => console.log('connect'));
socket.on('ready', () => console.log('ready'));
socket.on('data', (chunk) => chunks.push(chunk));
socket.on('end', () => console.log('end', Buffer.concat(chunks).equals(data)));
socket.on('finish', () => console.log('finish'));
socket.on('close', (hadError) => {
  console.log('close', hadError, socket.bytesRead, socket.bytesWritten,
              socket.readyState, socket.destroyed, socket.pending,
              socket.remoteAddress);
});
socket.end(data);
console.log(socket.bytesWritten, socket.readyState);
