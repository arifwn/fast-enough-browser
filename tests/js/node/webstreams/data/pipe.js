const {
  ReadableStream, WritableStream, TransformStream,
  TextDecoderStream, TextEncoderStream,
} = require('stream/web');
const { inspect } = require('util');

const tick = () => new Promise((resolve) => setImmediate(resolve));

function source(log, chunks, close = true) {
  return new ReadableStream({
    start(c) {
      for (const chunk of chunks) c.enqueue(chunk);
      if (close) c.close();
    },
    cancel(reason) { log('source cancel', String(reason)); },
  });
}

function sink(log, extra) {
  return new WritableStream({
    write(chunk) { log('write', chunk); },
    close() { log('sink close'); },
    abort(reason) { log('sink abort', String(reason)); },
    ...extra,
  });
}

async function readAll(readable) {
  const out = [];
  for await (const value of readable) out.push(value);
  return out;
}

cases.pipeTo = async (log) => {
  const from = source(log, [1, 2, 3]);
  const to = sink(log);
  const piped = from.pipeTo(to);
  log(from.locked, to.locked);
  log(await piped);
  log(from.locked, to.locked, inspect(from), inspect(to));
};

cases.preventClose = async (log) => {
  const to = sink(log);
  await source(log, [1]).pipeTo(to, { preventClose: true });
  log(inspect(to));
  await source(log, [2]).pipeTo(to);
  log(inspect(to));
};

cases.backpressure = async (log) => {
  // Node and the standard differ in whether a pull or the write of the chunk
  // before it comes first, so each is kept in a list of its own.
  const pulls = [];
  const writes = [];
  let pulled = 0;
  const releases = [];
  const from = new ReadableStream({
    pull(c) { pulls.push(pulled); c.enqueue(pulled++); if (pulled === 4) c.close(); },
  }, { highWaterMark: 1 });
  const to = new WritableStream({
    write(chunk) {
      writes.push(chunk);
      return new Promise((resolve) => releases.push(resolve));
    },
  }, { highWaterMark: 1 });
  const piped = from.pipeTo(to);
  for (let i = 0; i < 4; i++) {
    await tick();
    log('release', pulled, writes.length);
    releases.shift()();
  }
  await piped;
  log(pulls, writes);
};

cases.sourceError = async (log) => {
  for (const preventAbort of [false, true]) {
    let controller;
    const from = new ReadableStream({ start(c) { controller = c; } });
    const to = sink(log);
    const piped = from.pipeTo(to, { preventAbort });
    controller.enqueue('a');
    await tick();
    controller.error(new Error('source'));
    log(await rejected(piped), inspect(to));
  }
};

cases.sinkError = async (log) => {
  for (const preventCancel of [false, true]) {
    const from = source(log, ['a', 'b'], false);
    const to = sink(log, { write() { throw new Error('sink'); } });
    log(await rejected(from.pipeTo(to, { preventCancel })), inspect(from));
  }
};

cases.alreadyDone = async (log) => {
  const erroredSource = new ReadableStream({
    start(c) { c.error(new Error('old source')); },
  });
  log(await rejected(erroredSource.pipeTo(sink(log))));
  const erroredSink = new WritableStream({
    start(c) { c.error(new Error('old sink')); },
  });
  log(await rejected(source(log, [], false).pipeTo(erroredSink)));
  const closed = sink(log);
  await closed.close();
  log(await rejected(source(log, [1], false).pipeTo(closed)));
  log(await source(log, []).pipeTo(sink(log)));
};

cases.signal = async (log) => {
  for (const options of [{}, { preventAbort: true, preventCancel: true }]) {
    const controller = new AbortController();
    const from = source(log, [1], false);
    const to = sink(log);
    const piped = from.pipeTo(to, { signal: controller.signal, ...options });
    await tick();
    controller.abort(new Error('signalled'));
    log(await rejected(piped), inspect(from), inspect(to));
  }
  const aborted = AbortSignal.abort();
  const piped = source(log, [1]).pipeTo(sink(log), { signal: aborted });
  log((await rejected(piped))[2]);
};

cases.pipeArguments = async (log) => {
  log(await rejected(new ReadableStream().pipeTo(1)));
  log(await rejected(new ReadableStream().pipeTo(new WritableStream(), { signal: 1 })));
  log(await rejected(ReadableStream.prototype.pipeTo.call({}, new WritableStream())));
  const locked = new ReadableStream();
  locked.getReader();
  log(await rejected(locked.pipeTo(new WritableStream())));
  log(thrown(() => locked.pipeThrough(new TransformStream())));
  const to = new WritableStream();
  to.getWriter();
  log(await rejected(new ReadableStream().pipeTo(to)));
  log(thrown(() => new ReadableStream().pipeThrough({})));
  log(thrown(() => new ReadableStream().pipeThrough({
    readable: new ReadableStream(), writable: 1,
  })));
  log(thrown(() => new ReadableStream().pipeThrough({
    readable: new ReadableStream(), writable: to,
  })));
};

cases.chain = async (log) => {
  let stream = source(log, [1, 2, 3]);
  for (let i = 0; i < 1000; i++) stream = stream.pipeThrough(new TransformStream());
  log(await readAll(stream));
};

cases.chainCancel = async (log) => {
  let stream = source(log, [], false);
  for (let i = 0; i < 300; i++) stream = stream.pipeThrough(new TransformStream());
  await stream.cancel('all the way');
  await tick();
};

cases.textDecoder = async (log) => {
  const bytes = new TextEncoder().encode('a€😀z');
  const chunks = [];
  for (let i = 0; i < bytes.length; i++) chunks.push(bytes.slice(i, i + 1));
  log(await readAll(source(log, chunks).pipeThrough(new TextDecoderStream())));
  const fatal = new TextDecoderStream('utf-8', { fatal: true });
  log(fatal.encoding, fatal.fatal, fatal.ignoreBOM);
  log((await rejected(readAll(
    source(log, [new Uint8Array([0xe2])]).pipeThrough(fatal))))[1]);
  log(await readAll(source(log, [new Uint8Array([0xe2]).buffer])
    .pipeThrough(new TextDecoderStream())));
  const strict = new TextDecoderStream();
  const read = rejected(strict.readable.getReader().read());
  log((await rejected(strict.writable.getWriter().write('x')))[1]);
  log((await read)[1]);
};

cases.textEncoder = async (log) => {
  const chunks = ['a\ud83d', '\ude00b', '', '\ud800', 'c', '\ud801'];
  const out = await readAll(
    source(log, chunks).pipeThrough(new TextEncoderStream()));
  log(out.map((chunk) => [...chunk]));
  log(new TextEncoderStream().encoding, inspect(new TextEncoderStream()));
};

cases.globals = async (log) => {
  const web = require('stream/web');
  log(web === require('node:stream/web'));
  log(Object.keys(web).filter((name) => !/ompression/.test(name)));
  for (const name of Object.keys(web)) {
    if (/ompression/.test(name) || name === 'ReadableStreamTee') continue;
    const descriptor = Object.getOwnPropertyDescriptor(globalThis, name);
    log(name, descriptor.enumerable, descriptor.configurable,
      globalThis[name] === web[name]);
  }
};

run();
