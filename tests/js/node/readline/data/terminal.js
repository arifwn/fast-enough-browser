// The program the terminal cases run: what readline tells it goes to the file
// named by LOG, one JSON array a line.
const fs = require('fs');
const readline = require('readline');
const log = (...values) =>
  fs.appendFileSync(process.env.LOG, `${JSON.stringify(values)}\n`);
const words = ['apple', 'apricot', 'banana', 'band', '日本'];
const mode = process.argv[2];
const options = { input: process.stdin, output: process.stdout, prompt: '> ' };
if (mode === 'complete') {
  options.completer = (line) => {
    const hits = words.filter((word) => word.startsWith(line));
    return [hits.length ? hits : words, line];
  };
}
if (mode === 'complete-async') {
  options.completer = (line, callback) => setTimeout(callback, 5, null,
    [words.filter((word) => word.startsWith(line)), line]);
}
const rl = readline.createInterface(options);
log('raw', process.stdin.isRaw, rl.terminal);
rl.on('line', (line) => {
  log('line', line);
  if (line === 'quit') rl.close();
  else rl.prompt();
});
rl.on('history', (history) => log('history', history));
rl.on('close', () => log('close', process.stdin.isRaw));
if (mode === 'sigint') {
  rl.on('SIGINT', () => {
    log('SIGINT', rl.line);
    if (rl.line === '') rl.close();
    else rl.write(null, { ctrl: true, name: 'u' });
  });
}
if (mode === 'state') {
  process.stdin.on('keypress', (text, key) => setImmediate(() => log(
    'state', key.name ?? null, rl.line, rl.cursor, rl.getCursorPos())));
}
if (mode === 'question') {
  rl.question('name? ', (name) => {
    log('answer', name);
    rl.question('again? ', (again) => { log('answer', again); rl.prompt(); });
  });
} else {
  rl.prompt();
}
process.on('exit', () => log('exit'));
