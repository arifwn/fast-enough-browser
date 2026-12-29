"""Record what Node 26.15.0 prints for the client programs:
``python tests/js/node/net/data/make.py``.
"""

from __future__ import annotations

import json
import os
import runpy
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

HERE = Path(__file__).parent


def main() -> None:
    peers = runpy.run_path(str(HERE / "peers.py"))["peers"]
    for kind in sys.argv[1:] or ["client", "server", "dns"]:
        record(peers, kind)


def record(peers: Callable, kind: str) -> None:
    results = {}
    for program in sorted((HERE / kind).glob("*.js")):
        with peers() as env:
            done = subprocess.run(
                ["node", str(program)],
                env={**os.environ, **env},
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            )
        results[program.stem] = done.stdout
    (HERE / f"{kind}.json").write_text(
        json.dumps(results, indent=1) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
