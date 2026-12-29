const {
  WritableStream, TransformStream, CountQueuingStrategy,
  WritableStreamDefaultWriter,
} = require('stream/web');
const { inspect } = require('util');

const tick = () => new Promise((resolve) => setImmediate(resolve));

cases.backpressure = async (log) => {
  const releases = [];
  const stream = new WritableStream({
    write(chunk) {
      log('write', chunk);
      return new Promise((resolve) => releases.push(resolve));
    },
  }, new CountQueuingStrategy({ highWaterMark: 2 }));
  const writer = stream.getWriter();
  log(writer.desiredSize);
  const writes = [];
  for (const chunk of [1, 2, 3]) {
    writes.push(writer.write(chunk).then(() => log('written', chunk)));
    log(writer.desiredSize);
  }
  let ready = false;
  writer.ready.then(() => { ready = true; log('ready', writer.desiredSize); });
  await tick();
  log(ready);
  while (releases.length > 0) {
    releases.shift()();
    await tick();
  }
  await Promise.all(writes);
};

cases.abort = async (log) => {
  let release;
  const stream = new WritableStream({
    start(c) {
      c.signal.addEventListener('abort', () => log('signal', c.signal.reason.message));
    },
    write() { return new Promise((resolve) => { release = resolve; }); },
    abort(reason) { log('sink abort', reason.message); },
  });
  const writer = stream.getWriter();
  const first = writer.write(1);
  const second = writer.write(2);
  await tick();
  const aborted = writer.abort(new Error('stop'));
  log(writer.desiredSize);
  log(await rejected(writer.ready));
  release();
  log(await rejected(first));
  log(await rejected(second));
  log(await aborted);
  log(await rejected(writer.closed));
  log(await rejected(writer.write(3)));
  log(await rejected(writer.abort()));
  log(inspect(stream));
};

cases.abortDefaultReason = async (log) => {
  let controller;
  const stream = new WritableStream({ start(c) { controller = c; } });
  await stream.abort();
  log(controller.signal.aborted, controller.signal.reason.name);
  log(await rejected(stream.getWriter().closed));
};

cases.close = async (log) => {
  let release;
  const stream = new WritableStream({
    write(chunk) {
      log('write', chunk);
      if (chunk === 1) return new Promise((resolve) => { release = resolve; });
    },
    close() { log('sink close'); },
  });
  const writer = stream.getWriter();
  writer.write(1).then(() => log('written 1'));
  writer.write(2).then(() => log('written 2'));
  const closed = writer.close().then(() => log('closed'));
  log(await rejected(writer.write(3)));
  log(await rejected(writer.close()));
  await tick();
  log('before release');
  release();
  await closed;
  await writer.closed;
  log(writer.desiredSize);
  log(await rejected(writer.close()));
  writer.releaseLock();
  log(await rejected(stream.close()));
};

cases.errors = async (log) => {
  log(thrown(() => new WritableStream({ start() { throw new Error('start'); } })));
  const write = new WritableStream({ write() { throw new Error('write'); } })
    .getWriter();
  log(await rejected(write.write(1)));
  log(await rejected(write.closed), write.desiredSize);
  const close = new WritableStream({ close() { throw new Error('close'); } });
  log(await rejected(close.close()));
  const abort = new WritableStream({ abort() { throw new Error('abort'); } });
  log(await rejected(abort.abort()));
  let controller;
  const errored = new WritableStream({ start(c) { controller = c; } });
  controller.error(new Error('by controller'));
  log(await rejected(errored.getWriter().closed));
  const size = new WritableStream({}, { size() { throw new Error('size'); } })
    .getWriter();
  log(await rejected(size.write(1)));
  const negative = new WritableStream({}, { size: () => -1 }).getWriter();
  log(await rejected(negative.write(1)));
};

cases.locked = async (log) => {
  const stream = new WritableStream();
  const writer = stream.getWriter();
  log(stream.locked, thrown(() => stream.getWriter()));
  log(await rejected(stream.abort()), await rejected(stream.close()));
  writer.releaseLock();
  writer.releaseLock();
  log(stream.locked, thrown(() => writer.desiredSize));
  log(await rejected(writer.ready));
  log(await rejected(writer.closed));
  log(await rejected(writer.write(1)));
  log(await rejected(writer.close()));
  log(await rejected(writer.abort()));
};

