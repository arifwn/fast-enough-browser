// What `readline.Interface` and `readline/promises`' share: reading lines, and
// on a terminal editing one, with history and completion. A stream that is no
// terminal is split with one regular expression per chunk, so the cost of a
// line does not grow with its characters.
'use strict';

const EventEmitter = require('events');
const { StringDecoder } = require('string_decoder');
const { codes } = require('internal/errors');
const { AbortError } = require('internal/streams/utils');
const { validateAbortSignal } = require('internal/validators');
const { emitKeypressEvents } = require('internal/readline/keys');
const {
  clearScreenDown, cursorTo, moveCursor,
} = require('internal/readline/cursor');
const { getStringWidth, stripVTControlCharacters } = require('internal/util/inspect');
const { env, nextTick } = require('process');


const {
  Array, Date, Error, Math, Number, Object, Promise, Symbol,
} = globalThis;
const DateNow = Date.now;
const { floor, max: MathMax, min: MathMin } = Math;
const { isArray } = Array;
const { isFinite: NumberIsFinite } = Number;

const kQuestion = Symbol('kQuestion');
const kQuestionCancel = Symbol('kQuestionCancel');
const kAssertOpen = Symbol('kAssertOpen');

const hasEnding = /[\r\n\u2028\u2029]/;
const MIN_CRLF_DELAY = 100;
const ITERATOR_HIGH = 1024;

function checkNumber(value, name) {
  if (typeof value !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'number', value);
  }
}

// The lines of `text` and what follows the last ending. String splits and not
// the expression: a split by an expression takes seconds for 64 KiB here.
function splitLines(text) {
  let rest = text;
  if (rest.includes('\r')) {
    rest = rest.split('\r\n').join('\n').split('\r').join('\n');
  }
  if (rest.includes('\u2028')) rest = rest.split('\u2028').join('\n');
  if (rest.includes('\u2029')) rest = rest.split('\u2029').join('\n');
  return rest.split('\n');
}

const charLengthAt = (text, i) =>
  (i >= text.length ? 1 : text.codePointAt(i) > 0xffff ? 2 : 1);

function charLengthLeft(text, i) {
  if (i <= 0) return 0;
  return i > 1 && text.codePointAt(i - 2) > 0xffff ? 2 : 1;
}

const reverse = (text) => [...text].reverse().join('');

function commonPrefix(strings) {
  if (strings.length === 0) return '';
  let low = strings[0];
  let high = strings[0];
  for (const item of strings) {
    if (item < low) low = item;
    if (item > high) high = item;
  }
  let i = 0;
  while (i < low.length && low[i] === high[i]) i++;
  return low.slice(0, i);
}

