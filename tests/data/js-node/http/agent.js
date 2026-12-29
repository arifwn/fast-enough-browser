// Keep-alive and the pool, against peers.py (PORT).
'use strict';
const http = require('http');
const port = Number(process.env.PORT);

function get(path, agent) {
  return new Promise((resolve) => {
    const req = http.get({ port, path, agent }, (res) => {
      let body = '';
      res.on('data', (d) => { body += d; });
      res.on('end', () => resolve(`${body} reused=${req.reusedSocket}`));
    });
    req.on('error', (e) => resolve(
      `${e.code} ${e.message} reused=${req.reusedSocket}`));
  });
}
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const counts = (agent) => [agent.sockets, agent.freeSockets, agent.requests]
  .map((set) => Object.values(set).reduce((n, list) => n + list.length, 0))
  .concat(agent.totalSocketCount).join('/');

async function main() {
  const one = new http.Agent({ keepAlive: true });
  console.log(await get('/count', one));
  console.log(counts(one), one.getName({ port, host: 'h' }) === `h:${port}:`);
  console.log(await get('/count', one), await get('/count', one));
  one.destroy();
  await sleep(20);
  console.log(counts(one));

  // The global agent keeps the connection; the program still ends.
  console.log(await get('/count'), await get('/count'));
  console.log(http.globalAgent.keepAlive, http.globalAgent.options.timeout,
              http.globalAgent.maxFreeSockets, http.globalAgent.scheduling);

  const none = new http.Agent();
  console.log(await get('/count', none), await get('/count', none));
  console.log(await get('/count', false));

  const narrow = new http.Agent({ keepAlive: true, maxSockets: 1 });
  const all = [1, 2, 3].map(() => get('/count', narrow));
  console.log(counts(narrow));
  console.log((await Promise.all(all)).join(', '));
  narrow.destroy();

  const closing = new http.Agent({ maxSockets: 1 });
  const some = [1, 2, 3].map(() => get('/count', closing));
  console.log(counts(closing));
  console.log((await Promise.all(some)).join(', '));
  await sleep(20);
  console.log(counts(closing));

  const total = new http.Agent({ keepAlive: true, maxTotalSockets: 2 });
  const many = [1, 2, 3, 4].map(() => get('/count', total));
  console.log(counts(total));
  console.log((await Promise.all(many)).length);
  total.destroy();

  for (const scheduling of ['fifo', 'lifo']) {
    const agent = new http.Agent({ keepAlive: true, scheduling });
    await Promise.all([get('/count', agent), get('/count', agent)]);
    await sleep(20);
    console.log(scheduling, counts(agent));
    const first = await get('/count', agent);
    const second = await get('/count', agent);
    console.log(first.split(' ')[0].split('.')[0] ===
                second.split(' ')[0].split('.')[0]);
    agent.destroy();
  }

  const hinted = new http.Agent({ keepAlive: true });
  console.log(await get('/hint', hinted));
  console.log(counts(hinted));
  console.log(await get('/hint', hinted));
  hinted.destroy();

  // The server closes a connection it said it would keep.
  const stale = new http.Agent({ keepAlive: true });
  console.log(await get('/once', stale));
  await sleep(100);
  console.log(counts(stale), await get('/count', stale));
  console.log(await get('/reset-reused', stale));
  console.log(await get('/reset-reused', stale));
  stale.destroy();

  for (const options of [{ scheduling: 'x' }, { maxTotalSockets: 0 },
                         { maxTotalSockets: 'a' }]) {
    try {
      new http.Agent(options);
    } catch (error) {
      console.log(error.name, error.code, error.message);
    }
  }

  class Mine extends http.Agent {
    createConnection(options, callback) {
      console.log('createConnection', options.path, options.keepAlive);
      return super.createConnection(options, callback);
    }
  }
  const mine = new Mine({ keepAlive: true });
  console.log(await get('/count', mine));
  mine.destroy();

  const net = require('net');
  const custom = await new Promise((resolve) => {
    http.get({ port, path: '/count', createConnection: (options) => {
      console.log('own connection');
      return net.connect(options.port);
    } }, (res) => {
      res.resume();
      res.on('end', () => resolve(res.statusCode));
    });
  });
  console.log(custom);

  const secure = new http.Agent();
  secure.protocol = 'https:';
  console.log(await new Promise((resolve) => {
    http.get({ port, path: '/count', agent: secure, protocol: 'https:' },
             (res) => {
               res.resume();
               resolve(res.statusCode);
             });
  }));
}

main();
