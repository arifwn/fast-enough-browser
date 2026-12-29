'use strict';
const net = require('net');
const first = net.createServer();
first.listen(0, '127.0.0.1', () => {
  const { port } = first.address();
  const second = net.createServer();
  second.on('listening', () => console.log('not here'));
  second.on('error', (error) => {
    console.log(error.message.replace(port, 'P'), error.code, error.errno,
                error.syscall, error.address, error.port === port,
                JSON.stringify(Object.keys(error)), second.listening);
    second.listen(0, () => {
      console.log('second listens after all', second.listening);
      second.close();
      first.close();
    });
  });
  second.listen(port, '127.0.0.1');
  try {
    first.listen(0);
  } catch (error) {
    console.log(error.code, error.message);
  }
});
const missing = net.createServer();
missing.on('error', (error) => {
  console.log(error.message, error.code, error.port,
              JSON.stringify(Object.keys(error)));
});
missing.listen('/nonexistent/socket');
net.createServer().close((error) => console.log(error.code, error.message));
for (const options of [{}, { port: 65536 }, { port: 'x' }, { path: 1 },
                       { fd: 'x' }]) {
  if (options.fd !== undefined) continue;
  try {
    net.createServer().listen(options);
  } catch (error) {
    console.log(error.code, error.message);
  }
}
try {
  net.createServer(1);
} catch (error) {
  console.log(error.code, error.message);
}
