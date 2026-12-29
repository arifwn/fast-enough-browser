// Node's `diagnostics_channel`: named channels that a library publishes to and
// others listen to. A channel nobody holds any more is not forgotten (Node
// keeps weak references), and there is no AsyncLocalStorage to bind, though a
// store with Node's `withScope` method works.
'use strict';

const { nextTick } = require('process');
const { codes } = require('internal/errors');

const { Map, Object, Promise, Reflect, Symbol } = globalThis;
const kDispose = Symbol.dispose ?? Symbol.for('nodejs.dispose');

const channels = new Map();

function checkFunction(value, name) {
  if (typeof value !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'function', value);
  }
}

class Channel {
  constructor(name) {
    this._subscribers = undefined;
    this._stores = undefined;
    this.name = name;
  }

  subscribe(subscription) {
    checkFunction(subscription, 'subscription');
    // A copy, so that a publish that is running keeps its own list.
    this._subscribers = [...(this._subscribers ?? []), subscription];
  }

  unsubscribe(subscription) {
    const index = this._subscribers?.indexOf(subscription) ?? -1;
    if (index === -1) return false;
    this._subscribers = this._subscribers.filter((_, i) => i !== index);
    return true;
  }

  bindStore(store, transform) {
    this._stores ??= new Map();
    this._stores.set(store, transform);
  }

  unbindStore(store) {
    return this._stores?.delete(store) ?? false;
  }

  get hasSubscribers() {
    return !!this._subscribers?.length || !!this._stores?.size;
  }

  publish(data) {
    const subscribers = this._subscribers;
    if (!subscribers) return;
    for (let i = 0; i < subscribers.length; i++) {
      try {
        const listener = subscribers[i];
        listener(data, this.name);
      } catch (error) {
        nextTick(() => { throw error; });
      }
    }
  }

  runStores(data, fn, thisArg, ...args) {
    const scopes = [];
    try {
      for (const [store, transform] of this._stores ?? []) {
        let context = data;
        if (transform) {
          try {
            context = transform(data);
          } catch (error) {
            nextTick(() => { throw error; });
            continue;
          }
        }
        scopes.push(store.withScope(context));
      }
      this.publish(data);
      return fn.apply(thisArg, args);
    } finally {
      while (scopes.length) scopes.pop()[kDispose]();
    }
  }
}

function channel(name) {
  const found = channels.get(name);
  if (found) return found;
  if (typeof name !== 'string' && typeof name !== 'symbol') {
    throw new codes.ERR_INVALID_ARG_TYPE('channel', ['string', 'symbol'], name);
  }
  const made = new Channel(name);
  channels.set(name, made);
  return made;
}

const subscribe = (name, subscription) => channel(name).subscribe(subscription);
const unsubscribe = (name, subscription) =>
  channel(name).unsubscribe(subscription);
const hasSubscribers = (name) => channels.get(name)?.hasSubscribers ?? false;

const EVENTS = ['start', 'end', 'asyncStart', 'asyncEnd', 'error'];

class TracingChannel {
  constructor(nameOrChannels) {
    const named = typeof nameOrChannels === 'string';
    if (!named && (nameOrChannels === null ||
                   typeof nameOrChannels !== 'object')) {
      throw new codes.ERR_INVALID_ARG_TYPE(
        'nameOrChannels', ['string', 'TracingChannel', 'Object'],
        nameOrChannels);
    }
    for (const event of EVENTS) {
      const value = named
        ? channel(`tracing:${nameOrChannels}:${event}`) : nameOrChannels[event];
      if (!(value instanceof Channel)) {
        throw new codes.ERR_INVALID_ARG_TYPE(
          `nameOrChannels.${event}`, ['Channel'], value);
      }
      Object.defineProperty(this, event, { value });
    }
  }

  get hasSubscribers() {
    return EVENTS.some((event) => this[event].hasSubscribers);
  }

  subscribe(handlers) {
    for (const event of EVENTS) {
      if (handlers[event]) this[event].subscribe(handlers[event]);
    }
  }

  unsubscribe(handlers) {
    let done = true;
    for (const event of EVENTS) {
      if (handlers[event] && !this[event].unsubscribe(handlers[event])) {
        done = false;
      }
    }
    return done;
  }

  traceSync(fn, context = {}, thisArg, ...args) {
    if (!this.hasSubscribers) return fn.apply(thisArg, args);
    return this.start.runStores(context, () => {
      try {
        const result = fn.apply(thisArg, args);
        context.result = result;
        return result;
      } catch (error) {
        context.error = error;
        this.error.publish(context);
        throw error;
      } finally {
        this.end.publish(context);
      }
    });
  }

  tracePromise(fn, context = {}, thisArg, ...args) {
    if (!this.hasSubscribers) return fn.apply(thisArg, args);
    const settled = (key) => (value) => {
      context[key] = value;
      if (key === 'error') this.error.publish(context);
      this.asyncStart.publish(context);
      this.asyncEnd.publish(context);
      if (key === 'error') throw value;
      return value;
    };
    return this.start.runStores(context, () => {
      try {
        const result = fn.apply(thisArg, args);
        const promise = typeof result?.then === 'function'
          ? result : Promise.resolve(result);
        return promise.then(settled('result'), settled('error'));
      } catch (error) {
        context.error = error;
        this.error.publish(context);
        throw error;
      } finally {
        this.end.publish(context);
      }
    });
  }

  traceCallback(fn, position = -1, context = {}, thisArg, ...args) {
    if (!this.hasSubscribers) return fn.apply(thisArg, args);
    const callback = args.at(position);
    checkFunction(callback, 'callback');
    const trace = this;
    const wrapped = function (error, result) {
      if (error) {
        context.error = error;
        trace.error.publish(context);
      } else {
        context.result = result;
      }
      return trace.asyncStart.runStores(context, () => {
        try {
          return Reflect.apply(callback, this, arguments);
        } finally {
          trace.asyncEnd.publish(context);
        }
      });
    };
    args.splice(position, 1, wrapped);
    return this.start.runStores(context, () => {
      try {
        return fn.apply(thisArg, args);
      } catch (error) {
        context.error = error;
        this.error.publish(context);
        throw error;
      } finally {
        this.end.publish(context);
      }
    });
  }
}

const tracingChannel = (nameOrChannels) => new TracingChannel(nameOrChannels);

module.exports = {
  channel,
  hasSubscribers,
  subscribe,
  tracingChannel,
  unsubscribe,
  Channel,
};
