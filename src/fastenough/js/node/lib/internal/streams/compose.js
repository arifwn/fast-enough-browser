// Node's compose(...streams) (`internal/streams/compose`).
'use strict';

const { codes } = require('internal/errors');
const Duplex = require('internal/streams/duplex');
const PassThrough = require('internal/streams/passthrough');
const { pipelineImpl } = require('internal/streams/pipeline');
const {
  isIterable,
  isNodeStream,
  isReadableNodeStream,
  isWritableNodeStream,
} = require('internal/streams/utils');

function compose(...streams) {
  if (streams.length === 0) {
    throw new codes.ERR_MISSING_ARGS('streams');
  }

  if (streams.length === 1) {
    return Duplex.from(streams[0]);
  }

  const head = streams[0];
  const tail = streams[streams.length - 1];

  const writable =
    isNodeStream(head) && isWritableNodeStream(head);
  const readable =
    (isNodeStream(tail) && isReadableNodeStream(tail)) ||
    typeof tail === 'function' ||
    isIterable(tail);

  if (writable && isWritableNodeStream(head)) {
    const out = new PassThrough({
      readableObjectMode: Boolean(tail._readableState?.objectMode ?? true),
      writableObjectMode: Boolean(head._writableState?.objectMode),
    });

    const stages = [...streams, out];
    let error = null;
    let ended = false;

    pipelineImpl(stages, (err) => {
      if (err) {
        error = err;
        d.destroy(err);
      } else {
        ended = true;
      }
    });

    const d = new Duplex({
      readableObjectMode: Boolean(tail._readableState?.objectMode ?? true),
      writableObjectMode: Boolean(head._writableState?.objectMode),
      read() {
        out.resume();
      },
      write(chunk, encoding, cb) {
        head.write(chunk, encoding, cb);
      },
      final(cb) {
        head.end(cb);
      },
      destroy(err, cb) {
        out.destroy(err);
        if (typeof head.destroy === 'function') head.destroy(err);
        cb(err);
      },
    });

    out.pause();
    out.on('data', (chunk) => {
      if (!d.push(chunk)) {
        out.pause();
      }
    });
    out.on('end', () => {
      d.push(null);
    });

    return d;
  }

  // Head is readable-only source.
  const out = new PassThrough({ objectMode: true });
  const d = new Duplex({
    objectMode: true,
    writable: false,
    read() {
      out.resume();
    },
    destroy(err, cb) {
      out.destroy(err);
      cb(err);
    },
  });

  out.pause();
  out.on('data', (chunk) => {
    if (!d.push(chunk)) {
      out.pause();
    }
  });
  out.on('end', () => {
    d.push(null);
  });

  pipelineImpl([...streams, out], (err) => {
    if (err) d.destroy(err);
  });

  return d;
}

module.exports = compose;
