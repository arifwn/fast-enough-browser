"""CommonJS through ``python -m fastenough.js``. Only exit status and parts of
messages are asserted: the output format is the command line's.
"""

import subprocess
import sys

import pytest


def run(cwd, *args, stdin=None):
    done = subprocess.run(
        [sys.executable, "-m", "fastenough.js", *args],
        check=False,
        cwd=cwd,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return done.returncode, done.stdout, done.stderr


@pytest.fixture
def tree(make_tree):
    return make_tree(
        {
            "main.js": "#!/usr/bin/env node\nconsole.log(require('./x'));",
            "x.js": "module.exports = 'from x';",
            "bad.js": "require('./nothing');",
            "dir/index.js": "console.log('index');",
        }
    )


@pytest.mark.parametrize("main", ["main.js", "main", "./main.js"])
def test_the_main_file(tree, main):
    assert run(tree, main) == (0, "from x\n", "")


def test_a_directory_as_main(tree):
    assert run(tree, "dir") == (0, "index\n", "")


@pytest.mark.parametrize(
    ("main", "resolved"),
    [("nope.js", "nope.js"), ("./nope.js", "nope.js"), ("dir/../nope.js", "nope.js")],
)
def test_a_missing_main_file(tree, main, resolved):
    code, out, err = run(tree, main)
    assert (code, out) == (1, "")
    assert f"Cannot find module '{tree}/{resolved}'" in err


def test_a_trailing_slash_on_the_main_file(make_tree):
    # As Node, which normalises the path first: the file wins.
    root = make_tree({"s.js": "console.log('f')", "s/index.js": "console.log('i')"})
    assert run(root, "s/") == (0, "f\n", "")


def test_a_failing_require(tree):
    code, _, err = run(tree, "bad.js")
    assert code == 1
    assert "Cannot find module './nothing'" in err
    assert f"- {tree}/bad.js" in err


def test_require_in_eval(tree):
    assert run(tree, "-e", "console.log(require('./x'))") == (0, "from x\n", "")
    assert run(tree, "-p", "require('./x')") == (0, "from x\n", "")
    assert run(tree, "-", stdin="console.log(require('./x'))")[:2] == (0, "from x\n")


def test_an_es_module_main_file(make_tree):
    root = make_tree({"m.mjs": "export default 1;"})
    code, _, err = run(root, "m.mjs")
    assert code == 1
    assert "not supported yet" in err
