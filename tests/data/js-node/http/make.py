"""Writes NAME.out: what Node 26.15.0 prints for each program here.

    python3 make.py [NAME ...]   (needs `node`)

The programs that need a server get `peers.py` on the port in $PORT.
"""

from __future__ import annotations

import os
import runpy
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
# Programs that talk to peers.py.
WITH_PEERS = ["client", "agent"]
ALONE = ["incoming", "errors", "server", "lifecycle", "edges"]


def main(names):
    start = runpy.run_path(str(HERE / "peers.py"))["start"]
    for name in names or WITH_PEERS + ALONE:
        port, stop = start()
        try:
            result = subprocess.run(
                ["node", f"{name}.js"],
                capture_output=True,
                text=True,
                cwd=HERE,
                env={**os.environ, "PORT": str(port)},
                timeout=60,
                check=True,
            )
            out = result.stdout.replace(str(port), "PORT")
            (HERE / f"{name}.out").write_text(out, encoding="utf-8")
            sys.stderr.write(result.stderr)
        finally:
            stop()


if __name__ == "__main__":
    main(sys.argv[1:])
