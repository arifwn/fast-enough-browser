'use strict';
const net = require('net');
const size = 8 * 1024 * 1024;
const socket = net.connect(Number(process.env.SLOW), '127.0.0.1', () => {
  const data = Buffer.alloc(size, 'x');
  console.log('write', socket.write(data, () => console.log('written')));
  console.log(socket.writableNeedDrain, socket.writableLength > 0,
              socket.bytesWritten === size);
  socket.once('drain', () => {
    console.log('drain', socket.writableLength);
    socket.end();
  });
});
socket.setEncoding('utf8');
socket.on('data', (text) => console.log('peer got', text, Number(text) === size));
socket.on('close', () => console.log('close'));
