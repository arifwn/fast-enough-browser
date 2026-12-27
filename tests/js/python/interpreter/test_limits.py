"""Deep recursion, endless loops, budgets and interrupts."""

import os
import subprocess
import threading
from pathlib import Path

import pytest

from fastenough import js

LOOPS = [
    "for (;;);",
    "for (;;) {}",
    "while (true) {}",
    "do ; while (true)",
    "a: while (1) { continue a }",
    "for (let i = 0; ; i++) {}",
    "var n = 0; for (; ; n++) n",
]


@pytest.mark.parametrize("source", LOOPS)
def test_the_step_budget_stops_a_loop(make_run, source):
    with pytest.raises(js.Terminated):
        make_run(steps=5000)(source)


@pytest.mark.parametrize("source", LOOPS)
def test_interrupt_stops_a_loop(run, source):
    timer = threading.Timer(0.05, run.agent.interrupt)
    timer.start()
    try:
        with pytest.raises(js.Terminated):
            run(source)
    finally:
        timer.cancel()
    assert run("1") == 1.0


def test_a_script_cannot_catch_termination(make_run):
    run = make_run(steps=2000)
    with pytest.raises(js.Terminated):
        run("var x; try { for (;;); } catch { x = 1 } finally { x = 2 }")
    assert run("x") == js.Undefined


def test_the_default_depth_is_a_range_error(run):
    source = """
    var depth = 0;
    function f() { depth++; f() }
    try { f() } catch (e) { e.constructor.name + ': ' + e.message }
    """
    assert run(source) == "RangeError: Maximum call stack size exceeded"
    assert run("depth") == 9999.0


DEEP = "function f(n) { return n === 0 ? 0 : 1 + f(n - 1) } f(100000)"


@pytest.mark.slow
def test_deep_recursion(make_run):
    assert make_run(call_depth=200_000)(DEEP) == 100000.0


OLD_PYTHON = Path("/home/arif/.asdf/installs/python/3.11.13/bin/python")
SOURCE = Path(__file__).parents[4] / "src"
ON_OLD_PYTHON = f"""
import sys
sys.path.insert(0, sys.argv[1])
from fastenough.js.python.engine import PythonEngine
from fastenough.js.api.limits import Limits

assert sys.version_info[:2] == (3, 11)
agent = PythonEngine().create_agent(limits=Limits(call_depth=200_000))
print(agent.create_realm().evaluate_script({DEEP!r}))
"""


@pytest.mark.slow
@pytest.mark.skipif(not os.access(OLD_PYTHON, os.X_OK), reason="needs CPython 3.11")
def test_deep_recursion_on_python_3_11():
    result = subprocess.run(
        [str(OLD_PYTHON), "-c", ON_OLD_PYTHON, str(SOURCE)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode, result.stderr) == (0, "")
    assert result.stdout.strip() == "100000.0"
