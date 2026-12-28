"""Random values, ``timingSafeEqual`` and ``globalThis.crypto``. Fixed results
and errors are Node 26.15.0's (``random_cases.js``); random ones are checked
by their shape.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

DATA = Path(__file__).resolve().parents[3] / "data" / "js-node" / "crypto"
EXPECTED = json.loads((DATA / "random_cases.json").read_text("utf-8"))
UUID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)


@pytest.mark.parametrize("case", EXPECTED)
def test_case(node_cases, case):
    expected, got = node_cases("random")
    # ``randomInt(1, null)`` and the like may give a random value.
    if case.startswith("randomInt ") and "value" in expected[case]:
        assert "value" in got[case]
        return
    assert got[case] == expected[case]


@pytest.mark.slow
def test_shapes(run_program, tmp_path):
    program = tmp_path / "main.js"
    program.write_text(
        """
        const crypto = require('crypto');
        const counts = {};
        for (let i = 0; i < 10000; i++) {
          const n = crypto.randomInt(-2, 3);
          counts[n] = (counts[n] || 0) + 1;
        }
        const uuids = new Set();
        for (let i = 0; i < 100; i++) {
          uuids.add(crypto.randomUUID());
          uuids.add(globalThis.crypto.randomUUID({ disableEntropyCache: true }));
        }
        const bytes = crypto.randomBytes(4096);
        const words = new Uint32Array(8);
        crypto.getRandomValues(words);
        const part = Buffer.alloc(64);
        crypto.randomFillSync(part, 16, 8);
        const wide = new Uint16Array(8);
        crypto.randomFillSync(wide, 2, 3);
        console.log(JSON.stringify({
          counts, uuids: [...uuids], length: bytes.length,
          distinct: new Set(bytes).size, words: [...words],
          part: [...part], wide: [...wide],
          old: crypto.pseudoRandomBytes(3).length + crypto.rng(2).length,
        }));
        """,
        "utf-8",
    )
    status, out, err = run_program(program)
    assert (status, err) == (0, "")
    got = json.loads(out)
    assert sorted(got["counts"]) == ["-1", "-2", "0", "1", "2"]
    assert all(1500 < count < 2500 for count in got["counts"].values())
    assert len(got["uuids"]) == 200
    assert all(UUID.fullmatch(uuid) for uuid in got["uuids"])
    assert got["length"] == 4096
    assert got["distinct"] > 200
    assert len(set(got["words"])) > 1
    assert not any(got["part"][:16] + got["part"][24:])
    assert any(got["part"][16:24])
    assert not any(got["wide"][:2] + got["wide"][5:])
    assert any(got["wide"][2:5])
    assert got["old"] == 5


def test_callbacks_come_in_a_later_turn(run_program, tmp_path):
    program = tmp_path / "main.js"
    program.write_text(
        """
        const crypto = require('crypto');
        const seen = [];
        const buffer = Buffer.alloc(4);
        crypto.randomBytes(2, (error, bytes) => {
          seen.push(['bytes', error, bytes.length]);
        });
        crypto.randomFill(buffer, (error, same) => {
          seen.push(['fill', error, same === buffer]);
        });
        crypto.randomFill(buffer, 1, (error) => seen.push(['offset', error]));
        crypto.randomFill(buffer, 1, 2, (error) => seen.push(['size', error]));
        crypto.randomInt(3, 4, (error, n) => {
          seen.push(['int', error === undefined, n]);
        });
        process.nextTick(() => seen.push('tick'));
        Promise.resolve().then(() => seen.push('promise'));
        process.on('exit', () => console.log(JSON.stringify(seen)));
        console.log(seen.length);
        """,
        "utf-8",
    )
    status, out, err = run_program(program)
    assert (status, err) == (0, "")
    first, rest = out.split("\n", 1)
    assert first == "0"
    assert json.loads(rest) == [
        "tick",
        "promise",
        ["bytes", None, 2],
        ["fill", None, True],
        ["offset", None],
        ["size", None],
        ["int", True, 3],
    ]


def test_a_throwing_callback_is_uncaught(run_program, tmp_path):
    program = tmp_path / "main.js"
    program.write_text(
        "require('crypto').randomBytes(1, () => { throw new Error('boom'); });\n",
        "utf-8",
    )
    status, _, err = run_program(program)
    assert status == 1
    assert "Error: boom" in err


def test_the_global_loads_only_the_web_crypto():
    runtime = Runtime()
    loaded = []
    source = runtime._builtin_source

    def record(name):
        loaded.append(name)
        return source(name)

    runtime._builtin_source = record
    assert runtime.realm.evaluate_script("typeof Object") == "function"
    assert loaded == []
    assert runtime.realm.evaluate_script("crypto.randomUUID().length") == 36
    assert "internal/crypto/webcrypto" in loaded
    assert "crypto" not in loaded
    assert not any(name.endswith(("hash", "kdf")) for name in loaded)


def test_the_global_can_be_replaced():
    runtime = Runtime()
    assert runtime.realm.evaluate_script("crypto = 5; crypto") == 5
