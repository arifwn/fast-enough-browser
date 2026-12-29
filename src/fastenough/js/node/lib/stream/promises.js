// require('stream/promises') and require('node:stream/promises').
'use strict';

const { codes } = require('internal/errors');
const eos = require('internal/streams/end_of_stream');
const { pipelineImpl } = require('internal/streams/pipeline');
const {
  isIterable,
  isNodeStream,
} = require('internal/streams/utils');

const { Array, Promise } = globalThis;
const { isArray: ArrayIsArray } = Array;

function isPipelineOptions(val) {
  return (
    val !== null &&
    typeof val === 'object' &&
    !isNodeStream(val) &&
    !isIterable(val)
  );
}

function finished(stream, opts) {
  return new Promise((resolve, reject) => {
    eos(stream, opts, (err) => {
      if (err) {
        reject(err);
      } else {
        resolve();
      }
    });
  });
}

function pipeline(...streams) {
  return new Promise((resolve, reject) => {
    let options;
    if (
      streams.length >= 2 &&
      isPipelineOptions(streams[streams.length - 1])
    ) {
      options = streams.pop();
    }
    if (streams.length === 1 && ArrayIsArray(streams[0])) {
      streams = streams[0];
    }
    if (streams.length < 2) {
      reject(new codes.ERR_MISSING_ARGS('streams'));
      return;
    }

    try {
      pipelineImpl(
        streams,
        (err, value) => {
          if (err) {
            reject(err);
          } else {
            resolve(value);
          }
        },
        options
      );
    } catch (err) {
      reject(err);
    }
  });
}

module.exports = {
  finished,
  pipeline,
};
