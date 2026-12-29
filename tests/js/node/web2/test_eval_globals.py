"""Tests for built-in module globals in ``-e``, ``-p``, stdin, files, and REPL."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from fastenough.js.node import Runtime, cli
from fastenough.js.node.repl import ReplSession

DATA_DIR = Path(__file__).parent / "data"
EXPECTED_TYPEOF = json.loads(
    (DATA_DIR / "eval_globals.json").read_text(encoding="utf-8")
)


def _run_cli(args: list[str], *, stdin: str = "") -> tuple[int, str, str]:
    old_stdin, old_stdout, old_stderr = sys.stdin, sys.stdout, sys.stderr
    sys.stdin = io.StringIO(stdin)
    sys.stdout = out = io.StringIO()
    sys.stderr = err = io.StringIO()
    try:
        rc = cli.main(args)
    finally:
        sys.stdin, sys.stdout, sys.stderr = old_stdin, old_stdout, old_stderr
    return rc, out.getvalue(), err.getvalue()


@pytest.mark.parametrize("name", sorted(EXPECTED_TYPEOF))
def test_eval_typeof_implemented_builtins_matches_node(name):
    rc, out, err = _run_cli(["-p", f"typeof {name}"])
    assert rc == 0
    if name == "sys":
        assert "DEP0025" in err
    else:
        assert err == ""
    assert out.strip() == EXPECTED_TYPEOF[name]


def test_eval_globals_lazy_and_assignable():
    rt = Runtime()
    res = rt.run_script(
        """
        (() => {
          const dFs = Object.getOwnPropertyDescriptor(globalThis, 'fs');
          const dPath = Object.getOwnPropertyDescriptor(globalThis, 'path');
          const lazyBefore = typeof dFs.get === 'function' && !dFs.enumerable && dFs.configurable;
          fs = 42;
          const afterAssign = Object.getOwnPropertyDescriptor(globalThis, 'fs');
          const p = path.join('a', 'b');
          const afterRead = Object.getOwnPropertyDescriptor(globalThis, 'path');
          return JSON.stringify({
            lazyBefore,
            assigned: fs === 42 && globalThis.fs === 42,
            afterAssignWritable: afterAssign.writable && !('get' in afterAssign),
            joined: p,
            afterReadWritable: afterRead.writable && !('get' in afterRead),
          });
        })()
        """,
        url="[eval]",
    )
    assert json.loads(res) == {
        "lazyBefore": True,
        "assigned": True,
        "afterAssignWritable": True,
        "joined": "a/b",
        "afterReadWritable": True,
    }


def test_crypto_in_each_mode(tmp_path):
    # -e: bare crypto is crypto module, globalThis.crypto is Web Crypto
    rc, out, err = _run_cli(
        [
            "-e",
            (
                "console.log(JSON.stringify(["
                "typeof crypto.createHash, "
                "typeof globalThis.crypto.createHash, "
                "typeof globalThis.crypto.randomUUID, "
                "crypto === globalThis.crypto]))"
            ),
        ]
    )
    assert (rc, err) == (0, "")
    assert json.loads(out) == ["function", "undefined", "function", False]

    # -e assignment to crypto stays scoped and does not overwrite globalThis.crypto
    rc, out, err = _run_cli(
        [
            "-e",
            "crypto = 123; console.log(crypto, typeof globalThis.crypto.randomUUID);",
        ]
    )
    assert (rc, err) == (0, "")
    assert out.strip() == "123 function"

    # -p: bare crypto is crypto module, globalThis.crypto is Web Crypto
    rc, out, err = _run_cli(["-p", "crypto === globalThis.crypto"])
    assert (rc, err) == (0, "")
    assert out.strip() == "false"

    # -p multi-statement with crypto
    rc, out, err = _run_cli(
        ["-p", "const h = crypto.createHash('sha256'); typeof h.digest"]
    )
    assert (rc, err) == (0, "")
    assert out.strip() == "function"

    # stdin (-): no built-in globals, crypto is Web Crypto
    rc, out, err = _run_cli(
        ["-"],
        stdin="console.log(typeof fs, typeof crypto.createHash, crypto === globalThis.crypto)\n",
    )
    assert (rc, err) == (0, "")
    assert out.strip() == "undefined undefined true"

    # --input-type=module -e: built-in globals exist, crypto is Web Crypto
    rc, out, err = _run_cli(
        [
            "--input-type=module",
            "-e",
            "console.log(typeof fs, typeof crypto.createHash, crypto === globalThis.crypto)",
        ]
    )
    assert (rc, err) == (0, "")
    assert out.strip() == "object undefined true"

    # --input-type=module -: no built-in globals, crypto is Web Crypto
    rc, out, err = _run_cli(
        ["--input-type=module", "-"],
        stdin="console.log(typeof fs, crypto === globalThis.crypto)\n",
    )
    assert (rc, err) == (0, "")
    assert out.strip() == "undefined true"

    # file: no built-in globals, crypto is Web Crypto
    script = tmp_path / "prog.js"
    script.write_text(
        "console.log(typeof fs, typeof crypto.createHash, crypto === globalThis.crypto);\n",
        encoding="utf-8",
    )
    rc, out, err = _run_cli([str(script)])
    assert (rc, err) == (0, "")
    assert out.strip() == "undefined undefined true"

    # REPL: built-in globals exist, crypto is Web Crypto (matching Node 26)
    session = ReplSession(
        Runtime(stdin=io.StringIO(), stdout=io.StringIO(), stderr=io.StringIO()),
        colors=False,
    )
    assert session.feed_line("typeof fs") == "'object'"
    assert session.feed_line("crypto === globalThis.crypto") == "true"
    assert session.feed_line("typeof crypto.createHash") == "'undefined'"


def test_auto_detected_esm_in_eval_has_builtin_globals():
    rc, out, err = _run_cli(
        [
            "-e",
            "import 'node:path'; console.log(typeof fs, crypto === globalThis.crypto);",
        ]
    )
    assert (rc, err) == (0, "")
    assert out.strip() == "object true"


def test_eval_console_log_loads_no_web_or_extra_modules():
    rt = Runtime(stdin=io.StringIO(), stdout=io.StringIO(), stderr=io.StringIO())
    rt.run_script("console.log(1)", url="[eval]")
    assert rt.stdout.getvalue() == "1\n"
    assert "url" not in rt._bindings
    assert "crypto" not in rt._bindings
    assert "fs" not in rt._bindings
