// util.inspect and util.format as Node 26.15.0 prints (`internal/util/inspect`).
//
// Written for js.node, with Node as the oracle (tests/js/node/runtime/). A
// proxy cannot be told from its target through js.api, so it is inspected as
// its target.
'use strict';

const binding = internalBinding('util');
const { promiseDetails } = binding;

const {
  keys: ObjectKeys, getOwnPropertyNames, getOwnPropertySymbols,
  getOwnPropertyDescriptor, getPrototypeOf: ObjectGetPrototypeOf,
  is: ObjectIs, defineProperty,
} = Object;
const ArrayIsArray = Array.isArray;
const ObjectPrototype = Object.prototype;
const { apply, has: reflectHas } = Reflect;
// uncurry(fn)(self, ...args) is fn.call(self, ...args), with no JS frame.
const uncurry = Function.prototype.bind.bind(Function.prototype.call);
const hasOwn = uncurry(ObjectPrototype.hasOwnProperty);
const propertyIsEnumerable = uncurry(ObjectPrototype.propertyIsEnumerable);
const toTag = uncurry(ObjectPrototype.toString);
const push = uncurry(Array.prototype.push);
const pop = uncurry(Array.prototype.pop);
const join = uncurry(Array.prototype.join);
const includes = uncurry(Array.prototype.includes);
const indexOfArray = uncurry(Array.prototype.indexOf);
const splice = uncurry(Array.prototype.splice);
const sort = uncurry(Array.prototype.sort);
const map = uncurry(Array.prototype.map);
const slice = uncurry(String.prototype.slice);
const indexOf = uncurry(String.prototype.indexOf);
const replace = uncurry(String.prototype.replace);
const startsWith = uncurry(String.prototype.startsWith);
const endsWith = uncurry(String.prototype.endsWith);
const stringIncludes = uncurry(String.prototype.includes);
const split = uncurry(String.prototype.split);
const padStart = uncurry(String.prototype.padStart);
const padEnd = uncurry(String.prototype.padEnd);
const toUpperCase = uncurry(String.prototype.toUpperCase);
const charCodeAt = uncurry(String.prototype.charCodeAt);
const numberToString = uncurry(Number.prototype.toString);
const bigIntToString = uncurry(BigInt.prototype.toString);
const symbolToString = uncurry(Symbol.prototype.toString);
const symbolDescription = uncurry(
  getOwnPropertyDescriptor(Symbol.prototype, 'description').get);
const regExpToString = uncurry(RegExp.prototype.toString);
const regExpExec = uncurry(RegExp.prototype.exec);
const regExpSource = uncurry(
  getOwnPropertyDescriptor(RegExp.prototype, 'source').get);
const regExpTest = (re, text) => regExpExec(re, text) !== null;
const dateGetTime = uncurry(Date.prototype.getTime);
const dateToISOString = uncurry(Date.prototype.toISOString);
const dateToString = uncurry(Date.prototype.toString);
const functionToString = uncurry(Function.prototype.toString);
const errorToString = uncurry(Error.prototype.toString);
const mapEntries = uncurry(Map.prototype.entries);
const setValues = uncurry(Set.prototype.values);
const mapSize = uncurry(getOwnPropertyDescriptor(Map.prototype, 'size').get);
const setSize = uncurry(getOwnPropertyDescriptor(Set.prototype, 'size').get);
const mapNext = uncurry(ObjectGetPrototypeOf(new Map().entries()).next);
const setNext = uncurry(ObjectGetPrototypeOf(new Set().values()).next);
const weakMapHas = uncurry(WeakMap.prototype.has);
const weakSetHas = uncurry(WeakSet.prototype.has);
const { stringify } = JSON;
const { floor, min, max, sqrt, round } = Math;
const MathTrunc = Math.trunc;

const TypedArrayPrototype = ObjectGetPrototypeOf(Uint8Array.prototype);
const typedArrayTag = uncurry(
  getOwnPropertyDescriptor(TypedArrayPrototype, Symbol.toStringTag).get);
const typedArrayLength = uncurry(
  getOwnPropertyDescriptor(TypedArrayPrototype, 'length').get);
const arrayBufferByteLength = uncurry(
  getOwnPropertyDescriptor(ArrayBuffer.prototype, 'byteLength').get);
const dataViewByteLength = uncurry(
  getOwnPropertyDescriptor(DataView.prototype, 'byteLength').get);
const sharedByteLength = typeof SharedArrayBuffer === 'function'
  ? uncurry(getOwnPropertyDescriptor(SharedArrayBuffer.prototype,
                                     'byteLength').get)
  : null;
const boxed = [
  ['Number', Number, uncurry(Number.prototype.valueOf)],
  ['String', String, uncurry(String.prototype.valueOf)],
  ['Boolean', Boolean, uncurry(Boolean.prototype.valueOf)],
  ['Symbol', Symbol, uncurry(Symbol.prototype.valueOf)],
  ['BigInt', BigInt, uncurry(BigInt.prototype.valueOf)],
];

const customSymbol = Symbol.for('nodejs.util.inspect.custom');

const defaultOptions = {
  showHidden: false,
  depth: 2,
  colors: false,
  customInspect: true,
  showProxy: false,
  maxArrayLength: 100,
  maxStringLength: 10000,
  breakLength: 80,
  compact: 3,
  sorted: false,
  getters: false,
  numericSeparator: false,
};

const colorTable = {
  reset: [0, 0], bold: [1, 22], dim: [2, 22], italic: [3, 23],
  underline: [4, 24], blink: [5, 25], inverse: [7, 27], hidden: [8, 28],
  strikethrough: [9, 29], doubleunderline: [21, 24], black: [30, 39],
  red: [31, 39], green: [32, 39], yellow: [33, 39], blue: [34, 39],
  magenta: [35, 39], cyan: [36, 39], white: [37, 39], bgBlack: [40, 49],
  bgRed: [41, 49], bgGreen: [42, 49], bgYellow: [43, 49], bgBlue: [44, 49],
  bgMagenta: [45, 49], bgCyan: [46, 49], bgWhite: [47, 49], framed: [51, 54],
  overlined: [53, 55], gray: [90, 39], redBright: [91, 39],
  greenBright: [92, 39], yellowBright: [93, 39], blueBright: [94, 39],
  magentaBright: [95, 39], cyanBright: [96, 39], whiteBright: [97, 39],
  bgGray: [100, 49], bgRedBright: [101, 49], bgGreenBright: [102, 49],
  bgYellowBright: [103, 49], bgBlueBright: [104, 49],
  bgMagentaBright: [105, 49], bgCyanBright: [106, 49],
  bgWhiteBright: [107, 49],
};
colorTable.grey = colorTable.gray;
const styles = {
  special: 'cyan', number: 'yellow', bigint: 'yellow', boolean: 'yellow',
  undefined: 'grey', null: 'bold', string: 'green', symbol: 'green',
  date: 'magenta', regexp: 'red', module: 'underline',
};