cases.argumentErrors = async (log) => {
  const bad = [
    () => new WritableStream(1),
    () => new WritableStream(null),
    () => new WritableStream({ type: 'a' }),
    () => new WritableStream({ write: 1 }),
    () => new WritableStream({}, { highWaterMark: -1 }),
    () => new WritableStream({}, { size: 1 }),
    () => new WritableStreamDefaultWriter(1),
    () => new (require('stream/web').WritableStreamDefaultController)(),
    () => new TransformStream(1),
    () => new TransformStream(null),
    () => new TransformStream({ transform: 1 }),
    () => new TransformStream({ readableType: 1 }),
    () => new TransformStream({ writableType: 1 }),
    () => new TransformStream({}, { highWaterMark: -1 }),
    () => new (require('stream/web').TransformStreamDefaultController)(),
  ];
  for (const fn of bad) log(thrown(fn));
};

async function readAll(readable) {
  const out = [];
  for await (const value of readable) out.push(value);
  return out;
}

cases.uppercase = async (log) => {
  const upper = new TransformStream({
    start() { log('start'); },
    transform(chunk, c) { c.enqueue(chunk.toUpperCase()); },
    flush(c) { c.enqueue('!'); },
  });
  const writer = upper.writable.getWriter();
  const all = readAll(upper.readable);
  await writer.write('a');
  await writer.write('b');
  await writer.close();
  log(await all);
};

cases.transformBackpressure = async (log) => {
  const stream = new TransformStream({
    transform(chunk, c) { log('transform', chunk); c.enqueue(chunk); },
  });
  const writer = stream.writable.getWriter();
  const write = writer.write(1).then(() => log('written'));
  await tick();
  log('reading', writer.desiredSize);
  log((await stream.readable.getReader().read()).value);
  await write;
};

cases.identity = async (log) => {
  const stream = new TransformStream();
  const writer = stream.writable.getWriter();
  writer.write('x');
  writer.close();
  log(await readAll(stream.readable));
};

cases.transformErrors = async (log) => {
  const thrower = new TransformStream({
    transform() { throw new Error('transform'); },
  });
  const writer = thrower.writable.getWriter();
  const reader = thrower.readable.getReader();
  const read = reader.read();
  log(await rejected(writer.write(1)));
  log(await rejected(read));
  log(await rejected(writer.closed));

  const flush = new TransformStream({ flush() { throw new Error('flush'); } });
  const flushReader = flush.readable.getReader();
  const flushRead = flushReader.read();
  log(await rejected(flush.writable.getWriter().close()));
  log(await rejected(flushRead));

  let controller;
  const errored = new TransformStream({ start(c) { controller = c; } });
  controller.error(new Error('both'));
  log(await rejected(errored.readable.getReader().read()));
  log(await rejected(errored.writable.getWriter().closed));
};

cases.terminate = async (log) => {
  let controller;
  const stream = new TransformStream({ start(c) { controller = c; } });
  log(controller.desiredSize);
  controller.terminate();
  log((await stream.readable.getReader().read()).done);
  log(await rejected(stream.writable.getWriter().write(1)));
  log(thrown(() => controller.enqueue(1)));
};

cases.transformCancel = async (log) => {
  const make = () => new TransformStream({
    cancel(reason) { log('transformer cancel', reason); },
  });
  const a = make();
  await a.readable.cancel('read side');
  log(await rejected(a.writable.getWriter().closed));
  const b = make();
  await b.writable.abort('write side');
  log(await rejected(b.readable.getReader().read()));
};

cases.inspect = async (log) => {
  const stream = new WritableStream();
  log(inspect(stream), String(stream));
  log(inspect(stream.getWriter()));
  let controller;
  new WritableStream({ start(c) { controller = c; } });
  log(inspect(controller));
  log(inspect(new TransformStream()));
  new TransformStream({ start(c) { controller = c; } });
  log(controller.constructor.name);
};

cases.shape = async (log) => {
  for (const name of Object.keys(require('stream/web'))) {
    const value = require('stream/web')[name];
    if (!/^(Writable|Transform|Text)/.test(name)) continue;
    log(name, value.length, Object.getOwnPropertyNames(value.prototype).sort().map(
      (key) => {
        const d = Object.getOwnPropertyDescriptor(value.prototype, key);
        return [key, d.enumerable, typeof d.value === 'function' ? d.value.length : null];
      }), value.prototype[Symbol.toStringTag]);
  }
};

run();
