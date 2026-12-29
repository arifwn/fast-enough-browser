// Between Node streams and Web streams (`internal/webstreams/adapters`):
// what Readable, Writable and Duplex's fromWeb and toWeb do. Loaded when one
// of them is first called.
'use strict';

const { codes } = require('internal/errors');
const { Buffer } = require('buffer');
const { nextTick } = require('process');
const { validateAbortSignal } = require('internal/validators');
const Readable = require('internal/streams/readable');
const Writable = require('internal/streams/writable');
const Duplex = require('internal/streams/duplex');
const eos = require('internal/streams/end_of_stream');
const destroyImpl = require('internal/streams/destroy');
const {
  AbortError,
  isDestroyed,
  isReadable,
  isReadableNodeStream,
  isWritable,
  isWritableNodeStream,
} = require('internal/streams/utils');
const { ReadableStream } = require('internal/webstreams/readablestream');
const { WritableStream } = require('internal/webstreams/writablestream');
const {
  ByteLengthQueuingStrategy,
  CountQueuingStrategy,
} = require('internal/webstreams/queuingstrategies');

const PromiseAll = Promise.all.bind(Promise);
const withResolvers = Promise.withResolvers.bind(Promise);
const Uint8ArrayCtor = Uint8Array;
const { destroyer } = destroyImpl;

function checkStream(value, Class, name, className) {
  if (!(value instanceof Class)) {
    throw new codes.ERR_INVALID_ARG_TYPE(name, className, value);
  }
}

function checkOptions(options) {
  if (options === null || typeof options !== 'object') {
    throw new codes.ERR_INVALID_ARG_TYPE('options', 'object', options);
  }
  return options;
}

function checkBoolean(value, name) {
  if (value !== undefined && typeof value !== 'boolean') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'boolean', value);
  }
}

// The options the fromWeb functions share.
function readOptions(options) {
  const {
    allowHalfOpen, decodeStrings, encoding, highWaterMark, objectMode, signal,
  } = checkOptions(options);
  if (encoding !== undefined && !Buffer.isEncoding(encoding)) {
    throw new codes.ERR_INVALID_ARG_VALUE('options.encoding', encoding);
  }
  checkBoolean(objectMode, 'options.objectMode');
  checkBoolean(decodeStrings, 'options.decodeStrings');
  checkBoolean(allowHalfOpen, 'options.allowHalfOpen');
  validateAbortSignal(signal, 'signal');
  return {
    allowHalfOpen, decodeStrings, encoding, highWaterMark, objectMode, signal,
  };
}

// The errors of a closing that Node streams name differently.
function webError(error) {
  if (error?.code === 'ERR_STREAM_PREMATURE_CLOSE') {
    return new AbortError(undefined, { cause: error });
  }
  return error;
}

// Call `callback(error)` for a destroy that waited for a Web stream; a throw
// from it has nobody to go to but the program.
function finishDestroy(callback, error) {
  try {
    callback(error);
  } catch (failure) {
    nextTick(() => {
      throw failure;
    });
  }
}

// The read and write halves a Duplex, Readable or Writable over Web streams
// is made of.
function readFrom(reader, stream) {
  return () => {
    reader.read().then((result) => {
      stream().push(result.done ? null : result.value);
    }, (error) => destroyer(stream(), error));
  };
}

function writeTo(writer, stream, options) {
  const { decodeStrings, objectMode } = options;
  const chunkOf = (chunk, encoding) => {
    if (typeof chunk === 'string' && decodeStrings !== false && !objectMode) {
      return new Uint8ArrayCtor(Buffer.from(chunk, encoding));
    }
    return chunk;
  };
  return {
    writev(chunks, callback) {
      const done = (error) => finishDestroy(callback, error);
      writer.ready.then(() => {
        const writes = chunks.map(
          ({ chunk, encoding }) => writer.write(chunkOf(chunk, encoding)));
        PromiseAll(writes).then(() => done(), done);
      }, done);
    },
    write(chunk, encoding, callback) {
      const value = chunkOf(chunk, encoding);
      const done = (error) => finishDestroy(callback, error);
      writer.ready.then(() => {
        writer.write(value).then(() => done(), done);
      }, done);
    },
    final(state) {
      return (callback) => {
        if (state.writableClosed) {
          callback();
          return;
        }
        const done = (error) => finishDestroy(callback, error);
        writer.close().then(() => done(), done);
      };
    },
  };
}

