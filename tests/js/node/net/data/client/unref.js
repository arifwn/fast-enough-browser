'use strict';
const net = require('net');
const early = net.connect(Number(process.env.SILENT), '127.0.0.1');
early.unref();
early.on('connect', () => {
  // A pending connection keeps the process alive; the open socket does not.
  console.log('connected');
  const paused = net.connect(Number(process.env.SILENT), '127.0.0.1', () => {
    console.log('second');
    paused.pause();
  });
});
early.on('close', () => console.log('not here'));
process.on('exit', () => console.log('exit', early.destroyed));