class Interface extends EventEmitter {
  constructor(input, output, completer, terminal) {
    super();
    let history;
    let historySize = 30;
    let removeHistoryDuplicates;
    let prompt = '> ';
    let crlfDelay = MIN_CRLF_DELAY;
    let escapeCodeTimeout = 500;
    let tabSize = 8;
    let signal;
    if (input?.input) {
      const options = input;
      ({ input, output, completer, terminal, history, signal } = options);
      if (options.historySize !== undefined) historySize = options.historySize;
      checkNumber(historySize, 'size');
      if (!(historySize >= 0)) {
        throw new codes.ERR_OUT_OF_RANGE('size', '>= 0', historySize);
      }
      removeHistoryDuplicates = options.removeHistoryDuplicates;
      if (options.prompt !== undefined) prompt = options.prompt;
      if (options.crlfDelay !== undefined) {
        crlfDelay = MathMax(MIN_CRLF_DELAY, options.crlfDelay);
      }
      if (options.escapeCodeTimeout !== undefined) {
        escapeCodeTimeout = options.escapeCodeTimeout;
        if (!NumberIsFinite(escapeCodeTimeout)) {
          throw new codes.ERR_INVALID_ARG_VALUE(
            'input.escapeCodeTimeout', escapeCodeTimeout);
        }
      }
      if (options.tabSize !== undefined) {
        checkNumber(options.tabSize, 'tabSize');
        if (!(options.tabSize >= 1)) {
          throw new codes.ERR_OUT_OF_RANGE('tabSize', '>= 1', options.tabSize);
        }
        tabSize = options.tabSize;
      }
    }
    if (completer !== undefined && typeof completer !== 'function') {
      throw new codes.ERR_INVALID_ARG_VALUE('completer', completer);
    }
    if (history !== undefined && !isArray(history)) {
      throw new codes.ERR_INVALID_ARG_TYPE('history', 'Array', history);
    }
    validateAbortSignal(signal, 'options.signal');

    this.terminal = !!(terminal ?? output?.isTTY);
    this.input = input;
    this.output = output;
    this.completer = completer;
    this.crlfDelay = crlfDelay;
    this.escapeCodeTimeout = escapeCodeTimeout;
    this.tabSize = tabSize;
    this.history = history ?? [];
    this.historySize = historySize;
    this.removeHistoryDuplicates = removeHistoryDuplicates;
    this.historyIndex = -1;
    this.line = '';
    this.paused = false;
    this._prompt = prompt;
    this._oldPrompt = prompt;
    this._questionCallback = null;
    this._previousKey = null;
    this._sawReturnAt = 0;
    this._sawKeyPress = false;
    this._prevRows = 0;
    this._search = null;
    this._killed = [];
    this._iterator = null;

    const onError = (error) => this.emit('error', error);
    input.on('error', onError);
    let detach;
    if (!this.terminal) {
      this._decoder = new StringDecoder('utf8');
      const onData = (data) => this._normalWrite(data);
      const onEnd = () => {
        if (typeof this._lineBuffer === 'string' && this._lineBuffer.length > 0) {
          const last = this._lineBuffer;
          this._lineBuffer = '';
          this.emit('line', last);
        }
        this.close();
      };
      this._lineBuffer = '';
      input.on('data', onData);
      input.on('end', onEnd);
      detach = () => {
        input.removeListener('data', onData);
        input.removeListener('end', onEnd);
      };
    } else {
      this.cursor = 0;
      emitKeypressEvents(input, this);
      const onKeypress = (text, key) => {
        this._ttyWrite(text, key);
      };
      const onEnd = () => {
        if (typeof this.line === 'string' && this.line.length > 0) {
          this.emit('line', this.line);
        }
        this.close();
      };
      const onResize = () => this._refreshLine();
      input.on('keypress', onKeypress);
      input.on('end', onEnd);
      output?.on('resize', onResize);
      detach = () => {
        input.removeListener('keypress', onKeypress);
        input.removeListener('end', onEnd);
        output?.removeListener('resize', onResize);
      };
      this._setRawMode(true);
    }
    this.once('close', () => {
      detach();
      input.removeListener('error', onError);
    });

    if (signal) {
      const onAbort = () => this.close();
      if (signal.aborted) {
        nextTick(onAbort);
      } else {
        signal.addEventListener('abort', onAbort, { once: true });
        this.once('close',
          () => signal.removeEventListener('abort', onAbort));
      }
    }
    input.resume();
  }

  get columns() {
    return this.output?.columns || Infinity;
  }

  getPrompt() {
    return this._prompt;
  }

  setPrompt(prompt) {
    this._prompt = prompt;
  }

  [kAssertOpen]() {
    if (this.closed) throw new codes.ERR_USE_AFTER_CLOSE('readline');
  }

  _setRawMode(mode) {
    if (typeof this.input.setRawMode === 'function') {
      this.input.setRawMode(mode);
    }
  }

  prompt(preserveCursor) {
    this[kAssertOpen]();
    if (this.paused) this.resume();
    if (this.terminal && env.TERM !== 'dumb') {
      if (!preserveCursor) this.cursor = 0;
      this._refreshLine();
    } else {
      this._writeToOutput(this._prompt);
    }
  }

  [kQuestion](query, callback) {
    this[kAssertOpen]();
    if (this._questionCallback) {
      this.prompt();
    } else {
      this._oldPrompt = this._prompt;
      this.setPrompt(query);
      this._questionCallback = callback;
      this.prompt();
    }
  }

  [kQuestionCancel]() {
    if (this._questionCallback) {
      this._questionCallback = null;
      this.setPrompt(this._oldPrompt);
      this.clearLine();
    }
  }

  close() {
    if (this.closed) return;
    this.pause();
    if (this.terminal) this._setRawMode(false);
    this.closed = true;
    this.emit('close');
  }