function stylizeColor(text, styleType) {
  const style = styles[styleType];
  if (style !== undefined) {
    const color = colorTable[style];
    if (color !== undefined) {
      return `\u001b[${color[0]}m${text}\u001b[${color[1]}m`;
    }
  }
  return text;
}

function stylizeNoColor(text) {
  return text;
}

const ansi = /\u001b\][^\u0007\u001b]*(?:\u0007|\u001b\\)|[\u001b\u009b][[\]()#;?]*(?:(?:(?:(?:;[-a-zA-Z\d/#&.:=?%@~_]+)*|[a-zA-Z\d]+(?:;[-a-zA-Z\d/#&.:=?%@~_]*)*)?\u0007)|(?:(?:\d{1,4}(?:;\d{0,4})*)?[\dA-PR-TZcf-ntqry=><~]))/g;

function stripVTControlCharacters(text) {
  return replace(text, ansi, '');
}

const zeroWidth = /[\p{Mn}\p{Me}\p{Cf}\u1160-\u11ff]/u;

function isWide(code) {
  return code >= 0x1100 && (
    code <= 0x115f || code === 0x2329 || code === 0x232a ||
    (code >= 0x2e80 && code <= 0x3247 && code !== 0x303f) ||
    (code >= 0x3250 && code <= 0x4dbf) || (code >= 0x4e00 && code <= 0xa4c6) ||
    (code >= 0xa960 && code <= 0xa97c) || (code >= 0xac00 && code <= 0xd7a3) ||
    (code >= 0xf900 && code <= 0xfaff) || (code >= 0xfe10 && code <= 0xfe19) ||
    (code >= 0xfe30 && code <= 0xfe6b) || (code >= 0xff01 && code <= 0xff60) ||
    (code >= 0xffe0 && code <= 0xffe6) || (code >= 0x1b000 && code <= 0x1b001) ||
    (code >= 0x1f200 && code <= 0x1f251) || (code >= 0x1f300 && code <= 0x1f64f) ||
    (code >= 0x20000 && code <= 0x3fffd));
}

// The columns a string takes in a terminal.
function getStringWidth(text, colors = true) {
  if (colors) text = stripVTControlCharacters(text);
  if (regExpTest(/^[\x20-\x7e]*$/, text)) return text.length;
  let width = 0;
  for (const char of text) {
    const code = char.codePointAt(0);
    if (isWide(code)) width += 2;
    else if (code > 0x1f && !(code >= 0x7f && code < 0xa0) &&
             !regExpTest(zeroWidth, char)) width += 1;
  }
  return width;
}

// Strings ---------------------------------------------------------------

const meta = [
  '\\x00', '\\x01', '\\x02', '\\x03', '\\x04', '\\x05', '\\x06', '\\x07',
  '\\b', '\\t', '\\n', '\\x0B', '\\f', '\\r', '\\x0E', '\\x0F',
  '\\x10', '\\x11', '\\x12', '\\x13', '\\x14', '\\x15', '\\x16', '\\x17',
  '\\x18', '\\x19', '\\x1A', '\\x1B', '\\x1C', '\\x1D', '\\x1E', '\\x1F',
];

function quoted(text) {
  let quote = "'";
  if (stringIncludes(text, "'")) {
    if (!stringIncludes(text, '"')) quote = '"';
    else if (!stringIncludes(text, '`') && !stringIncludes(text, '${')) {
      quote = '`';
    }
  }
  let out = '';
  let last = 0;
  const length = text.length;
  for (let i = 0; i < length; i++) {
    const code = charCodeAt(text, i);
    let escaped;
    if (code === 92) escaped = '\\\\';
    else if (quote === "'" && code === 39) escaped = "\\'";
    else if (code < 32) escaped = meta[code];
    else if (code >= 127 && code < 160) {
      escaped = `\\x${toUpperCase(numberToString(code, 16))}`;
    } else if (code >= 0xd800 && code <= 0xdfff) {
      const next = charCodeAt(text, i + 1);
      if (code < 0xdc00 && next >= 0xdc00 && next <= 0xdfff) {
        i++;
        continue;
      }
      escaped = `\\u${numberToString(code, 16)}`;
    } else continue;
    out += slice(text, last, i) + escaped;
    last = i + 1;
  }
  return `${quote}${out}${slice(text, last)}${quote}`;
}

const identifier = /^[a-zA-Z_][a-zA-Z_0-9]*$/;

// Primitives ------------------------------------------------------------

function addSeparator(digits) {
  let out = '';
  let end = digits.length;
  const stop = digits[0] === '-' ? 1 : 0;
  for (; end > stop + 3; end -= 3) out = `_${slice(digits, end - 3, end)}${out}`;
  return slice(digits, 0, end) + out;
}

function addFractionSeparator(digits) {
  let out = '';
  let start = 0;
  for (; start + 3 < digits.length; start += 3) {
    out += `${slice(digits, start, start + 3)}_`;
  }
  return out + slice(digits, start);
}

function formatNumber(stylize, number, separator) {
  if (number === 0) return stylize(ObjectIs(number, -0) ? '-0' : '0', 'number');
  if (!separator) return stylize(`${number}`, 'number');
  const integer = MathTrunc(number);
  const text = `${integer}`;
  if (integer === number) {
    if (!isFinite(number) || stringIncludes(text, 'e')) {
      return stylize(text, 'number');
    }
    return stylize(addSeparator(text), 'number');
  }
  if (number !== number) return stylize(`${number}`, 'number');
  const all = `${number}`;
  const dot = indexOf(all, '.');
  if (dot === -1 || stringIncludes(all, 'e')) return stylize(all, 'number');
  return stylize(
    `${addSeparator(slice(all, 0, dot))}.${addFractionSeparator(slice(all, dot + 1))}`,
    'number');
}

function formatBigInt(stylize, value, separator) {
  const text = bigIntToString(value);
  return stylize(`${separator ? addSeparator(text) : text}n`, 'bigint');
}

function formatPrimitive(stylize, value, ctx) {
  if (typeof value === 'string') {
    let trailer = '';
    if (value.length > ctx.maxStringLength) {
      const remaining = value.length - ctx.maxStringLength;
      value = slice(value, 0, ctx.maxStringLength);
      trailer = `... ${remaining} more character${remaining > 1 ? 's' : ''}`;
    }
    if (ctx.compact !== true && value.length > 16 &&
        value.length > ctx.breakLength - ctx.indentationLvl - 4) {
      const lines = split(value, /(?<=\n)/);
      return join(map(lines, (line) => stylize(quoted(line), 'string')),
                  ` +\n${' '.repeat(ctx.indentationLvl)}`) + trailer;
    }
    return stylize(quoted(value), 'string') + trailer;
  }
  switch (typeof value) {
    case 'number':
      return formatNumber(stylize, value, ctx.numericSeparator);
    case 'bigint':
      return formatBigInt(stylize, value, ctx.numericSeparator);
    case 'boolean':
      return stylize(`${value}`, 'boolean');
    case 'undefined':
      return stylize('undefined', 'undefined');
    default:
      return stylize(symbolToString(value), 'symbol');
  }
}

// Values ----------------------------------------------------------------

function isInstanceof(value, constructor) {
  try {
    return value instanceof constructor;
  } catch {
    return false;
  }
}

// The name of the constructor on the prototype chain; null for none.
function constructorName(object, ctx, recurseTimes, seenProtos = 0) {
  let firstProto;
  const original = object;
  while (object !== null) {
    const descriptor = getOwnPropertyDescriptor(object, 'constructor');
    if (descriptor !== undefined && typeof descriptor.value === 'function' &&
        descriptor.value.name !== '' &&
        isInstanceof(original, descriptor.value)) {
      return `${descriptor.value.name}`;
    }
    object = ObjectGetPrototypeOf(object);
    if (firstProto === undefined) firstProto = object;
  }
  if (firstProto === null) return null;
  const tag = slice(toTag(original), 8, -1);
  if (ctx.depth !== null && recurseTimes > ctx.depth) {
    return `${tag} <Complex prototype>`;
  }
  const inner = seenProtos < 5
    ? constructorName(firstProto, ctx, recurseTimes + 1, seenProtos + 1)
    : null;
  if (inner === null) {
    return `${tag} <${inspect(firstProto, {
      ...ctx, customInspect: false, depth: -1,
    })}>`;
  }
  return `${tag} <${inner}>`;
}

function prefix(constructor, tag, fallback, size = '') {
  if (constructor === null) {
    if (tag !== '' && fallback !== tag) {
      return `[${fallback}${size}: null prototype] [${tag}] `;
    }
    return `[${fallback}${size}: null prototype] `;
  }
  if (tag !== '' && constructor !== tag) {
    return `${constructor}${size} [${tag}] `;
  }
  return `${constructor}${size} `;
}

function isIndex(key) {
  if (!regExpTest(/^(?:0|[1-9][0-9]{0,9})$/, key)) return false;
  return Number(key) < 4294967295;
}

// The keys to show: enumerable ones (all with showHidden), symbols last.
function ownKeys(value, ctx, skipIndexes) {
  let names = ctx.showHidden ? getOwnPropertyNames(value) : ObjectKeys(value);
  const symbols = getOwnPropertySymbols(value);
  const keys = [];
  for (let i = 0; i < names.length; i++) {
    if (!(skipIndexes && isIndex(names[i]))) push(keys, names[i]);
  }
  for (let i = 0; i < symbols.length; i++) {
    if (ctx.showHidden || propertyIsEnumerable(value, symbols[i])) {
      push(keys, symbols[i]);
    }
  }
  return keys;
}

function chainHas(object, prototype) {
  for (let i = 0; object !== null && i < 100; i++) {
    if (object === prototype) return true;
    object = ObjectGetPrototypeOf(object);
  }
  return false;
}

// Whether an object whose tag is `tagName`, with the prototype `proto`, may
// be a `name`: a plain object is only asked when its tag says so.
function may(tagName, proto, name, prototype) {
  return tagName === name || (proto !== ObjectPrototype &&
    (proto === null || chainHas(proto, prototype)));
}

// Whether `value` has the internal slot `probe` needs. Only asked when its
// tag or prototype chain says it may, since a failed probe throws.
function brand(probe, value) {
  try {
    probe(value);
    return true;
  } catch {
    return false;
  }
}

function formatValue(ctx, value, recurseTimes, typedArray) {
  if (typeof value !== 'object' && typeof value !== 'function') {
    return formatPrimitive(ctx.stylize, value, ctx);
  }
  if (value === null) return ctx.stylize('null', 'null');
  if (ctx.customInspect) {
    const custom = value[customSymbol];
    if (typeof custom === 'function' && custom !== inspect &&
        // Not on the prototype object of a class with a custom inspect.
        getOwnPropertyDescriptor(value, 'constructor')?.value?.prototype !== value) {
      const depth = ctx.depth === null ? null : ctx.depth - recurseTimes;
      const options = userOptions(ctx);
      options.depth = depth;
      const result = apply(custom, value, [depth, options, inspect]);
      if (result !== value) {
        if (typeof result !== 'string') {
          return formatValue(ctx, result, recurseTimes);
        }
        return replace(result, /\n/g, `\n${' '.repeat(ctx.indentationLvl)}`);
      }
    }
  }
  if (includes(ctx.seen, value)) {
    let index = 1;
    if (ctx.circular === undefined) {
      ctx.circular = new Map([[value, index]]);
    } else {
      index = ctx.circular.get(value);
      if (index === undefined) {
        index = ctx.circular.size + 1;
        ctx.circular.set(value, index);
      }
    }
    return ctx.stylize(`[Circular *${index}]`, 'special');
  }
  return formatRaw(ctx, value, recurseTimes, typedArray);
}

function userOptions(ctx) {
  const options = {
    stylize: ctx.stylize,
    showHidden: ctx.showHidden,
    depth: ctx.depth,
    colors: ctx.colors,
    customInspect: ctx.customInspect,
    showProxy: ctx.showProxy,
    maxArrayLength: ctx.maxArrayLength,
    maxStringLength: ctx.maxStringLength,
    breakLength: ctx.breakLength,
    compact: ctx.compact,
    sorted: ctx.sorted,
    getters: ctx.getters,
    numericSeparator: ctx.numericSeparator,
  };
  return options;
}

// Deeper than this, a value is shown as Node shows one that ran out of stack
// (Node's limit is its stack; here each level's text is a copy of the one
// below, so depth costs memory as its square).
const kMaxLevels = 1000;

function interrupted(ctx, constructor) {
  return ctx.stylize(
    `[${constructor ?? 'Object'}: Inspection interrupted prematurely ` +
    'because the maximum call stack size was exceeded. ]', 'special');
}

const kObject = 0;
const kArray = 1;
const kArrayExtras = 2;

function functionBase(value, constructor, tag) {
  let type = 'Function';
  const own = toTag(value);
  if (own === '[object GeneratorFunction]') type = 'GeneratorFunction';
  else if (own === '[object AsyncFunction]') type = 'AsyncFunction';
  else if (own === '[object AsyncGeneratorFunction]') {
    type = 'AsyncGeneratorFunction';
  }
  const source = functionToString(value);
  if (startsWith(source, 'class') && regExpTest(/^class[\s{]/, source)) {
    const name = (hasOwn(value, 'name') && value.name) || '(anonymous)';
    let base = `class ${name}`;
    if (constructor !== type && constructor !== null) base += ` [${constructor}]`;
    if (tag !== '' && constructor !== tag) base += ` [${tag}]`;
    if (constructor !== null) {
      const parent = ObjectGetPrototypeOf(value)?.name;
      if (parent) base += ` extends ${parent}`;
    } else {
      base += ' extends [null prototype]';
    }
    // Node's `[class A]` does not name the class's own constructor.
    return `[${replace(base, ' [Function]', '')}]`;
  }
  let base = `[${type}`;
  if (constructor === null) base += ' (null prototype)';
  const name = value.name;
  if (name === '' || name === undefined) base += ' (anonymous)';
  else base += `: ${name}`;
  base += ']';
  if (constructor !== type && constructor !== null) base += ` ${constructor}`;
  if (tag !== '' && constructor !== tag) base += ` [${tag}]`;
  return base;
}

function formatRaw(ctx, value, recurseTimes, typedArray) {
  let constructor = constructorName(value, ctx, recurseTimes);
  let tag = value[Symbol.toStringTag];
  if (typeof tag !== 'string' || (tag !== '' &&
      (ctx.showHidden ? hasOwn(value, Symbol.toStringTag)
        : propertyIsEnumerable(value, Symbol.toStringTag)))) {
    tag = '';
  }
  const proto = ObjectGetPrototypeOf(value);
  const tagName = slice(toTag(value), 8, -1);
  let base = '';
  // No closure is made in this function: it would hold this call's variables,
  // the strings of the levels below among them, until a garbage collection.
  let formatter = formatNothing;
  let details;
  let braces;
  let extras = kObject;
  let keys;
  let keysDone = false;

  if (ArrayIsArray(value)) {
    const head = (constructor !== 'Array' || tag !== '')
      ? `${prefix(constructor, tag, 'Array', `(${value.length})`)}[` : '[';
    braces = [head, ']'];
    keys = ownKeys(value, ctx, true);
    if (value.length === 0 && keys.length === 0) return `${head}]`;
    extras = kArrayExtras;
    formatter = formatArray;
  } else if (typeof value === 'function') {
    base = functionBase(value, constructor, tag);
    keys = ownKeys(value, ctx, false);
    if (keys.length === 0) return ctx.stylize(base, 'special');
    braces = [`{`, '}'];
  } else if (may(tagName, proto, 'Set', Set.prototype) && brand(setSize, value)) {
    const size = setSize(value);
    const head = prefix(constructor, tag, 'Set', `(${size})`);
    braces = [`${head}{`, '}'];
    keys = ownKeys(value, ctx, false);
    if (size === 0 && keys.length === 0) return `${head}{}`;
    formatter = formatSet;
  } else if (may(tagName, proto, 'Map', Map.prototype) && brand(mapSize, value)) {
    const size = mapSize(value);
    const head = prefix(constructor, tag, 'Map', `(${size})`);
    braces = [`${head}{`, '}'];
    keys = ownKeys(value, ctx, false);
    if (size === 0 && keys.length === 0) return `${head}{}`;
    formatter = formatMap;
  } else if (typedArrayTag(value) !== undefined) {
    const kind = typedArrayTag(value);
    const length = typedArrayLength(value);
    const head = prefix(constructor, tag, kind, `(${length})`);
    braces = [`${head}[`, ']'];
    keys = ownKeys(value, ctx, true);
    if (length === 0 && keys.length === 0 && !ctx.showHidden) return `${head}]`;
    extras = kArrayExtras;
    formatter = formatTypedArray;
  } else if (tagName === 'Map Iterator' || tagName === 'Set Iterator') {
    // Its entries cannot be seen without consuming them.
    braces = [tagName === 'Map Iterator' ? '[Map Entries] {' : '[Set Iterator] {',
      '}'];
    keys = ownKeys(value, ctx, false);
  } else {
    keys = ownKeys(value, ctx, false);
    braces = ['{', '}'];
    if (constructor === 'Object') {
      if (tagName === 'Arguments') braces = ['[Arguments] {', '}'];
      else if (tag !== '') {
        braces = [`${prefix(constructor, tag, 'Object')}{`, '}'];
      }
    } else if (tagName === 'Module' && constructor === null) {
      braces = ['[Module: null prototype] {', '}'];
    } else {
      braces = [`${prefix(constructor, tag, 'Object')}{`, '}'];
    }
    const kind = classify(value, tagName, proto);
    if (kind !== null) {
      switch (kind.kind) {
        case 'regexp': {
          base = regExpToString(
            constructor !== null ? value : new RegExp(value));
          const head = prefix(constructor, tag, 'RegExp');
          if (head !== 'RegExp ') base = `${head}${base}`;
          if (!ctx.showHidden) keys = withoutLastIndex(keys);
          if (keys.length === 0 ||
              (recurseTimes > ctx.depth && ctx.depth !== null)) {
            return ctx.stylize(base, 'regexp');
          }
          base = ctx.stylize(base, 'regexp');
          braces = ['{', '}'];
          break;
        }
        case 'date': {
          base = dateGetTime(value) !== dateGetTime(value)
            ? dateToString(value) : dateToISOString(value);
          const head = prefix(constructor, tag, 'Date');
          if (head !== 'Date ') base = `${head}${base}`;
          if (keys.length === 0) return ctx.stylize(base, 'date');
          base = ctx.stylize(base, 'date');
          braces = ['{', '}'];
          break;
        }
        case 'error': {
          base = formatError(value, constructor, tag, ctx, keys);
          if (keys.length === 0) return base;
          braces = ['{', '}'];
          break;
        }
        case 'arraybuffer': {
          const name = kind.name;
          const head = prefix(constructor, tag, name);
          if (typedArray === undefined) formatter = formatArrayBuffer;
          else if (keys.length === 0) {
            return `${head}{ byteLength: ${formatNumber(
              ctx.stylize, kind.length, false)} }`;
          }
          braces = [`${head}{`, '}'];
          push(keys, 'byteLength');
          break;
        }
        case 'dataview':
          braces = [`${prefix(constructor, tag, 'DataView')}{`, '}'];
          push(keys, 'byteLength', 'byteOffset', 'buffer');
          break;
        case 'promise':
          braces = [`${prefix(constructor, tag, 'Promise')}{`, '}'];
          details = kind.details;
          formatter = formatPromise;
          break;
        case 'weakset':
        case 'weakmap': {
          const name = kind.kind === 'weakset' ? 'WeakSet' : 'WeakMap';
          braces = [`${prefix(constructor, tag, name)}{`, '}'];
          formatter = formatWeak;
          break;
        }
        default: {
          // A boxed primitive.
          const primitive = kind.value;
          let head = `[${kind.name}`;
          if (constructor !== kind.name) {
            head += constructor === null
              ? ' (null prototype)' : ` (${constructor})`;
          }
          base = `${head}: ${formatPrimitive(stylizeNoColor, primitive, {
            ...ctx, compact: true, indentationLvl: 0,
          })}]`;
          if (tag !== '' && tag !== constructor) base += ` [${tag}]`;
          if (kind.name === 'String') {
            keys = withoutCharacters(keys);
          }
          if (keys.length === 0) return ctx.stylize(base, kind.style);
          base = ctx.stylize(base, kind.style);
          braces = ['{', '}'];
        }
      }
    } else if (keys.length === 0 && extras === kObject &&
               (tagName !== 'Map Iterator') &&
               // Node formats a namespace without this shortcut: `{  }`.
               !(tagName === 'Module' && constructor === null)) {
      return `${braces[0]}}`;
    }
  }

  if (recurseTimes > ctx.depth && ctx.depth !== null) {
    let name = constructor === null ? 'Object: null prototype' : constructor;
    if (ArrayIsArray(value) && constructor === 'Array') name = 'Array';
    return ctx.stylize(`[${name}]`, 'special');
  }
  if (recurseTimes >= kMaxLevels) return interrupted(ctx, constructor);
  recurseTimes += 1;
  push(ctx.seen, value);
  ctx.currentDepth = recurseTimes;
  let output;
  try {
    output = formatter === formatPromise
      ? formatPromise(ctx, details, recurseTimes)
      : formatter(ctx, value, recurseTimes);
    for (let i = 0; i < keys.length; i++) {
      push(output, formatProperty(ctx, value, recurseTimes, keys[i], extras));
    }
  } catch (error) {
    if (!(error instanceof RangeError) ||
        error.message !== 'Maximum call stack size exceeded') {
      throw error;
    }
    pop(ctx.seen);
    return interrupted(ctx, constructor);
  }
  if (ctx.circular !== undefined) {
    const index = ctx.circular.get(value);
    if (index !== undefined) {
      const reference = ctx.stylize(`<ref *${index}>`, 'special');
      if (ctx.compact !== true) {
        base = base === '' ? reference : `${reference} ${base}`;
      } else {
        braces[0] = `${reference} ${braces[0]}`;
      }
    }
  }
  pop(ctx.seen);
  if (ctx.sorted) {
    const comparator = ctx.sorted === true ? undefined : ctx.sorted;
    if (extras === kObject) sort(output, comparator);
    else if (keys.length > 1) {
      const sorted = sort(output.slice(output.length - keys.length), comparator);
      splice(output, output.length - keys.length, keys.length, ...sorted);
    }
  }
  const combined = reduceToSingleString(
    ctx, output, base, braces, extras, recurseTimes, value);
  const budget = ctx.budget[ctx.indentationLvl] || 0;
  const total = budget + combined.length;
  ctx.budget[ctx.indentationLvl] = total;
  if (total > 2 ** 27) ctx.depth = -1;
  return combined;
}

function classify(value, tagName, proto) {
  if (tagName === 'Error' || isInstanceof(value, Error)) return { kind: 'error' };
  if (may(tagName, proto, 'RegExp', RegExp.prototype) && brand(regExpSource, value) &&
      value !== RegExp.prototype) {
    return { kind: 'regexp' };
  }
  if (may(tagName, proto, 'Date', Date.prototype) && brand(dateGetTime, value)) {
    return { kind: 'date' };
  }
  if (may(tagName, proto, 'Promise', Promise.prototype)) {
    const details = promiseDetails(value);
    if (details !== undefined) return { kind: 'promise', details };
  }
  if (may(tagName, proto, 'WeakSet', WeakSet.prototype) &&
      brand((x) => weakSetHas(x, {}), value)) return { kind: 'weakset' };
  if (may(tagName, proto, 'WeakMap', WeakMap.prototype) &&
      brand((x) => weakMapHas(x, {}), value)) return { kind: 'weakmap' };
  if (may(tagName, proto, 'ArrayBuffer', ArrayBuffer.prototype) &&
      brand(arrayBufferByteLength, value)) {
    return {
      kind: 'arraybuffer', name: 'ArrayBuffer',
      length: arrayBufferByteLength(value),
    };
  }
  if (sharedByteLength !== null &&
      may(tagName, proto, 'SharedArrayBuffer', SharedArrayBuffer.prototype) &&
      brand(sharedByteLength, value)) {
    return {
      kind: 'arraybuffer', name: 'SharedArrayBuffer',
      length: sharedByteLength(value),
    };
  }
  if (may(tagName, proto, 'DataView', DataView.prototype) && brand(dataViewByteLength, value)) {
    return { kind: 'dataview' };
  }
  for (let i = 0; i < boxed.length; i++) {
    const [name, type, valueOf] = boxed[i];
    if (may(tagName, proto, name, type.prototype) && brand(valueOf, value)) {
      return {
        kind: 'boxed', name, value: valueOf(value),
        style: name.toLowerCase(),
      };
    }
  }
  return null;
}

const formatNothing = () => [];
const formatWeak = (ctx) => [ctx.stylize('<items unknown>', 'special')];
const notLastIndex = (key) => key !== 'lastIndex';
const withoutLastIndex = (keys) => keys.filter(notLastIndex);
// A boxed string's characters and length are not shown as properties.
const notCharacter = (key) =>
  typeof key !== 'string' || (!isIndex(key) && key !== 'length');
const withoutCharacters = (keys) => keys.filter(notCharacter);

function formatPromise(ctx, [state, result], recurseTimes) {
  if (state === 'pending') return [ctx.stylize('<pending>', 'special')];
  ctx.indentationLvl += 2;
  const text = formatValue(ctx, result, recurseTimes);
  ctx.indentationLvl -= 2;
  return [state === 'rejected'
    ? `${ctx.stylize('<rejected>', 'special')} ${text}` : text];
}

// Errors ----------------------------------------------------------------

function stackString(error, ctx) {
  try {
    const stack = error.stack;
    if (!stack) return errorToString(error);
    if (typeof stack === 'string') return stack;
    // A stack that Error.prepareStackTrace made something else: Node shows
    // the error's text and then the value, one entry a line.
    // (Node indents its lines by the nesting once more than other values.)
    const pad = `\n${' '.repeat(4 + (ctx ? ctx.indentationLvl : 0))}`;
    const shown = replace(inspect(stack, { compact: false }), /\n/g, pad);
    return `${errorToString(error)}\n    ${shown}`;
  } catch {
    // An error whose text holds itself, say.
    return toTag(error);
  }
}

function formatError(error, constructor, tag, ctx, keys) {
  const name = typeof error.name === 'string' ? error.name : 'Error';
  let stack = stackString(error, ctx);
  if (!ctx.showHidden && keys.length !== 0) {
    for (const key of ['name', 'message', 'stack']) {
      const index = indexOfArray(keys, key);
      if (index !== -1 && typeof error[key] === 'string' &&
          stringIncludes(stack, error[key])) {
        splice(keys, index, 1);
      }
    }
  }
  // Node's own errors name their code in the header of their stack.
  const code = error.code;
  if (typeof code === 'string' && startsWith(code, 'ERR_') &&
      startsWith(stack, `${name}: `) &&
      startsWith(`${error}`, `${name} [${code}]`)) {
    stack = `${name} [${code}]${slice(stack, name.length)}`;
  }
  if (hasOwn(error, 'cause') && !includes(keys, 'cause')) push(keys, 'cause');
  if (hasOwn(error, 'errors') && ArrayIsArray(error.errors) &&
      !includes(keys, 'errors')) {
    push(keys, 'errors');
  }
  // `class X extends Error` shows as `X [Error]`.
  const length = name.length;
  if (constructor === null ||
      (endsWith(name, 'Error') && !endsWith(constructor, 'Error') &&
       startsWith(stack, name) && (stack.length === length ||
       stack[length] === ':' || stack[length] === '\n'))) {
    if (constructor === null) {
      const head = stringIncludes(stack, name) ? name : 'Error';
      const rest = startsWith(stack, name) ? slice(stack, length) : `: ${stack}`;
      stack = `[${head}: null prototype]${rest}`;
    } else {
      stack = `${constructor} [${name}]${slice(stack, length)}`;
    }
  }
  if (tag !== '' && constructor !== tag && !stringIncludes(stack, `[${tag}]`)) {
    const at = indexOf(stack, ':');
    if (at !== -1) stack = `${slice(stack, 0, at)} [${tag}]${slice(stack, at)}`;
  }
  let position = 0;
  const message = error.message;
  if (typeof message === 'string' && message !== '') {
    const found = indexOf(stack, message);
    if (found !== -1) position = found + message.length;
  }
  if (indexOf(stack, '\n    at', position) === -1 &&
      stack !== '[object Error]') {
    stack = `[${stack}]`;
  }
  if (ctx.indentationLvl !== 0) {
    stack = replace(stack, /\n/g, `\n${' '.repeat(ctx.indentationLvl)}`);
  }
  return stack;
}

// Containers ------------------------------------------------------------

function remainingText(count) {
  return `... ${count} more item${count > 1 ? 's' : ''}`;
}

function formatArray(ctx, value, recurseTimes) {
  const length = value.length;
  const limit = min(max(0, ctx.maxArrayLength), length);
  const output = [];
  let index = 0;
  while (index < length && output.length < limit) {
    const descriptor = getOwnPropertyDescriptor(value, index);
    if (descriptor === undefined) {
      // A run of holes is one entry.
      let next = index + 1;
      while (next < length && !hasOwn(value, next)) next++;
      const holes = next - index;
      push(output, ctx.stylize(
        `<${holes} empty item${holes > 1 ? 's' : ''}>`, 'undefined'));
      index = next;
      continue;
    }
    const item = descriptor.value;
    if (typeof item === 'number') {
      push(output, formatNumber(ctx.stylize, item, ctx.numericSeparator));
    } else if (typeof item === 'string' || typeof item === 'boolean') {
      ctx.indentationLvl += 2;
      push(output, formatPrimitive(ctx.stylize, item, ctx));
      ctx.indentationLvl -= 2;
    } else {
      push(output, formatProperty(
        ctx, value, recurseTimes, index, kArray, descriptor));
    }
    index++;
  }
  if (index < length) push(output, remainingText(length - index));
  return output;
}

function formatTypedArray(ctx, value, recurseTimes) {
  const length = typedArrayLength(value);
  const limit = min(max(0, ctx.maxArrayLength), length);
  const output = [];
  for (let i = 0; i < limit; i++) {
    const item = value[i];
    push(output, typeof item === 'bigint'
      ? formatBigInt(ctx.stylize, item, ctx.numericSeparator)
      : formatNumber(ctx.stylize, item, ctx.numericSeparator));
  }
  if (limit < length) push(output, remainingText(length - limit));
  if (ctx.showHidden) {
    ctx.indentationLvl += 2;
    for (const key of ['BYTES_PER_ELEMENT', 'length', 'byteLength',
                       'byteOffset', 'buffer']) {
      const text = formatValue(ctx, value[key], recurseTimes, true);
      push(output, `[${key}]: ${text}`);
    }
    ctx.indentationLvl -= 2;
  }
  return output;
}

function formatSet(ctx, value, recurseTimes) {
  const size = setSize(value);
  const limit = min(max(0, ctx.maxArrayLength), size);
  const output = [];
  const iterator = setValues(value);
  ctx.indentationLvl += 2;
  for (let i = 0; i < limit; i++) {
    push(output, formatValue(ctx, setNext(iterator).value, recurseTimes));
  }
  if (limit < size) push(output, remainingText(size - limit));
  ctx.indentationLvl -= 2;
  return output;
}

function formatMap(ctx, value, recurseTimes) {
  const size = mapSize(value);
  const limit = min(max(0, ctx.maxArrayLength), size);
  const output = [];
  const iterator = mapEntries(value);
  ctx.indentationLvl += 2;
  for (let i = 0; i < limit; i++) {
    const [key, item] = mapNext(iterator).value;
    push(output, `${formatValue(ctx, key, recurseTimes)} => ` +
                 `${formatValue(ctx, item, recurseTimes)}`);
  }
  if (limit < size) push(output, remainingText(size - limit));
  ctx.indentationLvl -= 2;
  return output;
}

function formatArrayBuffer(ctx, value) {
  let bytes;
  try {
    bytes = new Uint8Array(value);
  } catch {
    return [ctx.stylize('(detached)', 'special')];
  }
  const shown = min(max(0, ctx.maxArrayLength), bytes.length);
  let text = '';
  for (let i = 0; i < shown; i++) {
    const byte = bytes[i];
    text += `${i ? ' ' : ''}${byte < 16 ? '0' : ''}${numberToString(byte, 16)}`;
  }
  const rest = bytes.length - shown;
  if (rest > 0) text += ` ... ${rest} more byte${rest > 1 ? 's' : ''}`;
  return [`${ctx.stylize('[Uint8Contents]', 'special')}: <${text}>`];
}

function formatKey(ctx, key, descriptor) {
  if (typeof key === 'symbol') {
    const description = symbolDescription(key);
    const text = description === undefined ? 'Symbol()'
      : `Symbol(${description})`;
    const shown = ctx.stylize(text, 'symbol');
    return descriptor.enumerable === false ? `[${shown}]` : shown;
  }
  if (key === '__proto__') return "['__proto__']";
  if (descriptor.enumerable === false) return `[${key}]`;
  if (regExpTest(identifier, key)) return ctx.stylize(key, 'name');
  return ctx.stylize(quoted(key), 'string');
}

function formatProperty(ctx, value, recurseTimes, key, type, known) {
  let name;
  let text;
  let extra = ' ';
  let descriptor = known ?? getOwnPropertyDescriptor(value, key);
  if (descriptor === undefined) {
    // `byteLength` and the like of an ArrayBuffer: an inherited getter.
    descriptor = { value: value[key], enumerable: false };
  }
  if (descriptor.value !== undefined || !descriptor.get && !descriptor.set) {
    const diff = ctx.compact !== true || type !== kObject ? 2 : 3;
    ctx.indentationLvl += diff;
    text = formatValue(ctx, descriptor.value, recurseTimes);
    if (diff === 3 && ctx.breakLength < getStringWidth(text, ctx.colors)) {
      extra = `\n${' '.repeat(ctx.indentationLvl)}`;
    }
    ctx.indentationLvl -= diff;
  } else if (descriptor.get !== undefined) {
    const label = descriptor.set !== undefined ? 'Getter/Setter' : 'Getter';
    const wanted = ctx.getters === true ||
      (ctx.getters === 'get' && descriptor.set === undefined) ||
      (ctx.getters === 'set' && descriptor.set !== undefined);
    if (ctx.getters && wanted) {
      try {
        const got = apply(descriptor.get, value, []);
        ctx.indentationLvl += 2;
        if (got === null) {
          text = `${ctx.stylize(`[${label}:`, 'special')} ${
            ctx.stylize('null', 'null')}${ctx.stylize(']', 'special')}`;
        } else if (typeof got === 'object') {
          text = `${ctx.stylize(`[${label}]`, 'special')} ${
            formatValue(ctx, got, recurseTimes)}`;
        } else {
          const primitive = formatPrimitive(ctx.stylize, got, ctx);
          text = `${ctx.stylize(`[${label}:`, 'special')} ${primitive}${
            ctx.stylize(']', 'special')}`;
        }
        ctx.indentationLvl -= 2;
      } catch (error) {
        const reason = `<Inspection threw (${
          formatValue(ctx, error, recurseTimes)})>`;
        text = `${ctx.stylize(`[${label}:`, 'special')} ${reason}${
          ctx.stylize(']', 'special')}`;
      }
    } else {
      text = ctx.stylize(`[${label}]`, 'special');
    }
  } else if (descriptor.set !== undefined) {
    text = ctx.stylize('[Setter]', 'special');
  } else {
    text = ctx.stylize('undefined', 'undefined');
  }
  if (type === kArray) return text;
  name = formatKey(ctx, key, descriptor);
  return `${name}:${extra}${text}`;
}

// Layout ----------------------------------------------------------------

function groupArrayElements(ctx, output, value) {
  let totalLength = 0;
  let maxLength = 0;
  let i = 0;
  let outputLength = output.length;
  if (ctx.maxArrayLength < output.length) {
    // The "more items" line is not part of the table.
    outputLength--;
  }
  const separatorSpace = 2;
  const widths = [];
  for (; i < outputLength; i++) {
    const length = getStringWidth(output[i], ctx.colors);
    push(widths, length);
    if (maxLength < length) maxLength = length;
    totalLength += length + separatorSpace;
  }
  const actualMax = maxLength + separatorSpace;
  if (actualMax * 3 + ctx.indentationLvl < ctx.breakLength &&
      (totalLength / actualMax > 5 || maxLength <= 6)) {
    const approxCharHeights = 2.5;
    const averageBias = sqrt(actualMax - totalLength / output.length);
    const biasedMax = max(actualMax - 3 - averageBias, 1);
    const columns = min(
      round(sqrt(approxCharHeights * biasedMax * outputLength) / biasedMax),
      floor((ctx.breakLength - ctx.indentationLvl) / actualMax),
      ctx.compact * 4,
      15);
    if (columns <= 1) return output;
    const table = [];
    const widest = [];
    for (let column = 0; column < columns; column++) {
      let longest = 0;
      for (let j = column; j < output.length; j += columns) {
        if (widths[j] > longest) longest = widths[j];
      }
      push(widest, longest + separatorSpace);
    }
    let order = padStart;
    if (value !== undefined) {
      for (let j = 0; j < output.length; j++) {
        if (typeof value[j] !== 'number' && typeof value[j] !== 'bigint') {
          order = padEnd;
          break;
        }
      }
    }
    for (let start = 0; start < outputLength; start += columns) {
      const end = min(start + columns, outputLength);
      let line = '';
      let j = start;
      for (; j < end - 1; j++) {
        const width = widest[j - start] + output[j].length - widths[j];
        line += order(`${output[j]}, `, width, ' ');
      }
      if (order === padStart) {
        const width = widest[j - start] + output[j].length - widths[j] - 2;
        line += padStart(output[j], width, ' ');
      } else {
        line += output[j];
      }
      push(table, line);
    }
    if (ctx.maxArrayLength < output.length) push(table, output[outputLength]);
    output = table;
  }
  return output;
}

function isBelowBreakLength(ctx, output, start, base) {
  let total = output.length + start;
  if (total + output.length > ctx.breakLength) return false;
  for (let i = 0; i < output.length; i++) {
    total += ctx.colors
      ? stripVTControlCharacters(output[i]).length : output[i].length;
    if (total > ctx.breakLength) return false;
  }
  return base === '' || !stringIncludes(base, '\n');
}

function reduceToSingleString(
  ctx, output, base, braces, extras, recurseTimes, value) {
  if (ctx.compact !== true) {
    if (typeof ctx.compact === 'number' && ctx.compact >= 1) {
      const entries = output.length;
      if (extras === kArrayExtras && entries > 6) {
        output = groupArrayElements(ctx, output, value);
      }
      if (ctx.currentDepth - recurseTimes < ctx.compact &&
          entries === output.length) {
        const start = output.length + ctx.indentationLvl +
          braces[0].length + base.length + 10;
        if (isBelowBreakLength(ctx, output, start, base)) {
          const joined = join(output, ', ');
          if (!stringIncludes(joined, '\n')) {
            return `${base ? `${base} ` : ''}${braces[0]} ${joined} ` +
                   `${braces[1]}`;
          }
        }
      }
    }
    const indentation = `\n${' '.repeat(ctx.indentationLvl)}`;
    return `${base ? `${base} ` : ''}${braces[0]}${indentation}  ${
      join(output, `,${indentation}  `)}${indentation}${braces[1]}`;
  }
  if (isBelowBreakLength(ctx, output, 0, base)) {
    return `${braces[0]}${base ? ` ${base}` : ''} ${join(output, ', ')} ` +
           braces[1];
  }
  const indentation = ' '.repeat(ctx.indentationLvl);
  const start = base === '' && braces[0].length === 1
    ? ' ' : `${base ? ` ${base}` : ''}\n${indentation}  `;
  return `${braces[0]}${start}${join(output, `,\n${indentation}  `)} ${braces[1]}`;
}

// Entry points ----------------------------------------------------------

function inspect(value, options) {
  const ctx = {
    budget: {},
    indentationLvl: 0,
    seen: [],
    circular: undefined,
    currentDepth: 0,
    stylize: stylizeNoColor,
  };
  const names = ObjectKeys(defaultOptions);
  for (let i = 0; i < names.length; i++) ctx[names[i]] = defaultOptions[names[i]];
  if (arguments.length > 2) {
    // The old form: (value, showHidden, depth, colors).
    if (arguments[2] !== undefined) ctx.depth = arguments[2];
    if (arguments[3] !== undefined) ctx.colors = arguments[3];
  }
  if (typeof options === 'boolean') {
    ctx.showHidden = options;
  } else if (options) {
    const keys = ObjectKeys(options);
    for (let i = 0; i < keys.length; i++) {
      const key = keys[i];
      if (hasOwn(defaultOptions, key) || key === 'stylize') {
        ctx[key] = options[key];
      } else if (ctx.userOptions === undefined) {
        ctx.userOptions = options;
      }
    }
  }
  if (ctx.colors) ctx.stylize = stylizeColor;
  if (ctx.maxArrayLength === null) ctx.maxArrayLength = Infinity;
  if (ctx.maxStringLength === null) ctx.maxStringLength = Infinity;
  return formatValue(ctx, value, 0);
}

defineProperty(inspect, 'custom', { value: customSymbol });
defineProperty(inspect, 'defaultOptions', {
  get() {
    return defaultOptions;
  },
  set(options) {
    if (options === null || typeof options !== 'object') {
      const { codes } = require('internal/errors');
      throw new codes.ERR_INVALID_ARG_TYPE('options', 'object', options);
    }
    Object.assign(defaultOptions, options);
  },
});
inspect.colors = colorTable;
inspect.styles = styles;

// util.format -----------------------------------------------------------

const builtinNames = new Set(
  getOwnPropertyNames(globalThis).filter((key) => regExpTest(/^[A-Z]/, key)));

// Whether `%s` shows an object with inspect rather than with its toString.
function hasBuiltinToString(value) {
  const primitive = value[Symbol.toPrimitive];
  if (typeof primitive === 'function' &&
      primitive !== Date.prototype[Symbol.toPrimitive]) return false;
  if (typeof value.toString !== 'function') return true;
  if (hasOwn(value, 'toString')) return false;
  let pointer = value;
  do {
    pointer = ObjectGetPrototypeOf(pointer);
    if (pointer === null) return true;
  } while (!hasOwn(pointer, 'toString'));
  const descriptor = getOwnPropertyDescriptor(pointer, 'constructor');
  return descriptor !== undefined &&
    typeof descriptor.value === 'function' &&
    builtinNames.has(descriptor.value.name);
}

function formatWithOptions(options, args) {
  const first = args[0];
  let text = '';
  let used = 0;
  if (typeof first === 'string') {
    if (args.length === 1) return first;
    let last = 0;
    let next = 1;
    for (let i = 0; i < first.length - 1; i++) {
      if (charCodeAt(first, i) !== 37) continue;
      const code = first[i + 1];
      let piece;
      if (code === '%') {
        text += slice(first, last, i + 1);
        last = i + 2;
        i++;
        continue;
      }
      if (next === args.length) continue;
      const argument = args[next];
      switch (code) {
        case 's':
          if (typeof argument === 'number') {
            piece = formatNumber(stylizeNoColor, argument, false);
          } else if (typeof argument === 'bigint') {
            piece = formatBigInt(stylizeNoColor, argument, false);
          } else if (typeof argument !== 'object' || argument === null ||
                     !hasBuiltinToString(argument)) {
            piece = String(argument);
          } else {
            piece = inspect(argument, {
              ...options, depth: 0, colors: false, compact: 3,
            });
          }
          break;
        case 'd':
          if (typeof argument === 'bigint') {
            piece = formatBigInt(stylizeNoColor, argument, false);
          } else if (typeof argument === 'symbol') {
            piece = 'NaN';
          } else {
            piece = formatNumber(stylizeNoColor, Number(argument), false);
          }
          break;
        case 'i':
          if (typeof argument === 'bigint') {
            piece = formatBigInt(stylizeNoColor, argument, false);
          } else if (typeof argument === 'symbol') {
            piece = 'NaN';
          } else {
            piece = formatNumber(stylizeNoColor, parseInt(argument), false);
          }
          break;
        case 'f':
          piece = typeof argument === 'symbol'
            ? 'NaN'
            : formatNumber(stylizeNoColor, parseFloat(argument), false);
          break;
        case 'j':
          try {
            piece = stringify(argument);
          } catch (error) {
            if (error instanceof TypeError &&
                stringIncludes(error.message, 'circular')) {
              piece = '[Circular]';
            } else {
              throw error;
            }
          }
          break;
        case 'o':
          piece = inspect(argument, {
            ...options, showHidden: true, showProxy: true, depth: 4,
          });
          break;
        case 'O':
          piece = inspect(argument, options);
          break;
        case 'c':
          piece = '';
          break;
        default:
          continue;
      }
      text += slice(first, last, i) + piece;
      last = i + 2;
      i++;
      next++;
    }
    text += slice(first, last);
    used = next;
  }
  for (let i = used; i < args.length; i++) {
    const value = args[i];
    if (i > 0) text += ' ';
    text += typeof value === 'string'
      ? value
      : inspect(value, { ...options, breakLength: options?.breakLength ?? 80 });
  }
  return text;
}

module.exports = {
  inspect,
  formatWithOptions,
  stripVTControlCharacters,
  getStringWidth,
  quoted,
  colorTable,
  customSymbol,
};
