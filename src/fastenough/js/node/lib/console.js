// require('console') and the global console.
//
// Only what the first call needs is loaded: util.inspect when something
// other than strings and numbers is written, process only for warnings.
'use strict';

const stdio = internalBinding('stdio');
const { now } = internalBinding('util');
const registry = require('internal/process/registry');
const { apply } = Reflect;
const { defineProperty, keys: ObjectKeys } = Object;
const ArrayIsArray = Array.isArray;

let inspector;
function inspect() {
  inspector ??= require('internal/util/inspect');
  return inspector;
}

// Node's shouldColorize: with FORCE_COLOR set, also a stream that is no
// terminal is coloured when the colour depth is over 2 bits; NO_COLOR,
// NODE_DISABLE_COLORS and TERM=dumb still win, as Node 26.15.0 shows.
function colorsFor(stream) {
  const env = stdio.env('FORCE_COLOR');
  if (env === undefined && stream.isTTY !== true) return false;
  if (stdio.env('NO_COLOR') !== undefined ||
      stdio.env('NODE_DISABLE_COLORS') !== undefined ||
      stdio.env('TERM') === 'dumb') {
    return false;
  }
  if (env === undefined) return true;
  return require('tty').WriteStream.prototype.getColorDepth.call(null) > 2;
}

// process.stdout or stderr without loading process: once it is there, its
// `write` is used, which a program may replace.
function standardStream(fd) {
  return {
    fd,
    get isTTY() {
      return stdio.isTTY(fd);
    },
    write(text) {
      const stream = registry.streams[fd];
      if (stream === undefined) stdio.write(fd, text);
      else stream.write(text);
    },
  };
}

// The text of the arguments, without loading inspect when they are plain.
function formatArgs(args, options) {
  let text = '';
  for (let i = 0; i < args.length; i++) {
    const value = args[i];
    if (i > 0) text += ' ';
    if (typeof value === 'string' && (i > 0 || args.length === 1 ||
                                      !value.includes('%'))) {
      text += value;
    } else if (typeof value === 'number' && !options.colors) {
      text += value === 0 && 1 / value < 0 ? '-0' : `${value}`;
    } else {
      return inspect().formatWithOptions(options, args);
    }
  }
  return text;
}

const kState = Symbol('kState');

function write(self, stream, args) {
  const state = self[kState];
  let options = state.inspectOptions;
  const color = state.colorMode === 'auto' ? colorsFor(stream) : state.colorMode;
  if (color) options = { ...options, colors: true };
  let text = formatArgs(args, options);
  if (state.indent !== '') {
    text = state.indent + text.replaceAll('\n', `\n${state.indent}`);
  }
  try {
    stream.write(`${text}\n`);
  } catch (error) {
    // Node ignores a failing stream, but not running out of stack.
    if (error instanceof RangeError) throw error;
    // A closed pipe on stdout or stderr is still an 'error' of that stream
    // in Node, which ends a program that does not handle it.
    if (error !== null && typeof error === 'object' && error.code === 'EPIPE' &&
        (stream.fd === 1 || stream.fd === 2)) {
      const target = require('process')[stream.fd === 1 ? 'stdout' : 'stderr'];
      if (!target.destroyed) target.destroy(error);
    }
  }
}

function emitWarning(message) {
  require('process').emitWarning(message);
}

function formatTime(milliseconds) {
  if (milliseconds >= 3600000 || milliseconds >= 60000) {
    const total = milliseconds / 1000;
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor(total / 60) % 60;
    const seconds = (total % 60).toFixed(3).padStart(6, '0');
    if (hours > 0) {
      return `${hours}:${String(minutes).padStart(2, '0')}:${seconds} (h:mm:ss.mmm)`;
    }
    return `${minutes}:${seconds} (m:ss.mmm)`;
  }
  if (milliseconds >= 1000) return `${(milliseconds / 1000).toFixed(3)}s`;
  return `${Number(milliseconds.toFixed(3))}ms`;
}

function initialize(self, options) {
  const { stdout, stderr = stdout, colorMode = 'auto', inspectOptions,
          groupIndentation = 2 } = options;
  for (const [name, stream] of [['stdout', stdout], ['stderr', stderr]]) {
    if (!stream || typeof stream.write !== 'function') {
      const { codes } = require('internal/errors');
      throw new codes.ERR_CONSOLE_WRITABLE_STREAM(name);
    }
  }
  defineProperty(self, kState, {
    value: {
      stdout, stderr, colorMode, indent: '', groupIndentation,
      inspectOptions: inspectOptions ?? {},
      counts: new Map(), times: new Map(),
    },
  });
}