  pause() {
    this[kAssertOpen]();
    if (this.paused) return undefined;
    this.input.pause();
    this.paused = true;
    this.emit('pause');
    return this;
  }

  resume() {
    this[kAssertOpen]();
    if (!this.paused) return undefined;
    this.input.resume();
    this.paused = false;
    this.emit('resume');
    return this;
  }

  write(data, key) {
    this[kAssertOpen]();
    if (this.paused) this.resume();
    if (this.terminal) this._ttyWrite(data, key);
    else this._normalWrite(data);
  }

  _onLine(line) {
    const callback = this._questionCallback;
    if (callback) {
      this._questionCallback = null;
      this.setPrompt(this._oldPrompt);
      callback(line);
    } else {
      this.emit('line', line);
    }
  }

  _writeToOutput(text) {
    if (this.output !== null && this.output !== undefined) {
      this.output.write(text);
    }
  }

  _normalWrite(data) {
    if (data === undefined) return;
    let text = this._decoder ? this._decoder.write(data) : `${data}`;
    if (this._sawReturnAt && DateNow() - this._sawReturnAt <= this.crlfDelay) {
      if (text.startsWith('\n')) text = text.slice(1);
      this._sawReturnAt = 0;
    }
    if (!hasEnding.test(text)) {
      this._lineBuffer = (this._lineBuffer ?? '') + text;
      return;
    }
    this._sawReturnAt = text.endsWith('\r') ? DateNow() : 0;
    const lines = splitLines((this._lineBuffer ?? '') + text);
    this._lineBuffer = lines.pop();
    for (let i = 0; i < lines.length; i++) this._onLine(lines[i]);
  }

  // ---- the terminal ----

  _getDisplayPos(text) {
    const columns = this.columns;
    let offset = 0;
    let rows = 0;
    for (const char of stripVTControlCharacters(text)) {
      if (char === '\n') {
        rows += Math.ceil(offset / columns) || 1;
        offset = 0;
        continue;
      }
      if (char === '\t') {
        offset += this.tabSize - (offset % this.tabSize);
        continue;
      }
      const width = getStringWidth(char, false);
      if (width === 0 || width === 1) {
        offset += width;
      } else {
        // A wide character does not split across two rows.
        if ((offset + 1) % columns === 0) offset++;
        offset += 2;
      }
    }
    if (columns === Infinity) return { cols: offset, rows };
    const cols = offset % columns;
    rows += (offset - cols) / columns;
    return { cols, rows };
  }

  getCursorPos() {
    return this._getDisplayPos(this._prompt + this.line.slice(0, this.cursor));
  }

  _refreshLine() {
    const text = this._prompt + this.line;
    const end = this._getDisplayPos(text);
    const cursor = this.getCursorPos();
    const output = this.output;
    if (output === null || output === undefined) return;
    if (this._prevRows > 0) moveCursor(output, 0, -this._prevRows);
    cursorTo(output, 0);
    clearScreenDown(output);
    this._writeToOutput(text);
    // Make the terminal wrap when the line ends at the last column.
    if (end.cols === 0) this._writeToOutput(' ');
    cursorTo(output, cursor.cols);
    const up = end.rows - cursor.rows;
    if (up > 0) moveCursor(output, 0, -up);
    this._prevRows = cursor.rows;
  }

  clearLine() {
    this._moveCursor(Infinity);
    this._writeToOutput('\r\n');
    this.line = '';
    this.cursor = 0;
    this._prevRows = 0;
  }

  _moveCursor(dx) {
    if (dx === 0 || !this.terminal) return;
    const before = this.getCursorPos();
    this.cursor = MathMax(0, MathMin(this.line.length, this.cursor + dx));
    const after = this.getCursorPos();
    if (before.rows === after.rows) {
      const difference = after.cols - before.cols;
      if (this.output) moveCursor(this.output, difference, 0);
    } else {
      this._refreshLine();
    }
  }

  _insertString(text) {
    if (this.cursor < this.line.length) {
      this.line = this.line.slice(0, this.cursor) + text +
        this.line.slice(this.cursor);
      this.cursor += text.length;
      this._refreshLine();
      return;
    }
    const before = this.getCursorPos();
    this.line += text;
    this.cursor += text.length;
    if (before.rows < this.getCursorPos().rows) this._refreshLine();
    else this._writeToOutput(text);
  }

