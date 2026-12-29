// What emitKeypressEvents makes of each thing a terminal sends.
const readline = require('readline');
const { PassThrough } = require('stream');
const inputs = ["a", "Z", "1", "!", "\u00e9", "\u65e5", "\ud83d\ude00", " ", "\r", "\n", "\t", "\b", "\u007f", "\u001b", "\u001b\u001b", "\u0000", "\u0001", "\u0003", "\u001a", "\u001c", "\u001f", "\u001ba", "\u001bB", "\u001b1", "\u001b!", "\u001b\r", "\u001b\u007f", "\u001b ", "\u001b\u0001", "\u001bOP", "\u001bOA", "\u001bOa", "\u001bO5P", "\u001b[A", "\u001b[B", "\u001b[C", "\u001b[D", "\u001b[H", "\u001b[F", "\u001b[E", "\u001b[Z", "\u001b[1~", "\u001b[2~", "\u001b[3~", "\u001b[4~", "\u001b[5~", "\u001b[6~", "\u001b[7~", "\u001b[8~", "\u001b[11~", "\u001b[15~", "\u001b[24~", "\u001b[[A", "\u001b[[5~", "\u001b[1;5A", "\u001b[1;2C", "\u001b[1;3D", "\u001b[1;9B", "\u001b[3;5~", "\u001b[5A", "\u001b[a", "\u001b[2$", "\u001b[3^", "\u001b[200~", "\u001b[201~", "\u001b\u001b[A", "\u001b\u001bOB", "\u001b[99z", "\u001b[", "\u001bO", "\u001b[1;", "\u001b[1;5", "ab\u001b[Acd", "\u001b[P", "\u001b[1P", "\u001b[M"];
(async () => {
  for (const sent of inputs) {
    const input = new PassThrough();
    readline.emitKeypressEvents(input, { escapeCodeTimeout: 10 });
    const got = [];
    input.on('keypress', (text, key) => got.push([
      text ?? null, key.sequence, key.name ?? null, +key.ctrl, +key.meta,
      +key.shift, key.code ?? null]));
    input.write(sent);
    await new Promise((resolve) => setTimeout(resolve, 30));
    console.log(JSON.stringify([sent, got]));
  }
})();
