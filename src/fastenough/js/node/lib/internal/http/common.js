// What the client and the server share: feeding the parser and making an
// IncomingMessage from what it found.
'use strict';

const { Buffer } = require('buffer');
const binding = internalBinding('http_parser');

const { Error, Math } = globalThis;

// Header lines kept in `headers`, as Node (1000 headers).
const MAX_HEADER_PAIRS = 2000;

// A parser of one side of one connection. `run(chunk)` gives the events of
// bindings/http_parser.py; `null` is the end of the connection.
// `maxHeaders` is the server's `maxHeadersCount`: a request with more is
// refused (0 is no limit, null the default of 1000).
function createParser(response, maxHeaderSize, maxHeaders = null) {
  const limit = response ? 0 : maxHeaders ?? MAX_HEADER_PAIRS / 2;
  const native = binding.create(response, maxHeaderSize || 0,
                                Math.max(0, limit | 0));
  return {
    incoming: null,
    maxHeaderPairs: MAX_HEADER_PAIRS,
    joinDuplicateHeaders: null,
    run: (chunk) => (chunk === null ? native.finish()
      : joinBodies(native.execute(chunk), chunk)),
    expect: native.expect,
    resume: native.resume,
    idle: native.idle,
  };
}

// ['body', start, end] becomes ['body', bytes]. As in Node, the pieces that
// came together (chunks of one packet) are one.
function joinBodies(events, chunk) {
  const result = [];
  let pieces = null;
  for (const event of events) {
    if (event[0] !== 'body') {
      pieces = null;
      result.push(event);
      continue;
    }
    const piece = chunk.subarray(event[1], event[2]);
    if (pieces === null) {
      pieces = [piece];
      result.push(['body', piece, pieces]);
    } else {
      pieces.push(piece);
    }
  }
  for (const event of result) {
    if (event[0] === 'body' && event[2].length > 1) {
      event[1] = Buffer.concat(event[2]);
    }
  }
  return result;
}

function parseError(code, reason, position, chunk) {
  const error = new Error(`Parse Error: ${reason}`);
  error.bytesParsed = position;
  error.code = code;
  error.reason = reason;
  if (chunk !== null) error.rawPacket = chunk;
  return error;
}

// The message of a 'headers' event, in `Class`.
function createIncoming(Class, parser, socket, event, joinDuplicateHeaders) {
  const [, method, url, status, reason, major, minor, raw, , upgrade] = event;
  const incoming = parser.incoming = new Class(socket);
  incoming.httpVersionMajor = major;
  incoming.httpVersionMinor = minor;
  incoming.httpVersion = `${major}.${minor}`;
  incoming.joinDuplicateHeaders = joinDuplicateHeaders;
  incoming.url = url;
  incoming.upgrade = upgrade;
  let count = raw.length;
  const limit = parser.maxHeaderPairs;
  if (limit > 0 && limit < count) {
    count = limit;
    // Node keeps the whole of a short list in `rawHeaders`.
    if (raw.length > 64) raw.length = limit;
  }
  incoming._addHeaderLines(raw, count);
  if (method !== undefined) {
    incoming.method = method;
  } else {
    incoming.statusCode = status;
    incoming.statusMessage = reason;
  }
  return incoming;
}

// The other events of a message's body.
function onBody(parser, socket, piece) {
  const incoming = parser.incoming;
  if (incoming === null || incoming._skipped || incoming._dumped) return;
  if (!incoming.push(piece)) socket.pause();
}

function onTrailers(parser, raw) {
  const incoming = parser.incoming;
  if (incoming === null || incoming._skipped) return;
  // Once `complete`, header lines are trailers.
  incoming.complete = true;
  incoming._addHeaderLines(raw, raw.length);
}

function onComplete(parser, socket) {
  const incoming = parser.incoming;
  if (incoming !== null && !incoming._skipped) {
    incoming.complete = true;
    incoming.push(null);
  }
  if (socket && !socket._paused && socket.readable) socket.resume();
}

const tokenExpression = /^[\^_`a-zA-Z\-0-9!#$%&'*+.|~]+$/;
const invalidHeaderChar = /[^\t\x20-\x7e\x80-\xff]/;

module.exports = {
  chunkExpression: /(?:^|\W)chunked(?:$|\W)/i,
  continueExpression: /(?:^|\W)100-continue(?:$|\W)/i,
  createIncoming,
  createParser,
  isToken: (value) => tokenExpression.test(value),
  hasInvalidHeaderChar: (value) => invalidHeaderChar.test(value),
  methods: binding.methods,
  onBody,
  onComplete,
  onTrailers,
  parseError,
  Buffer,
};