  _replace(line, cursor = line.length) {
    this.line = line;
    this.cursor = cursor;
    this._refreshLine();
  }

  _deleteLeft() {
    if (this.cursor > 0 && this.line.length > 0) {
      const size = charLengthLeft(this.line, this.cursor);
      this._replace(
        this.line.slice(0, this.cursor - size) + this.line.slice(this.cursor),
        this.cursor - size);
    }
  }

  _deleteRight() {
    if (this.cursor < this.line.length) {
      const size = charLengthAt(this.line, this.cursor);
      this._replace(
        this.line.slice(0, this.cursor) + this.line.slice(this.cursor + size),
        this.cursor);
    }
  }

  // Ctrl+Y gives back what a kill of the line took, not a deleted word.
  _kill(from, to) {
    if (to > from) this._killed.push(this.line.slice(from, to));
    if (this._killed.length > 32) this._killed.shift();
    this._remove(from, to);
  }

  _remove(from, to) {
    this._replace(this.line.slice(0, from) + this.line.slice(to), from);
  }

  _wordLeft() {
    if (this.cursor > 0) {
      const leading = reverse(this.line.slice(0, this.cursor));
      const found = leading.match(/^\s*(?:[^\w\s]+|\w+)?/);
      this._moveCursor(-found[0].length);
    }
  }

  _wordRight() {
    if (this.cursor < this.line.length) {
      const found = this.line.slice(this.cursor)
        .match(/^(?:\s+|[^\w\s]+|\w+)\s*/);
      this._moveCursor(found[0].length);
    }
  }

  _deleteWordLeft() {
    if (this.cursor > 0) {
      const leading = reverse(this.line.slice(0, this.cursor));
      const found = leading.match(/^\s*(?:[^\w\s]+|\w+)?/);
      this._remove(this.cursor - found[0].length, this.cursor);
    }
  }

  _deleteWordRight() {
    if (this.cursor < this.line.length) {
      const found = this.line.slice(this.cursor).match(/^(?:\s+|\W+|\w+)\s*/);
      this._remove(this.cursor, this.cursor + found[0].length);
    }
  }

  _addHistory() {
    const line = this.line;
    if (line.length === 0) return '';
    if (this.historySize === 0) return line;
    if (line.trim().length === 0) return line;
    const history = this.history;
    if (history.length === 0 || history[0] !== line) {
      if (this.removeHistoryDuplicates) {
        const found = history.indexOf(line);
        if (found !== -1) history.splice(found, 1);
      }
      history.unshift(line);
      if (history.length > this.historySize) history.pop();
    }
    this.historyIndex = -1;
    const added = history[0];
    this.emit('history', history);
    return added;
  }

  _historyStep(step) {
    if (this._search === null) this._search = this.line.slice(0, this.cursor);
    const search = this._search;
    const history = this.history;
    let index = this.historyIndex + step;
    while (index >= 0 && index < history.length &&
           (!history[index].startsWith(search) || this.line === history[index])) {
      index += step;
    }
    if (index < -1 || (step > 0 && this.historyIndex >= history.length)) return;
    index = MathMax(-1, MathMin(index, history.length));
    this.historyIndex = index;
    this._replace(index === -1 || index === history.length
      ? search : history[index]);
  }

  _line() {
    const line = this._addHistory();
    this.clearLine();
    this._onLine(line);
  }

  _tabComplete(again) {
    this.pause();
    const word = this.line.slice(0, this.cursor);
    const done = (error, result) => {
      this.resume();
      if (error) {
        this._writeToOutput(
          `Tab completion error: ${require('util').inspect(error)}`);
        return;
      }
      const [completions, completeOn] = result;
      if (!completions || completions.length === 0) return;
      const prefix = commonPrefix(completions.filter((item) => item !== ''));
      if (prefix.startsWith(completeOn) && prefix.length > completeOn.length) {
        this._insertString(prefix.slice(completeOn.length));
        return;
      }
      if (!completeOn.startsWith(prefix)) {
        this.line = this.line.slice(0, this.cursor - completeOn.length) +
          prefix + this.line.slice(this.cursor);
        this.cursor += prefix.length - completeOn.length;
        this._refreshLine();
        return;
      }
      if (!again) return;
      this._showCompletions(completions);
    };
    let pending;
    try {
      if (this.completer.length === 2) {
        this.completer(word, done);
        return;
      }
      pending = this.completer(word);
    } catch (error) {
      done(error);
      return;
    }
    if (typeof pending?.then === 'function') {
      pending.then((result) => done(null, result), (error) => done(error));
    } else {
      done(null, pending);
    }
  }

