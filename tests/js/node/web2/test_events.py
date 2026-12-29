"""Tests for ``DOMException``, ``Event``, ``CustomEvent``, and ``EventTarget``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

DATA_DIR = Path(__file__).parent / "data"
DATA = json.loads((DATA_DIR / "events_web.json").read_text(encoding="utf-8"))
SCRIPT = (DATA_DIR / "events_web.js").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def runtime():
    rt = Runtime()
    rt.run_script(SCRIPT, url=str(DATA_DIR / "events_web.js"))
    return rt


def test_lazy_globals():
    rt = Runtime()
    res = rt.realm.evaluate_script(
        """
        (() => {
          const names = ['DOMException', 'Event', 'CustomEvent', 'EventTarget'];
          const before = names.map((n) => {
            const d = Object.getOwnPropertyDescriptor(globalThis, n);
            return typeof d.get === 'function' && !d.enumerable && d.configurable;
          });
          const loaded = [DOMException, Event, CustomEvent, EventTarget];
          return JSON.stringify({
            before,
            loaded: loaded.every((x) => typeof x === 'function'),
          });
        })()
        """
    )
    assert json.loads(res) == {
        "before": [True, True, True, True],
        "loaded": True,
    }


def test_events_web_matches_node(runtime):
    got = json.loads(
        runtime.run_script("JSON.stringify(runEventsWebCases())", url="[eval]")
    )

    assert got["domExceptionConstants"] == DATA["domExceptionConstants"]
    assert got["domExceptionInstances"] == DATA["domExceptionInstances"]
    assert got["eventMeta"] == DATA["eventMeta"]
    assert got["dispatchOrder"] == DATA["dispatchOrder"]
    assert got["passiveAndStop"] == DATA["passiveAndStop"]


def test_events_web_errors_match_node(runtime):
    got = json.loads(
        runtime.run_script("JSON.stringify(runEventsWebCases().errors)", url="[eval]")
    )
    for key, expected in DATA["errors"].items():
        actual = got[key]
        assert actual["err"] == expected["err"], key
        assert actual["name"] == expected["name"], key
        assert actual["code"] == expected["code"], key
        if key in ("addBadListener", "dispatchBad"):
            assert "Received" in actual["message"], key
        else:
            assert actual["message"] == expected["message"], key


def test_throwing_listener_reports_uncaught_on_next_tick():
    rt = Runtime()
    rt.run_script(
        """
        (() => {
          const et = new EventTarget();
          globalThis._order = [];
          process.on('uncaughtException', (err) => {
            globalThis._order.push('uncaught:' + err.message);
          });
          et.addEventListener('go', () => {
            globalThis._order.push('L1');
            throw new Error('boom1');
          });
          et.addEventListener('go', () => {
            globalThis._order.push('L2');
          });
          const ok = et.dispatchEvent(new Event('go'));
          globalThis._order.push('ret:' + ok);
        })()
        """,
        url="[eval]",
    )
    rt.run_loop()
    order = json.loads(rt.realm.evaluate_script("JSON.stringify(globalThis._order)"))
    assert order == ["L1", "L2", "ret:true", "uncaught:boom1"]


def test_events_once_accepts_event_target():
    rt = Runtime()
    rt.run_script(
        """
        (() => {
          const events = require('events');
          const et = new EventTarget();
          globalThis._onceVal = null;
          events.once(et, 'ping').then((args) => {
            globalThis._onceVal = args[0].detail;
          });
          et.dispatchEvent(new CustomEvent('ping', { detail: 'pong' }));
        })()
        """,
        url="[eval]",
    )
    rt.run_loop()
    assert rt.realm.evaluate_script("globalThis._onceVal") == "pong"
