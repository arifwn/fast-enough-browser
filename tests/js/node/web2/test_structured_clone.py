"""Tests for global ``structuredClone``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

DATA_DIR = Path(__file__).parent / "data"
DATA = json.loads((DATA_DIR / "structured_clone.json").read_text(encoding="utf-8"))
SCRIPT = (DATA_DIR / "structured_clone.js").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def runtime():
    rt = Runtime()
    rt.run_script(SCRIPT, url=str(DATA_DIR / "structured_clone.js"))
    return rt


def test_lazy_global():
    rt = Runtime()
    res = rt.realm.evaluate_script(
        """
        (() => {
          const d = Object.getOwnPropertyDescriptor(globalThis, 'structuredClone');
          const lazy = typeof d.get === 'function' && !d.enumerable && d.configurable;
          return JSON.stringify({
            lazy,
            fn: typeof structuredClone === 'function',
            len: structuredClone.length,
            name: structuredClone.name,
          });
        })()
        """
    )
    assert json.loads(res) == {
        "lazy": True,
        "fn": True,
        "len": 1,
        "name": "structuredClone",
    }


def test_structured_clone_matches_node(runtime):
    got = json.loads(
        runtime.run_script("JSON.stringify(runStructuredCloneCases())", url="[eval]")
    )

    assert got["primitives"] == DATA["primitives"]
    assert got["wrappersAndBuiltins"] == DATA["wrappersAndBuiltins"]
    assert got["viewsClone"] == DATA["viewsClone"]
    assert got["transfer"] == DATA["transfer"]
    assert got["resizable"] == DATA["resizable"]
    assert got["containers"] == DATA["containers"]
    assert got["errorsCloned"] == DATA["errorsCloned"]
    assert got["errorCauseCycle"] == DATA["errorCauseCycle"]
    assert got["domExceptionCloned"] == DATA["domExceptionCloned"]
    assert got["failedTransferNotDetached"] == DATA["failedTransferNotDetached"]

    for key, expected in DATA["cloneErrors"].items():
        actual = got["cloneErrors"][key]
        assert actual["err"] == expected["err"], key
        assert actual["name"] == expected["name"], key
        assert actual["code"] == expected["code"], key
        assert actual["isDom"] == expected["isDom"], key


@pytest.mark.slow
def test_structured_clone_100k_deep_object():
    rt = Runtime()
    out = rt.realm.evaluate_script(
        """
        (() => {
          const root = { i: 0 };
          let cur = root;
          for (let i = 1; i < 100000; i++) {
            const next = { i };
            cur.next = next;
            cur = next;
          }
          const cloned = structuredClone(root);
          let count = 0;
          let last = -1;
          let p = cloned;
          while (p) {
            last = p.i;
            count++;
            p = p.next;
          }
          return JSON.stringify({ count, last, distinct: cloned !== root });
        })()
        """
    )
    assert json.loads(out) == {"count": 100000, "last": 99999, "distinct": True}
