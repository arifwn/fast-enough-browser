// http.Agent: the pool of client sockets, by origin.
'use strict';

const EventEmitter = require('events');
const net = require('net');
const { codes } = require('internal/errors');

const { Math, Number, Object, Symbol } = globalThis;

const kRequestOptions = Symbol('kRequestOptions');
const kGuard = Symbol('kFreeSocketGuard');
const timeoutHint = /^timeout=(\d+)/;

function freeSocketError() {
  this.destroy();
  this.emit('agentRemove');
}

// A free socket has nothing to receive: what comes is not an answer to the
// next request.
function freeSocketData() {
  this.destroy();
}

function Agent(options) {
  if (!(this instanceof Agent)) return new Agent(options);
  EventEmitter.call(this);
  this.options = { __proto__: null, ...options };
  this.defaultPort = this.options.defaultPort || 80;
  this.protocol = this.options.protocol || 'http:';
  if (this.options.noDelay === undefined) this.options.noDelay = true;
  this.options.path = null;
  this.requests = Object.create(null);
  this.sockets = Object.create(null);
  this.freeSockets = Object.create(null);
  this.keepAliveMsecs = this.options.keepAliveMsecs || 1000;
  this.keepAlive = this.options.keepAlive || false;
  this.maxSockets = this.options.maxSockets || Agent.defaultMaxSockets;
  this.maxFreeSockets = this.options.maxFreeSockets || 256;
  this.scheduling = this.options.scheduling || 'lifo';
  this.maxTotalSockets = this.options.maxTotalSockets;
  this.totalSocketCount = 0;
  const buffer = this.options.agentKeepAliveTimeoutBuffer;
  this.agentKeepAliveTimeoutBuffer =
    typeof buffer === 'number' && buffer >= 0 && Number.isFinite(buffer)
      ? buffer : 1000;
  if (this.scheduling !== 'fifo' && this.scheduling !== 'lifo') {
    throw new codes.ERR_INVALID_ARG_VALUE('scheduling', this.scheduling,
                                          "must be one of: 'fifo', 'lifo'");
  }
  if (this.maxTotalSockets !== undefined) {
    if (typeof this.maxTotalSockets !== 'number') {
      throw new codes.ERR_INVALID_ARG_TYPE('maxTotalSockets', 'number',
                                           this.maxTotalSockets);
    }
    if (!(this.maxTotalSockets >= 1)) {
      throw new codes.ERR_OUT_OF_RANGE('maxTotalSockets', '>= 1',
                                       this.maxTotalSockets);
    }
  } else {
    this.maxTotalSockets = Infinity;
  }
  this.on('free', onFree);
}

Object.setPrototypeOf(Agent.prototype, EventEmitter.prototype);
Object.setPrototypeOf(Agent, EventEmitter);

Agent.defaultMaxSockets = Infinity;

// A socket whose response is over: the next request's, or kept, or closed.
function onFree(socket, options) {
  const name = this.getName(options);
  if (!socket.writable) {
    socket.destroy();
    return;
  }
  const requests = this.requests[name];
  if (requests?.length) {
    const request = requests.shift();
    setRequestSocket(this, request, socket);
    if (requests.length === 0) delete this.requests[name];
    return;
  }
  const request = socket._httpMessage;
  if (!request || !request.shouldKeepAlive || !this.keepAlive) {
    socket.destroy();
    return;
  }
  const free = this.freeSockets[name] || [];
  let count = free.length;
  if (this.sockets[name]) count += this.sockets[name].length;
  if (this.totalSocketCount > this.maxTotalSockets ||
      count > this.maxSockets || free.length >= this.maxFreeSockets ||
      !this.keepSocketAlive(socket)) {
    socket.destroy();
    return;
  }
  this.freeSockets[name] = free;
  socket._httpMessage = null;
  this.removeSocket(socket, options);
  socket.once('error', freeSocketError);
  socket.on('data', freeSocketData);
  socket[kGuard] = true;
  socket.resume();
  free.push(socket);
}

function removeGuard(socket) {
  socket.removeListener('error', freeSocketError);
  if (socket[kGuard]) {
    socket[kGuard] = false;
    socket.removeListener('data', freeSocketData);
  }
}

Agent.prototype.createConnection = function createConnection(...args) {
  return net.createConnection(...args);
};

Agent.prototype.getName = function getName(options = {}) {
  let name = options.host || 'localhost';
  name += ':';
  if (options.port) name += options.port;
  name += ':';
  if (options.localAddress) name += options.localAddress;
  if (options.family === 4 || options.family === 6) {
    name += `:${options.family}`;
  }
  if (options.socketPath) name += `:${options.socketPath}`;
  return name;
};

// The name a TLS connection asks for, from the Host header.
function serverName(options, request) {
  let name = options.host;
  const header = request.getHeader('host');
  if (header) {
    if (typeof header !== 'string') {
      throw new codes.ERR_INVALID_ARG_TYPE('options.headers.host', 'string',
                                           header);
    }
    if (header[0] === '[') {
      const end = header.indexOf(']');
      name = end === -1 ? header : header.substring(1, end);
    } else {
      name = header.split(':', 1)[0];
    }
  }
  return net.isIP(name) ? '' : name;
}

function mergeOptions(agent, options, request) {
  options = { __proto__: null, ...options, ...agent.options };
  if (options.socketPath) options.path = options.socketPath;
  if (!options.servername && options.servername !== '') {
    options.servername = serverName(options, request);
  }
  return options;
}

