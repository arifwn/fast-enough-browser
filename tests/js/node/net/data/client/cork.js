'use strict';
const net = require('net');
const socket = net.connect(Number(process.env.ECHO), '127.0.0.1', () => {
  const { _write, _writev } = socket;
  socket._write = function(...args) {
    console.log('write');
    return _write.apply(this, args);
  };
  socket._writev = function(chunks, callback) {
    console.log('writev', chunks.length);
    return _writev.call(this, chunks, callback);
  };
  socket.cork();
  socket.write('a');
  socket.write(Buffer.from('b'));
  socket.write('63', 'hex');
  socket.uncork();
  socket.end();
});
socket.setEncoding('utf8');
let text = '';
socket.on('data', (chunk) => { text += chunk; });
socket.on('end', () => console.log(text));
