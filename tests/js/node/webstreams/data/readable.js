const {
  ReadableStream, ByteLengthQueuingStrategy, CountQueuingStrategy,
} = require('stream/web');
const { inspect } = require('util');

cases.pullAndBackpressure = async (log) => {
  let n = 0;
  const stream = new ReadableStream({
    start(c) { log('start', c.desiredSize); },
    pull(c) {
      log('pull', c.desiredSize);
      c.enqueue(n++);
      log('after enqueue', c.desiredSize);
      if (n === 5) c.close();
    },
  }, { highWaterMark: 2 });
  await null;
  await null;
  log('idle', n);
  const reader = stream.getReader();
  for (;;) {
    const { value, done } = await reader.read();
    log('read', value, done);
    if (done) break;
  }
  await reader.closed;
  log('closed');
};

cases.byteLengthStrategy = async (log) => {
  let controller;
  new ReadableStream({ start(c) { controller = c; } },
    new ByteLengthQueuingStrategy({ highWaterMark: 16 }));
  log(controller.desiredSize);
  controller.enqueue(new Uint8Array(10));
  log(controller.desiredSize);
  controller.enqueue(new Uint8Array(10));
  log(controller.desiredSize);
  const count = new CountQueuingStrategy({ highWaterMark: 3 });
  log(count.highWaterMark, count.size(), count.size.name, count.size.length);
  log(inspect(count), inspect(new ByteLengthQueuingStrategy({ highWaterMark: 1 })));
};

cases.cancel = async (log) => {
  const stream = new ReadableStream({
    cancel(reason) {
      log('source cancel', reason);
      return 'ignored';
    },
  });
  log(await stream.cancel('why'));
  log(await stream.getReader().read());
};

cases.cancelByReader = async (log) => {
  const reader = new ReadableStream({
    cancel(reason) { log('source cancel', reason); },
  }).getReader();
  const read = reader.read();
  await reader.cancel('stop');
  log(await read);
};

cases.errors = async (log) => {
  log(thrown(() => new ReadableStream({ start() { throw new Error('start'); } })));
  const asyncStart = new ReadableStream({
    start: async () => { throw new Error('async start'); },
  });
  log(await rejected(asyncStart.getReader().read()));
  const pull = new ReadableStream({ pull() { throw new Error('pull'); } });
  const reader = pull.getReader();
  log(await rejected(reader.read()));
  log(await rejected(reader.closed));
  log(await rejected(pull.cancel()));
  const cancel = new ReadableStream({ cancel() { throw new Error('cancel'); } });
  log(await rejected(cancel.cancel()));
  let controller;
  const errored = new ReadableStream({ start(c) { controller = c; } });
  controller.enqueue(1);
  controller.error(new Error('later'));
  log(await rejected(errored.getReader().read()), controller.desiredSize);
  log(inspect(errored));
};

cases.tee = async (log) => {
  let n = 0;
  const source = new ReadableStream({
    pull(c) {
      c.enqueue({ n: n++ });
      if (n === 3) c.close();
    },
    cancel(reason) { log('cancelled', reason); },
  });
  const [a, b] = source.tee();
  log(source.locked, a.locked);
  const left = a.getReader();
  const right = b.getReader();
  const first = await left.read();
  const second = await right.read();
  log(first.value === second.value, first.value.n);
  log((await left.read()).value.n, (await left.read()).value.n);
  log((await left.read()).done);
  log((await right.read()).value.n, (await right.read()).value.n);
  log((await right.read()).done);
};

cases.teeCancel = async (log) => {
  const [a, b] = new ReadableStream({
    cancel(reason) { log('cancelled', reason); },
  }).tee();
  const one = a.cancel('one').then(() => log('one done'));
  const two = b.cancel('two').then(() => log('two done'));
  await Promise.all([one, two]);
};

cases.byteTee = async (log) => {
  const source = new ReadableStream({
    type: 'bytes',
    start(c) {
      c.enqueue(new Uint8Array([1, 2, 3]));
      c.close();
    },
  });
  const [a, b] = source.tee();
  const first = await a.getReader().read();
  const second = await b.getReader({ mode: 'byob' }).read(new Uint8Array(8));
  log([...first.value], [...second.value], first.value.buffer === second.value.buffer);
};

cases.byobMin = async (log) => {
  let n = 0;
  const stream = new ReadableStream({
    type: 'bytes',
    pull(c) {
      const view = c.byobRequest.view;
      log('pull', view.byteOffset, view.byteLength, c.desiredSize);
      new Uint8Array(view.buffer, view.byteOffset, 3).fill(++n);
      c.byobRequest.respond(3);
    },
  });
  const reader = stream.getReader({ mode: 'byob' });
  const buffer = new Uint8Array(12);
  const { value, done } = await reader.read(buffer, { min: 7 });
  log([...value], done, buffer.byteLength, value.buffer.byteLength);
};

