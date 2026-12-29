"""Time ``js.node`` on work that is mostly JS calls: streams and sockets.

Each program runs as ``python -m fastenough.js`` in a child process and prints
the milliseconds it measured itself, so startup is not counted. The best of
``--runs`` runs is shown; ``--node`` adds the same programs under ``node``,
when it is on the path.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PIPELINE = """
const { Readable, PassThrough, Writable, pipeline } = require('stream');
const total = N;
let left = total, bytes = 0;
const chunk = Buffer.alloc(1024, 97);
const source = new Readable({
  read() { this.push(left-- > 0 ? chunk : null); },
});
const sink = new Writable({
  write(data, encoding, callback) { bytes += data.length; callback(); },
});
const start = Date.now();
pipeline(source, new PassThrough(), sink, (error) => {
  if (error || bytes !== total * 1024) throw error || new Error('short');
  console.log(Date.now() - start);
});
"""

ECHO = """
const net = require('net');
const size = N * 1024 * 1024;
const chunk = Buffer.alloc(65536, 98);
const server = net.createServer((socket) => socket.pipe(socket));
server.listen(0, '127.0.0.1', () => {
  const start = Date.now();
  let received = 0, sent = 0;
  const client = net.connect(server.address().port, '127.0.0.1', write);
  function write() {
    while (sent < size) {
      sent += chunk.length;
      if (!client.write(chunk)) return client.once('drain', write);
    }
    client.end();
  }
  client.on('data', (data) => { received += data.length; });
  client.on('end', () => {
    if (received !== size) throw new Error('short ' + received);
    console.log(Date.now() - start);
    server.close();
  });
});
"""

CONNECTIONS = """
const net = require('net');
const total = N;
const server = net.createServer((socket) => socket.end('hello'));
server.listen(0, '127.0.0.1', () => {
  const start = Date.now();
  let done = 0;
  function connect() {
    let text = '';
    const client = net.connect(server.address().port, '127.0.0.1');
    client.setEncoding('utf8');
    client.on('data', (data) => { text += data; });
    client.on('close', () => {
      if (text !== 'hello') throw new Error(text);
      if (++done < total) return connect();
      console.log(Date.now() - start);
      server.close();
    });
  }
  connect();
});
"""

#: Name, program, size.
PROGRAMS = [
    ("pipeline, 2000 chunks of 1 KiB", PIPELINE, 2000),
    ("net echo, 16 MiB", ECHO, 16),
    ("200 short connections", CONNECTIONS, 200),
]


def run(command: list[str], runs: int) -> float:
    """The best of ``runs`` of the milliseconds ``command`` prints, in s."""
    best = float("inf")
    for _ in range(runs):
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=600, check=False
        )
        if result.returncode != 0:
            raise SystemExit(f"{command[0]} failed:\n{result.stderr}")
        best = min(best, float(result.stdout.split()[-1]) / 1000)
    return best


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--node", action="store_true", help="also time node")
    options = parser.parse_args()
    node = shutil.which("node") if options.node else None
    with tempfile.TemporaryDirectory() as directory:
        for index, (name, source, size) in enumerate(PROGRAMS):
            path = Path(directory) / f"program{index}.js"
            path.write_text(source.replace("N", str(size), 1), encoding="utf-8")
            ours = run([sys.executable, "-m", "fastenough.js", str(path)], options.runs)
            line = f"{name}: {ours:.2f} s"
            if node:
                line += f" (node {run([node, str(path)], options.runs):.3f} s)"
            print(line, flush=True)


if __name__ == "__main__":
    main()