  _showCompletions(completions) {
    const widths = completions.map((item) => getStringWidth(item, false));
    const width = widths.reduce((a, b) => MathMax(a, b), 0) + 2;
    let columns = floor(this.columns / width) || 1;
    if (columns === Infinity) columns = 1;
    let output = '\r\n';
    let column = 0;
    let space = 0;
    for (let i = 0; i < completions.length; i++) {
      const item = completions[i];
      if (item === '' || column === columns) {
        output += '\r\n';
        column = 0;
        space = 0;
      } else {
        output += ' '.repeat(space);
      }
      if (item !== '') {
        output += item;
        space = width - widths[i];
        column++;
      } else {
        output += '\r\n';
      }
    }
    if (column !== 0) output += '\r\n\r\n';
    this._writeToOutput(output);
    this._refreshLine();
  }

  // A dumb terminal cannot move the cursor: lines are only added to.
  _dumbWrite(text, key) {
    if (key?.ctrl && (key.name === 'c' || key.name === 'd')) {
      this.close();
    } else if (key?.name === 'return' || key?.name === 'enter') {
      this._writeToOutput('\n');
      const line = this.line;
      this.line = '';
      this.cursor = 0;
      this._onLine(line);
    } else if (typeof text === 'string' && text >= ' ') {
      this.line += text;
      this.cursor = this.line.length;
      this._writeToOutput(text);
    }
  }

  _ttyWrite(text, key) {
    if (env.TERM === 'dumb') {
      this._dumbWrite(text, key);
      return;
    }
    const previous = this._previousKey;
    key = key || {};
    this._previousKey = key;
    const name = key.name;
    // The prefix searched for lasts while the history keys are pressed.
    if (name !== 'up' && name !== 'down' &&
        !(key.ctrl && (name === 'p' || name === 'n'))) {
      this._search = null;
    }

    if (key.ctrl && key.shift) {
      if (name === 'backspace') this._kill(0, this.cursor);
      else if (name === 'delete') this._kill(this.cursor, this.line.length);
    } else if (key.ctrl) {
      this._controlKey(name);
    } else if (key.meta) {
      if (name === 'b') this._wordLeft();
      else if (name === 'f') this._wordRight();
      else if (name === 'd' || name === 'delete') this._deleteWordRight();
      else if (name === 'backspace') this._deleteWordLeft();
    } else {
      if (this._sawReturnAt && name !== 'enter') this._sawReturnAt = 0;
      switch (name) {
        case 'return':
          this._sawReturnAt = DateNow();
          this._line();
          break;
        case 'enter':
          // The line feed of a CRLF.
          if (this._sawReturnAt === 0 ||
              DateNow() - this._sawReturnAt > this.crlfDelay) {
            this._line();
          }
          this._sawReturnAt = 0;
          break;
        case 'backspace':
          this._deleteLeft();
          break;
        case 'delete':
          this._deleteRight();
          break;
        case 'left':
          this._moveCursor(-charLengthLeft(this.line, this.cursor));
          break;
        case 'right':
          this._moveCursor(charLengthAt(this.line, this.cursor));
          break;
        case 'home':
          this._moveCursor(-Infinity);
          break;
        case 'end':
          this._moveCursor(Infinity);
          break;
        case 'up':
          this._historyStep(1);
          break;
        case 'down':
          this._historyStep(-1);
          break;
        case 'tab':
          if (typeof this.completer === 'function' && this._sawKeyPress) {
            this._tabComplete(previous?.name === 'tab');
            break;
          }
        // falls through
        default:
          if (typeof text === 'string' && text) {
            const lines = splitLines(text);
            for (let i = 0; i < lines.length; i++) {
              if (i > 0) this._line();
              this._insertString(lines[i]);
            }
          }
      }
    }
  }