cases.byobRespondWithNewView = async (log) => {
  const stream = new ReadableStream({
    type: 'bytes',
    pull(c) {
      const { view } = c.byobRequest;
      const other = new Uint8Array(view.buffer, view.byteOffset, 2);
      other.set([7, 8]);
      c.byobRequest.respondWithNewView(other);
      log(c.byobRequest);
    },
  });
  const reader = stream.getReader({ mode: 'byob' });
  log([...(await reader.read(new Uint8Array(4))).value]);
  log((await reader.read(new Uint32Array(2), { min: 1 })).done === false);
};

cases.byobQueued = async (log) => {
  const stream = new ReadableStream({
    type: 'bytes',
    start(c) {
      c.enqueue(new Uint8Array([1, 2, 3, 4, 5, 6, 7]));
      c.close();
    },
  });
  const reader = stream.getReader({ mode: 'byob' });
  const a = await reader.read(new Uint16Array(2));
  log(a.value.constructor.name, [...new Uint8Array(a.value.buffer)], a.done);
  const b = await reader.read(new DataView(new ArrayBuffer(8)));
  log(b.value.constructor.name, b.value.byteLength, b.done);
  const c = await reader.read(new Uint8Array(4));
  log(c.value.byteLength, c.done, c.value.buffer.byteLength);
};

cases.byobCloseResponds = async (log) => {
  let controller;
  const stream = new ReadableStream({
    type: 'bytes',
    start(c) { controller = c; },
  });
  const reader = stream.getReader({ mode: 'byob' });
  const read = reader.read(new Uint8Array(4));
  controller.close();
  controller.byobRequest.respond(0);
  const { value, done } = await read;
  log(value.byteLength, value.buffer.byteLength, done, controller.byobRequest);
};

cases.autoAllocate = async (log) => {
  const stream = new ReadableStream({
    type: 'bytes',
    autoAllocateChunkSize: 16,
    pull(c) {
      const { view } = c.byobRequest;
      log('pull', view.byteLength);
      view[0] = 9;
      c.byobRequest.respond(1);
    },
  });
  const { value } = await stream.getReader().read();
  log([...value], value.buffer.byteLength);
};

cases.releaseWhilePulling = async (log) => {
  let controller;
  const stream = new ReadableStream({ type: 'bytes', start(c) { controller = c; } });
  const first = stream.getReader({ mode: 'byob' });
  const read = first.read(new Uint8Array(4));
  first.releaseLock();
  log(await rejected(read));
  const second = stream.getReader();
  controller.enqueue(new Uint8Array([1, 2]));
  log([...(await second.read()).value]);
};

cases.pooledBuffer = async (log) => {
  const stream = new ReadableStream({
    type: 'bytes',
    start(c) { c.enqueue(Buffer.alloc(3, 1)); c.close(); },
  });
  log([...(await stream.getReader().read()).value]);
};

cases.fromAsyncGenerator = async (log) => {
  async function* numbers() {
    try {
      yield 1;
      yield Promise.resolve(2);
      yield 3;
    } finally {
      log('generator closed');
    }
  }
  const values = [];
  for await (const value of ReadableStream.from(numbers())) values.push(value);
  log(values);
  const reader = ReadableStream.from(numbers()).getReader();
  log((await reader.read()).value);
  await reader.cancel('enough');
};

cases.fromSyncIterable = async (log) => {
  const values = [];
  for await (const value of ReadableStream.from([1, Promise.resolve(2)])) {
    values.push(value);
  }
  log(values);
  for await (const value of ReadableStream.from('ab')) log(value);
  log(thrown(() => ReadableStream.from(1)));
};

cases.asyncIteration = async (log) => {
  let n = 0;
  const make = () => new ReadableStream({
    pull(c) { c.enqueue(n++); },
    cancel(reason) { log('cancel', reason); },
  }, { highWaterMark: 0 });
  const stream = make();
  for await (const value of stream) {
    log('got', value);
    if (value === 1) break;
  }
  log(stream.locked);
  const kept = make();
  for await (const value of kept.values({ preventCancel: true })) {
    log('got', value);
    break;
  }
  log(kept.locked, (await kept.getReader().read()).done);
  const iterator = make().values();
  const next = iterator.next();
  const returned = iterator.return('bye');
  log(await next, await returned, await iterator.next(), await iterator.return(5));
  log(Object.prototype.toString.call(iterator));
};

