// Keypresses from what a terminal sends (`emitKeypressEvents`): 'keypress'
// events with the text and a key `{ sequence, name, ctrl, meta, shift, code }`,
// as Node names them.
'use strict';

const { StringDecoder } = require('string_decoder');

const { Symbol } = globalThis;

const kDecoder = Symbol('kDecoder');
const kParser = Symbol('kParser');
const ESC = '\x1b';

// The names of the sequences after `ESC`, by their code without modifiers.
const names = {
  __proto__: null,
  OP: 'f1', OQ: 'f2', OR: 'f3', OS: 'f4',
  '[P': 'f1', '[Q': 'f2', '[R': 'f3', '[S': 'f4',
  '[11~': 'f1', '[12~': 'f2', '[13~': 'f3', '[14~': 'f4',
  '[[A': 'f1', '[[B': 'f2', '[[C': 'f3', '[[D': 'f4', '[[E': 'f5',
  '[15~': 'f5', '[17~': 'f6', '[18~': 'f7', '[19~': 'f8', '[20~': 'f9',
  '[21~': 'f10', '[23~': 'f11', '[24~': 'f12',
  '[A': 'up', '[B': 'down', '[C': 'right', '[D': 'left', '[E': 'clear',
  '[F': 'end', '[H': 'home',
  OA: 'up', OB: 'down', OC: 'right', OD: 'left', OE: 'clear', OF: 'end',
  OH: 'home',
  '[1~': 'home', '[2~': 'insert', '[3~': 'delete', '[4~': 'end',
  '[5~': 'pageup', '[6~': 'pagedown', '[[5~': 'pageup', '[[6~': 'pagedown',
  '[7~': 'home', '[8~': 'end', '[200~': 'paste-start',
  '[201~': 'paste-end',
};
// Sequences whose form says that a modifier is held.
const shifted = {
  __proto__: null,
  '[a': 'up', '[b': 'down', '[c': 'right', '[d': 'left', '[e': 'clear',
  '[2$': 'insert', '[3$': 'delete', '[5$': 'pageup', '[6$': 'pagedown',
  '[7$': 'home', '[8$': 'end', '[Z': 'tab',
};
const controlled = {
  __proto__: null,
  Oa: 'up', Ob: 'down', Oc: 'right', Od: 'left', Oe: 'clear',
  '[2^': 'insert', '[3^': 'delete', '[5^': 'pageup', '[6^': 'pagedown',
  '[7^': 'home', '[8^': 'end',
};

const isDigit = (ch) => ch >= '0' && ch <= '9';

// The name of a single character, after `ESC` or not.
function plain(ch, escaped, key) {
  if (ch === '\r') key.name = 'return';
  else if (ch === '\n') key.name = 'enter';
  else if (ch === '\t') key.name = 'tab';
  else if (ch === '\b' || ch === '\x7f') key.name = 'backspace';
  else if (ch === ESC) key.name = 'escape';
  else if (ch === ' ') key.name = 'space';
  else if (!escaped && ch <= '\x1a') {
    key.name = String.fromCharCode(ch.charCodeAt(0) + 96);
    key.ctrl = true;
    return;
  } else if (/^[0-9A-Za-z]$/.test(ch)) {
    key.name = ch.toLowerCase();
    key.shift = /^[A-Z]$/.test(ch);
    key.meta = escaped;
    return;
  }
  key.meta = escaped;
}

// One keypress a turn of the loop: each `yield` takes the next character, and
// '' says that an escape timed out.
function* parser(stream) {
  for (;;) {
    let ch = yield;
    let sequence = ch;
    let escaped = false;
    const key = {
      sequence: null, name: undefined, ctrl: false, meta: false, shift: false,
    };
    if (ch === ESC) {
      escaped = true;
      sequence += ch = yield;
      if (ch === ESC) sequence += ch = yield;
    }
    if (escaped && (ch === 'O' || ch === '[')) {
      let code = ch;
      let modifier = 0;
      if (ch === 'O') {
        sequence += ch = yield;
        if (isDigit(ch)) {
          modifier = ch - 1;
          sequence += ch = yield;
        }
        code += ch;
      } else {
        sequence += ch = yield;
        if (ch === '[') {
          code += ch;
          sequence += ch = yield;
        }
        const start = sequence.length - 1;
        for (let i = 0; i < 3 && isDigit(ch); i++) sequence += ch = yield;
        if (ch === ';') {
          sequence += ch = yield;
          if (isDigit(ch)) sequence += ch = yield;
        }
        const tail = sequence.slice(start);
        let found;
        if ((found = /^(?:(\d\d?)(?:;(\d))?([~^$])|(\d{3}~))$/.exec(tail))) {
          if (found[4]) {
            code += found[4];
          } else {
            code += found[1] + found[3];
            modifier = (found[2] || 1) - 1;
          }
        } else if ((found = /^((\d;)?(\d))?([A-Za-z])$/.exec(tail))) {
          code += found[4];
          modifier = (found[3] || 1) - 1;
        } else {
          code += tail;
        }
      }
      key.ctrl = !!(modifier & 4);
      key.meta = !!(modifier & 10);
      key.shift = !!(modifier & 1);
      key.code = code;
      if (names[code] !== undefined) {
        key.name = names[code];
      } else if (shifted[code] !== undefined) {
        key.name = shifted[code];
        key.shift = true;
      } else if (controlled[code] !== undefined) {
        key.name = controlled[code];
        key.ctrl = true;
      } else {
        key.name = 'undefined';
      }
    } else if (ch === '') {
      // Only `ESC`, or `ESC ESC`, and then the timeout.
      key.name = 'escape';
      key.meta = true;
    } else {
      plain(ch, escaped, key);
    }
    key.sequence = sequence;
    if (sequence.length !== 0 && (key.name !== undefined || escaped)) {
      stream.emit('keypress', escaped ? undefined : sequence, key);
    } else if (sequence.length !== 0 &&
               sequence.length === String.fromCodePoint(
                 sequence.codePointAt(0)).length) {
      stream.emit('keypress', sequence, key);
    }
  }
}

function emitKeypressEvents(stream, iface = {}) {
  if (stream[kDecoder]) return;
  stream[kDecoder] = new StringDecoder('utf8');
  let decode = parser(stream);
  decode.next();
  const feed = (ch) => {
    try {
      decode.next(ch);
    } catch (error) {
      // A listener threw: the parser is over, start a new one.
      decode = parser(stream);
      decode.next();
      throw error;
    }
  };
  let timer;
  const wait = iface.escapeCodeTimeout ?? 500;

  const onData = (input) => {
    if (stream.listenerCount('keypress') === 0) {
      stream.removeListener('data', onData);
      stream.on('newListener', onNewListener);
      return;
    }
    const text = stream[kDecoder].write(input);
    if (!text) return;
    clearTimeout(timer);
    // One keypress alone: a Tab typed, not pasted.
    iface._sawKeyPress = [...text].length === 1;
    for (const ch of text) feed(ch);
    if (text[text.length - 1] === ESC) {
      timer = setTimeout(feed, wait, '');
    }
  };
  function onNewListener(event) {
    if (event === 'keypress') {
      stream.on('data', onData);
      stream.removeListener('newListener', onNewListener);
    }
  }
  if (stream.listenerCount('keypress') > 0) stream.on('data', onData);
  else stream.on('newListener', onNewListener);
  stream[kParser] = () => clearTimeout(timer);
}

module.exports = { emitKeypressEvents };
