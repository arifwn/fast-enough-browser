"""``import``'s resolution and its errors against Node 26.15.0.

``tests/data/js-node/esm/make.mjs`` writes ``expected.txt`` from Node.
"""

import io
import json
import shutil
from pathlib import Path

from fastenough.js.node import Runtime

DATA = Path(__file__).resolve().parents[3] / "data" / "js-node" / "esm"

#: Lines that differ on purpose, by specifier (docs/modules/js.md).
DIFFERENT: set[str] = set()


def _lines(text):
    return {json.loads(line)[0] + str(i): line for i, line in enumerate(text)}


def test_resolution_gives_nodes_results(tmp_path):
    root = tmp_path.resolve()
    tree = json.loads((DATA / "resolve-tree.json").read_text(encoding="utf-8"))
    for name, content in tree.items():
        full = root / name
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(content, encoding="utf-8")
    shutil.copy(DATA / "probe.mjs", root / "probe.mjs")
    out, err = io.StringIO(), io.StringIO()
    runtime = Runtime(cwd=str(root), stdout=out, stderr=err)
    runtime.argv = ["probe.mjs", str(DATA / "cases.json")]
    runtime.run_main("probe.mjs")
    assert runtime.run_loop() == 0, err.getvalue()
    expected = (DATA / "expected.txt").read_text(encoding="utf-8").splitlines()
    found = _lines(out.getvalue().splitlines())
    wanted = _lines(expected)
    assert list(found) == list(wanted)
    wrong = [
        f"Node {line}\n ours {found[key]}"
        for key, line in wanted.items()
        if found[key] != line and json.loads(line)[0] not in DIFFERENT
    ]
    assert not wrong, "\n".join(wrong)