cases.locked = async (log) => {
  const stream = new ReadableStream();
  const reader = stream.getReader();
  log(stream.locked);
  log(thrown(() => stream.getReader()));
  log(thrown(() => stream.tee()));
  log(thrown(() => stream.values()));
  log(await rejected(stream.cancel()));
  reader.releaseLock();
  reader.releaseLock();
  log(stream.locked);
  log(await rejected(reader.read()));
  log(await rejected(reader.closed));
  log(await rejected(reader.cancel()));
};

cases.releaseRejectsReads = async (log) => {
  const reader = new ReadableStream().getReader();
  const read = reader.read();
  const closed = reader.closed;
  reader.releaseLock();
  log(await rejected(read));
  log(await rejected(closed));
};

cases.argumentErrors = async (log) => {
  const bad = [
    () => new ReadableStream(1),
    () => new ReadableStream(null),
    () => new ReadableStream({ type: 'x' }),
    () => new ReadableStream({ pull: 1 }),
    () => new ReadableStream({}, 1),
    () => new ReadableStream({}, { highWaterMark: -1 }),
    () => new ReadableStream({}, { highWaterMark: 'a' }),
    () => new ReadableStream({}, { size: 1 }),
    () => new ReadableStream({ type: 'bytes' }, { size() {} }),
    () => new ReadableStream({ type: 'bytes', autoAllocateChunkSize: 0 }),
    () => new ReadableStream().getReader(1),
    () => new ReadableStream().getReader({ mode: 'x' }),
    () => new ReadableStream().getReader({ mode: 'byob' }),
    () => new (new ReadableStream().getReader().constructor)(1),
    () => new ReadableStream.prototype.getReader(),
    () => new (require('stream/web').ReadableStreamDefaultController)(),
    () => new (require('stream/web').ReadableStreamBYOBRequest)(),
    () => new CountQueuingStrategy(),
    () => new CountQueuingStrategy({}),
    () => Object.getOwnPropertyDescriptor(ReadableStream.prototype, 'locked')
      .get.call({}),
  ];
  for (const fn of bad) log(thrown(fn));
  log(await rejected(ReadableStream.prototype.cancel.call({})));
  const byob = new ReadableStream({ type: 'bytes' }).getReader({ mode: 'byob' });
  for (const [view, options] of [
    [1], [new Uint8Array(0)], [new Uint8Array(4), { min: 0 }],
    [new Uint8Array(4), { min: 5 }], [new Uint8Array(4), { min: 'a' }],
    [new DataView(new ArrayBuffer(2)), { min: 3 }], [new Uint8Array(4), 1],
  ]) {
    log(await rejected(byob.read(view, options)));
  }
  let controller;
  new ReadableStream({ start(c) { controller = c; } });
  controller.close();
  log(thrown(() => controller.close()), thrown(() => controller.enqueue(1)));
  let bytes;
  new ReadableStream({ type: 'bytes', start(c) { bytes = c; } });
  log(thrown(() => bytes.enqueue(1)), thrown(() => bytes.enqueue(new Uint8Array(0))));
  bytes.close();
  log(thrown(() => bytes.close()), thrown(() => bytes.enqueue(new Uint8Array(1))));
  new ReadableStream({ start(c) { controller = c; } }, { size: () => -1 });
  log(thrown(() => controller.enqueue(1)));
};

cases.inspect = async (log) => {
  const stream = new ReadableStream();
  log(inspect(stream), String(stream));
  log(inspect(stream.getReader()));
  log(inspect(new ReadableStream({ type: 'bytes' }).getReader({ mode: 'byob' })));
  let controller;
  new ReadableStream({ start(c) { controller = c; } });
  log(inspect(controller));
  log(inspect(new ReadableStream().values()));
};

cases.shape = async (log) => {
  for (const name of Object.keys(require('stream/web'))) {
    const value = require('stream/web')[name];
    if (!/^Readable|Strategy$/.test(name) || name === 'ReadableStreamTee') continue;
    log(name, value.length, Object.getOwnPropertyNames(value.prototype).sort().map(
      (key) => {
        const d = Object.getOwnPropertyDescriptor(value.prototype, key);
        return [key, d.enumerable, typeof d.value === 'function' ? d.value.length : null];
      }), value.prototype[Symbol.toStringTag]);
  }
  log(ReadableStream.prototype[Symbol.asyncIterator] === ReadableStream.prototype.values);
};

cases.manyChunks = async (log) => {
  const stream = new ReadableStream({
    start(c) {
      for (let i = 0; i < 5000; i++) c.enqueue(i);
      c.close();
    },
  });
  let sum = 0;
  for await (const value of stream) sum += value;
  log(sum);
};

run();