function fromReadableStream(readableStream, options = {}) {
  checkStream(readableStream, ReadableStream, 'readableStream', 'ReadableStream');
  const { encoding, highWaterMark, objectMode, signal } = readOptions(options);
  const reader = readableStream.getReader();
  let closed = false;
  const readable = new Readable({
    encoding,
    highWaterMark,
    objectMode,
    signal,
    read: readFrom(reader, () => readable),
    destroy(error, callback) {
      if (closed) {
        finishDestroy(callback, error);
        return;
      }
      const done = () => finishDestroy(callback, error);
      reader.cancel(error).then(done, done);
    },
  });
  reader.closed.then(() => {
    closed = true;
  }, (error) => {
    closed = true;
    destroyer(readable, error);
  });
  return readable;
}

function fromWritableStream(writableStream, options = {}) {
  checkStream(writableStream, WritableStream, 'writableStream', 'WritableStream');
  const checked = readOptions(options);
  const { decodeStrings, highWaterMark, objectMode, signal } = checked;
  const writer = writableStream.getWriter();
  const state = { writableClosed: false };
  const sink = writeTo(writer, () => writable, checked);
  const writable = new Writable({
    decodeStrings,
    highWaterMark,
    objectMode,
    signal,
    writev: sink.writev,
    write: sink.write,
    final: sink.final(state),
    destroy(error, callback) {
      if (state.writableClosed) {
        finishDestroy(callback, error);
        return;
      }
      const done = () => finishDestroy(callback, error);
      if (error != null) writer.abort(error).then(done, done);
      else writer.close().then(done, done);
    },
  });
  writer.closed.then(() => {
    state.writableClosed = true;
    // The Web stream closed by itself.
    if (!writable.writableEnded) destroyer(writable, new AbortError());
  }, (error) => {
    state.writableClosed = true;
    destroyer(writable, error);
  });
  return writable;
}

function fromStreamPair(pair, options = {}) {
  if (pair === null || typeof pair !== 'object') {
    throw new codes.ERR_INVALID_ARG_TYPE('pair', 'object', pair);
  }
  const { readable: readableStream, writable: writableStream } = pair;
  checkStream(readableStream, ReadableStream, 'pair.readable', 'ReadableStream');
  checkStream(writableStream, WritableStream, 'pair.writable', 'WritableStream');
  const checked = readOptions(options);
  const {
    allowHalfOpen = false, decodeStrings, encoding, highWaterMark, objectMode,
    signal,
  } = checked;
  const writer = writableStream.getWriter();
  const reader = readableStream.getReader();
  const state = { writableClosed: false, readableClosed: false };
  const sink = writeTo(writer, () => duplex, checked);
  const duplex = new Duplex({
    allowHalfOpen,
    decodeStrings,
    encoding,
    highWaterMark,
    objectMode,
    signal,
    writev: sink.writev,
    write: sink.write,
    final: sink.final(state),
    read: readFrom(reader, () => duplex),
    destroy(error, callback) {
      const promises = [];
      if (!state.writableClosed) {
        promises.push(error != null ? writer.abort(error) : writer.close());
      }
      if (!state.readableClosed) promises.push(reader.cancel(error));
      const done = () => finishDestroy(callback, error);
      PromiseAll(promises).then(done, done);
    },
  });
  writer.closed.then(() => {
    state.writableClosed = true;
    if (!duplex.writableEnded) destroyer(duplex, new AbortError());
  }, (error) => {
    state.writableClosed = true;
    state.readableClosed = true;
    destroyer(duplex, error);
  });
  reader.closed.then(() => {
    state.readableClosed = true;
  }, (error) => {
    state.writableClosed = true;
    state.readableClosed = true;
    destroyer(duplex, error);
  });
  return duplex;
}

