'use strict';
const net = require('net');
const socket = net.connect({
  port: Number(process.env.HALF), allowHalfOpen: false,
});
socket.setEncoding('utf8');
socket.on('data', (text) => console.log('data', text));
socket.on('finish', () => console.log('finish', socket.readyState));
socket.on('error', (error) => console.log('error', error.code, error.message));
socket.on('end', () => {
  console.log('end', socket.writableEnded, socket.readyState);
  setTimeout(() => {
    if (socket.allowHalfOpen) {
      console.log('write', socket.write('late'));
      socket.end(' goodbye');
    }
  }, 20);
});
socket.on('close', (hadError) => {
  console.log('close', hadError);
  const report = net.connect(Number(process.env.REPORT));
  report.setEncoding('utf8');
  let text = '';
  report.on('data', (chunk) => { text += chunk; });
  report.on('end', () => console.log('peer received', JSON.stringify(text)));
});
if (!socket.allowHalfOpen) socket.write('early');