  _controlKey(name) {
    switch (name) {
      case 'c':
        if (this.listenerCount('SIGINT') > 0) this.emit('SIGINT');
        else this.close();
        break;
      case 'h':
        this._deleteLeft();
        break;
      case 'd':
        if (this.cursor === 0 && this.line.length === 0) this.close();
        else if (this.cursor < this.line.length) this._deleteRight();
        break;
      case 'u':
        this._kill(0, this.cursor);
        break;
      case 'k':
        this._kill(this.cursor, this.line.length);
        break;
      case 'a':
        this._moveCursor(-Infinity);
        break;
      case 'e':
        this._moveCursor(Infinity);
        break;
      case 'b':
        this._moveCursor(-charLengthLeft(this.line, this.cursor));
        break;
      case 'f':
        this._moveCursor(charLengthAt(this.line, this.cursor));
        break;
      case 'l':
        cursorTo(this.output, 0, 0);
        clearScreenDown(this.output);
        this._refreshLine();
        break;
      case 'n':
        this._historyStep(-1);
        break;
      case 'p':
        this._historyStep(1);
        break;
      case 'y':
        if (this._killed.length > 0) {
          this._insertString(this._killed[this._killed.length - 1]);
        }
        break;
      case 'z':
        if (this.listenerCount('SIGTSTP') > 0) this.emit('SIGTSTP');
        break;
      case 'w':
      case 'backspace':
        this._deleteWordLeft();
        break;
      case 'delete':
        this._deleteWordRight();
        break;
      case 'left':
        this._wordLeft();
        break;
      case 'right':
        this._wordRight();
        break;
    }
  }

  // Lines from the moment this is first called; reading stops while more than
  // a thousand wait.
  [Symbol.asyncIterator]() {
    if (this._iterator !== null) return this._iterator;
    let lines = [];
    let at = 0;
    let done = false;
    let failure = null;
    const waiting = [];
    let slowed = false;

    const settle = () => {
      while (waiting.length > 0) {
        if (at < lines.length) {
          waiting.shift().resolve({ value: lines[at++], done: false });
        } else if (failure !== null) {
          const { error } = failure;
          failure = null;
          waiting.shift().reject(error);
          finish();
        } else if (done) {
          waiting.shift().resolve({ value: undefined, done: true });
        } else {
          break;
        }
      }
      if (at > ITERATOR_HIGH && at * 2 > lines.length) {
        lines = lines.slice(at);
        at = 0;
      }
      if (slowed && lines.length - at < 1 && !this.closed) {
        slowed = false;
        this.resume();
      }
    };
    const onLine = (line) => {
      lines.push(line);
      if (waiting.length > 0) settle();
      else if (!slowed && !this.closed && lines.length - at > ITERATOR_HIGH) {
        slowed = true;
        this.pause();
      }
    };
    const onClose = () => {
      finish();
      settle();
    };
    const onError = (error) => {
      failure = { error };
      settle();
    };
    const finish = () => {
      done = true;
      this.removeListener('line', onLine);
      this.removeListener('close', onClose);
      this.removeListener('error', onError);
    };
    this.on('line', onLine);
    this.on('close', onClose);
    this.on('error', onError);
    if (this.closed) finish();

    this._iterator = {
      next: () => {
        // A line already waiting needs no list of its own.
        if (at < lines.length && waiting.length === 0 && at < ITERATOR_HIGH) {
          const value = lines[at++];
          if (slowed && at === lines.length && !this.closed) {
            slowed = false;
            this.resume();
          }
          return Promise.resolve({ value, done: false });
        }
        return new Promise((resolve, reject) => {
          waiting.push({ resolve, reject });
          settle();
        });
      },
      return: () => {
        finish();
        lines = [];
        at = 0;
        settle();
        return Promise.resolve({ value: undefined, done: true });
      },
      throw: (error) => {
        finish();
        return Promise.reject(error);
      },
      [Symbol.asyncIterator]() {
        return this;
      },
    };
    return this._iterator;
  }
}

// The engine has no Symbol.dispose yet: Node's own fallback for it.
Object.defineProperty(
  Interface.prototype, Symbol.dispose ?? Symbol.for('nodejs.dispose'), {
    configurable: true,
    writable: true,
    value: function dispose() {
      this.close();
    },
  });

module.exports = {
  Interface, kQuestion, kQuestionCancel, AbortError, validateAbortSignal,
};