function toReadableStream(streamReadable, options = {}) {
  if (!isReadableNodeStream(streamReadable)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'streamReadable', 'stream.Readable', streamReadable);
  }
  const { strategy: given, type } = checkOptions(options);
  if (type !== undefined && type !== 'bytes') {
    throw new codes.ERR_INVALID_ARG_VALUE(
      'options.type', type, "must be one of: 'bytes', undefined");
  }
  if (isDestroyed(streamReadable) || !isReadable(streamReadable)) {
    const done = new ReadableStream(type === 'bytes' ? { type } : undefined);
    const error = streamReadable.errored;
    if (error != null) {
      return new ReadableStream({ start: (c) => c.error(webError(error)) });
    }
    done.cancel();
    return done;
  }
  const objectMode = streamReadable.readableObjectMode;
  const highWaterMark = streamReadable.readableHighWaterMark;
  let strategy = given;
  if (type === 'bytes') {
    strategy = { highWaterMark };
  } else if (!strategy) {
    strategy = objectMode
      ? new CountQueuingStrategy({ highWaterMark })
      : new ByteLengthQueuingStrategy({ highWaterMark });
  }
  let controller;
  let finished = false;
  streamReadable.pause();
  const cleanup = eos(streamReadable, { writable: false }, (error) => {
    cleanup();
    // A late error has been passed on already.
    streamReadable.on('error', () => {});
    if (finished) return;
    finished = true;
    if (error) {
      controller.error(webError(error));
      return;
    }
    controller.close();
    // A BYOB read that is waiting ends only when it is answered.
    if (type === 'bytes') controller.byobRequest?.respond(0);
  });
  streamReadable.on('data', (chunk) => {
    if (finished) return;
    let value = chunk;
    if (Buffer.isBuffer(chunk) && !objectMode) value = new Uint8ArrayCtor(chunk);
    else if (type === 'bytes' && typeof chunk === 'string') {
      value = new Uint8ArrayCtor(Buffer.from(chunk));
    }
    controller.enqueue(value);
    if (controller.desiredSize <= 0) streamReadable.pause();
  });
  return new ReadableStream({
    type,
    start(c) {
      controller = c;
    },
    pull() {
      streamReadable.resume();
    },
    cancel(reason) {
      finished = true;
      destroyer(streamReadable, reason);
    },
  }, strategy);
}

function toWritableStream(streamWritable) {
  if (!isWritableNodeStream(streamWritable)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'streamWritable', 'stream.Writable', streamWritable);
  }
  if (isDestroyed(streamWritable) || !isWritable(streamWritable)) {
    const done = new WritableStream();
    done.close();
    return done;
  }
  const highWaterMark = streamWritable.writableHighWaterMark;
  const strategy = streamWritable.writableObjectMode
    ? new CountQueuingStrategy({ highWaterMark }) : { highWaterMark };
  let controller;
  let backpressure;
  let closing;
  const onDrain = () => backpressure?.resolve();
  const cleanup = eos(streamWritable, (error) => {
    const failure = webError(error);
    cleanup();
    streamWritable.removeListener('drain', onDrain);
    streamWritable.on('error', () => {});
    if (failure != null) {
      backpressure?.reject(failure);
      closing?.reject(failure);
      closing = undefined;
      controller?.error(failure);
      controller = undefined;
      return;
    }
    if (closing !== undefined) {
      closing.resolve();
      closing = undefined;
      return;
    }
    controller?.error(new AbortError());
    controller = undefined;
  });
  streamWritable.on('drain', onDrain);
  return new WritableStream({
    start(c) {
      controller = c;
    },
    write(chunk) {
      if (streamWritable.writableNeedDrain || !streamWritable.write(chunk)) {
        backpressure = withResolvers();
        return backpressure.promise.finally(() => {
          backpressure = undefined;
        });
      }
      return undefined;
    },
    abort(reason) {
      destroyer(streamWritable, reason);
    },
    close() {
      closing = withResolvers();
      streamWritable.end();
      return closing.promise;
    },
  }, strategy);
}

function toStreamPair(duplex, options = {}) {
  if (!isReadableNodeStream(duplex) && !isWritableNodeStream(duplex)) {
    throw new codes.ERR_INVALID_ARG_TYPE('duplex', 'stream.Duplex', duplex);
  }
  let writable;
  if (isWritableNodeStream(duplex) && isWritable(duplex)) {
    writable = toWritableStream(duplex);
  } else {
    writable = new WritableStream();
    writable.close();
  }
  let readable;
  if (isReadableNodeStream(duplex) && isReadable(duplex)) {
    readable = toReadableStream(duplex, { type: options.readableType });
  } else {
    readable = new ReadableStream();
    readable.cancel();
  }
  return { writable, readable };
}

module.exports = {
  fromReadableStream,
  fromStreamPair,
  fromWritableStream,
  toReadableStream,
  toStreamPair,
  toWritableStream,
};
