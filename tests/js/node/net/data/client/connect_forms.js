'use strict';
const net = require('net');
const port = Number(process.env.ECHO);
const forms = [
  () => net.connect(port),
  () => net.createConnection({ port, host: '127.0.0.1' }),
  () => new net.Socket().connect(String(port), '127.0.0.1'),
  () => new net.Socket().connect({ port, family: 4, localAddress: '127.0.0.1' }),
  () => net.connect({ port, timeout: 5000 }),
  () => net.connect(process.env.UNIX),
  () => net.connect({ path: process.env.UNIX }),
];
function next(i) {
  if (i === forms.length) return;
  const socket = forms[i]();
  socket.setEncoding('utf8');
  let text = '';
  socket.on('data', (chunk) => {
    text += chunk;
    if (text === `form ${i}`) socket.end();
  });
  socket.on('close', () => {
    console.log(i, text, socket.timeout);
    next(i + 1);
  });
  socket.write(`form ${i}`);
}
next(0);
