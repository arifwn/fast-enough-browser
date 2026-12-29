// The IPC channel of `fork`: JSON values, one a line, over a socket, as Node's
// 'json' serialization writes them. Both sides use the binding directly, since
// the child's side is set up while `process` is still loading.
'use strict';

const { Buffer } = require('buffer');
const { codes } = require('internal/errors');
const { StringDecoder } = require('string_decoder');
const binding = internalBinding('stream_wrap');

const { String } = globalThis;
const { parse, stringify } = JSON;
const { indexOf, slice, startsWith } = String.prototype;
const { apply } = Reflect;

// Above this much unwritten, `send` answers false.
const BACKLOG = 2 * 65536;

// Give `target` (a ChildProcess, or `process` in the child) `send`,
// `disconnect`, `connected` and `channel` over the socket `fd`.
function setup(target, fd, nextTick) {
  let handle = binding.open(fd);
  let decoder = new StringDecoder('utf8');
  let partial = [];
  let unwritten = 0;
  let writes = 0;

  const channel = {
    ref() {
      if (handle) binding.setRef(handle, true);
    },
    unref() {
      if (handle) binding.setRef(handle, false);
    },
  };

  // Close the socket, once what was sent is written.
  function close() {
    if (handle && !target.connected && writes === 0) {
      binding.close(handle);
      handle = 0;
    }
  }

  function disconnected() {
    target.connected = false;
    target.channel = null;
    if (handle) binding.readStop(handle);
    nextTick(() => {
      close();
      target.emit('disconnect');
    });
  }

  function deliver(line) {
    const message = parse(line);
    const internal = message !== null && typeof message === 'object' &&
      typeof message.cmd === 'string' && apply(startsWith, message.cmd, ['NODE_']);
    nextTick(() => target.emit(internal ? 'internalMessage' : 'message', message, undefined));
  }

  function onRead(error, data) {
    if (error !== null || data === null) {
      if (target.connected) disconnected();
      return;
    }
    const text = decoder.write(Buffer.from(data));
    let start = 0;
    let end = apply(indexOf, text, ['\n']);
    while (end >= 0) {
      partial[partial.length] = apply(slice, text, [start, end]);
      deliver(partial.join(''));
      partial = [];
      start = end + 1;
      end = apply(indexOf, text, ['\n', start]);
    }
    if (start < text.length) partial[partial.length] = apply(slice, text, [start]);
  }

  function write(text, callback) {
    const data = Buffer.from(text);
    const done = (error) => {
      writes--;
      unwritten -= data.length;
      if (callback !== undefined) callback(error);
      else if (error !== null) target.emit('error', error);
      close();
    };
    writes++;
    unwritten += data.length;
    try {
      if (binding.write(handle, data, done)) nextTick(done, null);
    } catch (error) {
      nextTick(done, error);
    }
  }

  target.send = function send(message, sendHandle, options, callback) {
    if (typeof sendHandle === 'function') {
      callback = sendHandle;
      sendHandle = undefined;
      options = undefined;
    } else if (typeof options === 'function') {
      callback = options;
      options = undefined;
    } else if (options !== undefined && (options === null || typeof options !== 'object')) {
      throw new codes.ERR_INVALID_ARG_TYPE('options', 'object', options);
    }
    if (!target.connected) {
      const error = new codes.ERR_IPC_CHANNEL_CLOSED();
      if (typeof callback === 'function') nextTick(callback, error);
      else nextTick(() => target.emit('error', error));
      return false;
    }
    if (message === undefined) throw new codes.ERR_MISSING_ARGS('message');
    const type = typeof message;
    if (type !== 'string' && type !== 'object' && type !== 'number' && type !== 'boolean') {
      throw new codes.ERR_INVALID_ARG_TYPE(
        'message', ['string', 'object', 'number', 'boolean'], message
      );
    }
    // Sockets and servers cannot be passed to the other process.
    if (sendHandle !== undefined && sendHandle !== null) {
      throw new codes.ERR_INVALID_HANDLE_TYPE();
    }
    write(`${stringify(message)}\n`, typeof callback === 'function' ? callback : undefined);
    return unwritten < BACKLOG;
  };

  target.disconnect = function disconnect() {
    if (!target.connected) {
      target.emit('error', new codes.ERR_IPC_DISCONNECTED());
      return;
    }
    disconnected();
  };

  target.connected = true;
  target.channel = channel;
  binding.readStart(handle, onRead);
  return channel;
}

function setupParent(child, fd, nextTick) {
  setup(child, fd, nextTick);
}

// The child waits for messages only while something listens for them.
function setupChild(process, fd, nextTick) {
  const channel = setup(process, fd, nextTick);
  channel.unref();
  let listening = 0;
  const counted = (name) => name === 'message' || name === 'disconnect';
  process.on('newListener', (name) => {
    if (counted(name) && ++listening === 1) channel.ref();
  });
  process.on('removeListener', (name) => {
    if (counted(name) && --listening === 0) channel.unref();
  });
}

module.exports = { setupParent, setupChild };
