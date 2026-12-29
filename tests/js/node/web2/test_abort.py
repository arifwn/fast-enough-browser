"""Tests for ``AbortController`` and ``AbortSignal``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

DATA_DIR = Path(__file__).parent / "data"
DATA = json.loads((DATA_DIR / "abort.json").read_text(encoding="utf-8"))
SCRIPT = (DATA_DIR / "abort.js").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def runtime():
    rt = Runtime()
    rt.run_script(SCRIPT, url=str(DATA_DIR / "abort.js"))
    return rt


def test_lazy_globals():
    rt = Runtime()
    res = rt.realm.evaluate_script(
        """
        (() => {
          const dCtrl = Object.getOwnPropertyDescriptor(globalThis, 'AbortController');
          const dSig = Object.getOwnPropertyDescriptor(globalThis, 'AbortSignal');
          return JSON.stringify({
            lazy: typeof dCtrl.get === 'function' && typeof dSig.get === 'function',
            nonEnum: !dCtrl.enumerable && !dSig.enumerable,
            ok: typeof AbortController === 'function' && typeof AbortSignal === 'function',
          });
        })()
        """
    )
    assert json.loads(res) == {"lazy": True, "nonEnum": True, "ok": True}


def test_abort_matches_node(runtime):
    got = json.loads(
        runtime.run_script("JSON.stringify(runAbortCases())", url="[eval]")
    )

    assert got["controllerBasic"] == DATA["controllerBasic"]
    assert got["reasons"] == DATA["reasons"]
    assert got["throwIfAborted"] == DATA["throwIfAborted"]
    assert got["anyCases"] == DATA["anyCases"]
    assert got["listenerWithSignal"] == DATA["listenerWithSignal"]


def test_abort_errors_match_node(runtime):
    got = json.loads(
        runtime.run_script("JSON.stringify(runAbortCases().errors)", url="[eval]")
    )
    for key, expected in DATA["errors"].items():
        actual = got[key]
        assert actual["err"] == expected["err"], key
        assert actual["name"] == expected["name"], key
        assert actual["code"] == expected["code"], key
        if key in ("anyNonIter", "anyBadElem"):
            assert actual["message"], key
        else:
            assert actual["message"] == expected["message"], key


def test_abort_signal_timeout_is_unrefd_and_fires():
    rt = Runtime()
    now = [0.0]
    rt.loop.clock = lambda: now[0]
    rt.loop.sleep = lambda ms: now.__setitem__(0, now[0] + ms)

    # An unreferenced AbortSignal.timeout(5000) alone must not keep the loop alive.
    rt.run_script(
        """
        (() => {
          globalThis._unrefSig = AbortSignal.timeout(5000);
        })()
        """,
        url="[eval]",
    )
    assert rt.run_loop() == 0
    assert rt.realm.evaluate_script("globalThis._unrefSig.aborted") is False
    assert now[0] == 0.0

    # With a referenced timer keeping the loop alive past 10ms, timeout fires.
    rt2 = Runtime()
    now2 = [0.0]
    rt2.loop.clock = lambda: now2[0]
    rt2.loop.sleep = lambda ms: now2.__setitem__(0, now2[0] + ms)
    rt2.run_script(
        """
        (() => {
          const s = AbortSignal.timeout(10);
          globalThis._timeoutInfo = null;
          s.addEventListener('abort', () => {
            globalThis._timeoutInfo = {
              aborted: s.aborted,
              isDomEx: s.reason instanceof DOMException,
              name: s.reason.name,
              code: s.reason.code,
              msg: s.reason.message,
            };
          });
          setTimeout(() => {}, 25);
        })()
        """,
        url="[eval]",
    )
    rt2.run_loop()
    info = json.loads(
        rt2.realm.evaluate_script("JSON.stringify(globalThis._timeoutInfo)")
    )
    assert info == {
        "aborted": True,
        "isDomEx": True,
        "name": "TimeoutError",
        "code": 23,
        "msg": "The operation was aborted due to timeout",
    }


def test_abort_integrates_with_events_once_and_timers_promises():
    rt = Runtime()
    rt.run_script(
        """
        (() => {
          const events = require('events');
          const timersPromises = require('timers/promises');
          const ac = new AbortController();
          const et = new EventTarget();
          globalThis._results = [];
          events.once(et, 'never', { signal: ac.signal }).catch((e) => {
            globalThis._results.push(['eventsOnce', e.name, e.code, e.cause.name]);
          });
          timersPromises.setTimeout(1000, 'val', { signal: ac.signal }).catch((e) => {
            globalThis._results.push(['timersPromise', e.name, e.code, e.cause.name]);
          });
          ac.abort();
        })()
        """,
        url="[eval]",
    )
    rt.run_loop()
    results = json.loads(
        rt.realm.evaluate_script("JSON.stringify(globalThis._results)")
    )
    assert sorted(results) == [
        ["eventsOnce", "AbortError", "ABORT_ERR", "AbortError"],
        ["timersPromise", "AbortError", "ABORT_ERR", "AbortError"],
    ]