const methods = {
  log(...args) {
    write(this, this[kState].stdout, args);
  },
  warn(...args) {
    write(this, this[kState].stderr, args);
  },
  dir(object, options) {
    const state = this[kState];
    const { inspect: show } = inspect();
    const text = show(object, {
      customInspect: false,
      colors: state.colorMode === 'auto'
        ? colorsFor(state.stdout) : state.colorMode,
      ...state.inspectOptions,
      ...options,
    });
    apply(methods.log, this, [text.replaceAll('%', '%%')]);
  },
  time(label = 'default') {
    const { times } = this[kState];
    label = `${label}`;
    if (times.has(label)) {
      emitWarning(`Label '${label}' already exists for console.time()`);
      return;
    }
    times.set(label, now());
  },
  timeEnd(label = 'default') {
    label = `${label}`;
    if (timeLog(this, 'timeEnd', label, [])) this[kState].times.delete(label);
  },
  timeLog(label = 'default', ...data) {
    timeLog(this, 'timeLog', `${label}`, data);
  },
  trace(...args) {
    const trace = {
      name: 'Trace',
      message: args.length ? inspect().formatWithOptions({}, args) : '',
    };
    Error.captureStackTrace(trace, methods.trace);
    apply(methods.error, this, [trace.stack]);
  },
  assert(expression, ...args) {
    if (!expression) {
      if (args.length && typeof args[0] === 'string') {
        args[0] = `Assertion failed: ${args[0]}`;
      } else {
        args.unshift('Assertion failed');
      }
      apply(methods.warn, this, args);
    }
  },
  count(label = 'default') {
    const { counts } = this[kState];
    label = `${label}`;
    const count = (counts.get(label) ?? 0) + 1;
    counts.set(label, count);
    apply(methods.log, this, [`${label}: ${count}`]);
  },
  countReset(label = 'default') {
    const { counts } = this[kState];
    label = `${label}`;
    if (!counts.has(label)) {
      emitWarning(`Count for '${label}' does not exist`);
      return;
    }
    counts.delete(label);
  },
  group(...data) {
    if (data.length > 0) apply(methods.log, this, data);
    const state = this[kState];
    state.indent += ' '.repeat(state.groupIndentation);
  },
  groupEnd() {
    const state = this[kState];
    state.indent = state.indent.slice(0, -state.groupIndentation);
  },
  table(data, properties) {
    if (properties !== undefined && !ArrayIsArray(properties)) {
      const { codes } = require('internal/errors');
      throw new codes.ERR_INVALID_ARG_TYPE('properties', 'Array', properties);
    }
    if (data === null || typeof data !== 'object') {
      apply(methods.log, this, [data]);
      return;
    }
    apply(methods.log, this, [tableText(data, properties)]);
  },
};
methods.info = methods.log;
methods.debug = methods.log;
methods.dirxml = methods.log;
methods.error = methods.warn;
methods.groupCollapsed = methods.group;

function timeLog(self, method, label, data) {
  const started = self[kState].times.get(label);
  if (started === undefined) {
    emitWarning(`No such label '${label}' for console.${method}()`);
    return false;
  }
  const text = `${label}: ${formatTime(now() - started)}`;
  apply(methods.log, self, data.length ? [text, ...data] : [text]);
  return true;
}

function tableText(data, properties) {
  const { inspect: show } = inspect();
  const types = require('internal/util/types');
  const renderTable = require('internal/console/table');
  const cell = (value) => show(value, {
    customInspect: true, breakLength: Infinity,
    depth: value !== null && typeof value === 'object' &&
      !ArrayIsArray(value) && ObjectKeys(value).length > 2 ? -1 : 0,
    maxArrayLength: 3,
  });
  if (types.isSet(data) || types.isMap(data)) {
    const index = [];
    const keys = [];
    const values = [];
    let i = 0;
    const map = types.isMap(data);
    for (const entry of data) {
      index.push(cell(i).replaceAll("'", ''));
      i++;
      if (map) {
        keys.push(cell(entry[0]));
        values.push(cell(entry[1]));
      } else {
        values.push(cell(entry));
      }
    }
    return map
      ? renderTable(['(iteration index)', 'Key', 'Values'],
                    [index, keys, values])
      : renderTable(['(iteration index)', 'Values'], [index, values]);
  }
  const rows = ObjectKeys(data);
  const head = properties ? [...properties] : [];
  const columns = new Map(head.map((name) => [name, []]));
  const values = [];
  let hasValues = false;
  for (let i = 0; i < rows.length; i++) {
    const item = data[rows[i]];
    const primitive = item === null ||
      (typeof item !== 'object' && typeof item !== 'function');
    if (primitive && properties === undefined) {
      values[i] = cell(item);
      hasValues = true;
      continue;
    }
    for (const key of properties ?? ObjectKeys(item)) {
      if (!columns.has(key)) {
        if (properties !== undefined) continue;
        columns.set(key, []);
        head.push(key);
      }
      if (!primitive && Object.hasOwn(item, key)) {
        columns.get(key)[i] = cell(item[key]);
      }
    }
  }
  const names = ['(index)', ...head];
  const cells = [rows, ...head.map((name) => columns.get(name))];
  if (hasValues) {
    names.push('Values');
    cells.push(values);
  }
  return renderTable(names, cells);
}

function Console(options, stderr, ignoreErrors) {
  if (!new.target) return new Console(options, stderr, ignoreErrors);
  if (!options || typeof options.write === 'function') {
    options = { stdout: options, stderr, ignoreErrors };
  }
  initialize(this, options);
  const names = ObjectKeys(methods);
  for (let i = 0; i < names.length; i++) {
    const method = methods[names[i]];
    defineProperty(this, names[i], {
      value: method.bind(this), writable: true, enumerable: true,
      configurable: true,
    });
  }
}

const globalConsole = {};
initialize(globalConsole, {
  stdout: standardStream(1), stderr: standardStream(2),
});
const names = ObjectKeys(methods);
for (let i = 0; i < names.length; i++) {
  const name = names[i];
  const method = methods[name];
  // Bound, so that `const { log } = console` works; `info` is log itself.
  globalConsole[name] = globalConsole[name] ?? method.bind(globalConsole);
}
globalConsole.info = globalConsole.log;
globalConsole.debug = globalConsole.log;
globalConsole.dirxml = globalConsole.log;
globalConsole.error = globalConsole.warn;
globalConsole.groupCollapsed = globalConsole.group;
globalConsole.Console = Console;

module.exports = globalConsole;