Agent.prototype.addRequest = function addRequest(request, options, port,
                                                localAddress) {
  if (typeof options === 'string') {
    options = { __proto__: null, host: options, port, localAddress };
  }
  options = mergeOptions(this, options, request);
  const name = this.getName(options);
  this.sockets[name] ||= [];
  const free = this.freeSockets[name];
  let socket;
  if (free) {
    while (free.length && free[0].destroyed) free.shift();
    socket = this.scheduling === 'fifo' ? free.shift() : free.pop();
    if (!free.length) delete this.freeSockets[name];
  }
  const count = (free ? free.length : 0) + this.sockets[name].length;
  if (socket) {
    const mark = options.highWaterMark;
    if (mark != null && socket.writableHighWaterMark !== mark) {
      socket._writableState.highWaterMark = mark;
    }
    this.reuseSocket(socket, request);
    setRequestSocket(this, request, socket);
    this.sockets[name].push(socket);
  } else if (count < this.maxSockets &&
             this.totalSocketCount < this.maxTotalSockets) {
    this.createSocket(request, options, (error, created) => {
      if (error) request.onSocket(created, error);
      else setRequestSocket(this, request, created);
    });
  } else {
    this.requests[name] ||= [];
    request[kRequestOptions] = options;
    this.requests[name].push(request);
  }
};

Agent.prototype.createSocket = function createSocket(request, options,
                                                    callback) {
  options = mergeOptions(this, options, request);
  const timeout = request.timeout || this.options.timeout || undefined;
  if (timeout) options.timeout = timeout;
  const name = this.getName(options);
  options._agentKey = name;
  options.encoding = null;
  let done = false;
  const created = (error, socket) => {
    if (done) return;
    done = true;
    if (error) {
      callback(error);
      return;
    }
    this.sockets[name] ||= [];
    this.sockets[name].push(socket);
    this.totalSocketCount++;
    installListeners(this, socket, options);
    callback(null, socket);
  };
  if (this.keepAlive) {
    options.keepAlive = this.keepAlive;
    options.keepAliveInitialDelay = this.keepAliveMsecs;
  }
  const socket = this.createConnection(options, created);
  if (socket) created(null, socket);
};

function installListeners(agent, socket, options) {
  function free() {
    agent.emit('free', socket, options);
  }
  function close() {
    agent.totalSocketCount--;
    agent.removeSocket(socket, options);
  }
  function timeout() {
    const sets = agent.freeSockets;
    if (Object.keys(sets).some((name) => sets[name].includes(socket))) {
      socket.destroy();
    }
  }
  function remove() {
    agent.totalSocketCount--;
    agent.removeSocket(socket, options);
    socket.removeListener('close', close);
    socket.removeListener('free', free);
    socket.removeListener('timeout', timeout);
    socket.removeListener('agentRemove', remove);
  }
  socket.on('free', free);
  socket.on('close', close);
  socket.on('timeout', timeout);
  socket.on('agentRemove', remove);
}

function without(set, name, socket) {
  const sockets = set[name];
  if (!sockets) return;
  const index = sockets.indexOf(socket);
  if (index === -1) return;
  sockets.splice(index, 1);
  if (sockets.length === 0) delete set[name];
}

Agent.prototype.removeSocket = function removeSocket(socket, options) {
  const name = this.getName(options);
  without(this.sockets, name, socket);
  if (!socket.writable) without(this.freeSockets, name, socket);
  // A request that waited can have a socket now.
  let request;
  if (this.requests[name]?.length) {
    request = this.requests[name][0];
  } else {
    for (const other of Object.keys(this.requests)) {
      if (this.sockets[other]?.length) break;
      request = this.requests[other][0];
      options = request[kRequestOptions];
      break;
    }
  }
  if (!request || !options) return;
  request[kRequestOptions] = undefined;
  this.createSocket(request, options, (error, created) => {
    if (error) {
      request.onSocket(null, error);
      return;
    }
    const waiting = this.getName(options);
    const queue = this.requests[waiting];
    const index = queue ? queue.indexOf(request) : -1;
    if (index !== -1) {
      queue.splice(index, 1);
      if (queue.length === 0) delete this.requests[waiting];
    }
    setRequestSocket(this, request, created);
  });
};

Agent.prototype.keepSocketAlive = function keepSocketAlive(socket) {
  socket.setKeepAlive(true, this.keepAliveMsecs);
  socket.unref();
  let timeout = this.options.timeout || 0;
  let keep = true;
  // The server says how long it keeps the connection.
  const header = socket._httpMessage?.res?.headers['keep-alive'];
  const hint = header ? timeoutHint.exec(header)?.[1] : undefined;
  if (hint) {
    const server = Math.max(
      0, Number.parseInt(hint, 10) * 1000 - this.agentKeepAliveTimeoutBuffer);
    if (server === 0) keep = false;
    else if (!timeout || server < timeout) timeout = server;
  }
  if (socket.timeout !== timeout) socket.setTimeout(timeout);
  return keep;
};

Agent.prototype.reuseSocket = function reuseSocket(socket, request) {
  removeGuard(socket);
  socket.ref();
  request.reusedSocket = true;
};

function setRequestSocket(agent, request, socket) {
  // Also a socket that goes to a queued request straight from 'free'.
  removeGuard(socket);
  request.onSocket(socket);
  const timeout = agent.options.timeout || 0;
  if (request.timeout === undefined || request.timeout === timeout) return;
  socket.setTimeout(request.timeout);
}

Agent.prototype.destroy = function destroy() {
  for (const set of [this.freeSockets, this.sockets]) {
    for (const name of Object.keys(set)) {
      for (const socket of set[name]) socket.destroy();
    }
  }
};

const globalAgent = new Agent(
  { keepAlive: true, scheduling: 'lifo', timeout: 5000 });

module.exports = { Agent, globalAgent };
