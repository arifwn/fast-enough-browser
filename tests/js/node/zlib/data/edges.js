// Gzip through pipeline between files, destroying during a job, many streams
// at once and a readline interface closed early.
const fs = require('fs');
const os = require('os');
const path = require('path');
const zlib = require('zlib');
const readline = require('readline');
const { pipeline } = require('stream/promises');
const { Readable } = require('stream');

(async () => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'edges-'));
  const at = (name) => path.join(directory, name);
  const data = Buffer.from('a line of text to compress\n'.repeat(20000));
  fs.writeFileSync(at('in'), data);
  await pipeline(fs.createReadStream(at('in')), zlib.createGzip(),
    fs.createWriteStream(at('gz')));
  await pipeline(fs.createReadStream(at('gz')), zlib.createGunzip(),
    fs.createWriteStream(at('out')));
  console.log('pipeline', data.equals(fs.readFileSync(at('out'))));

  let lines = 0;
  const rl = readline.createInterface({
    input: fs.createReadStream(at('gz')).pipe(zlib.createGunzip()),
  });
  for await (const line of rl) {
    lines += line.length > 0;
  }
  console.log('lines', lines);

  try {
    await pipeline(fs.createReadStream(at('in')), zlib.createGunzip(),
      fs.createWriteStream(at('bad')));
  } catch (error) {
    console.log('bad', error.code);
  }

  for (const after of ['write', 'end', 'flush', 'params']) {
    const stream = zlib.createGzip();
    const seen = [];
    stream.on('data', () => seen.push('data'));
    stream.on('end', () => seen.push('end'));
    stream.on('error', (error) => seen.push(error.code ?? error.message));
    const closed = new Promise((resolve) => stream.on('close', resolve));
    stream.write(data);
    if (after === 'end') stream.end();
    if (after === 'flush') stream.flush(() => seen.push('flushed'));
    if (after === 'params') stream.params(1, 0, () => seen.push('params'));
    stream.destroy();
    await closed;
    console.log('destroyed', after, seen.includes('end'), stream.destroyed);
  }

  const many = await Promise.all(Array.from({ length: 50 }, async (_, i) => {
    const parts = [];
    const source = Readable.from([`number ${i} `.repeat(100 + i)]);
    await pipeline(source, zlib.createDeflate(), zlib.createInflate(),
      async function* collect(chunks) {
        for await (const chunk of chunks) parts.push(chunk);
      });
    return Buffer.concat(parts).toString() === `number ${i} `.repeat(100 + i);
  }));
  console.log('many', many.length, many.every(Boolean));

  const early = readline.createInterface({
    input: fs.createReadStream(at('in')),
  });
  let first = 0;
  early.on('line', () => {
    first++;
    early.close();
  });
  early.on('close', () => console.log('closed', first > 0));
  await new Promise((resolve) => early.on('close', resolve));
  fs.rmSync(directory, { recursive: true });
})();
