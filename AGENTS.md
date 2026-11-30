# CLAUDE.md

This file provides guidance to AI Coding Agent when working with code in this repository.

## Project

`fastenough` is an early-stage web browser written in Python (GPLv3). Most of it is still scaffolding: the CLI entry point only prints "coming soon...", and `fastenough/js`, `fastenough/renderer`, `fastenough/ui` and `fastenough/utils` are empty directories reserved for future subsystems. The only real code so far is the DOM layer.

## Environment

- Python 3.10.7, pinned in `.tool-versions` (asdf). `.venv/bin/python` is a symlink into the asdf 3.10.7 install, so the venv only works when that asdf version is installed.
- Dependencies are pinned in `requirements.txt`: `lxml` + `cssselect` (HTML parsing and CSS selector matching), `html5lib`, and `pygame` (intended for rendering/UI).

```sh
pip install -r requirements.txt
pip install -e .            # installs the package and the `feb` console script
```

## Commands

```sh
python -m fastenough        # run the app (same as the `feb` console script)
python ./tests/runtests.py  # run all tests
```

`tests/runtests.py` discovers `*_test.py` files in each subdirectory of `tests/` (e.g. `tests/dom/`) and runs each as a separate suite. It does not set a non-zero exit code on failure, so read the output. Test files must end in `_test.py`, not the `test_*.py` default.

Running a single test file or test, from the repo root:

```sh
python -m unittest discover -s tests/dom -p 'placeholder_test.py' -t .
python -m unittest tests.dom.placeholder_test.TestStringMethods.test_upper
```

When tests import `fastenough`, the package must be importable: run from the repo root with `python -m unittest`, or install it with `pip install -e .` (running `tests/runtests.py` directly puts `tests/` on `sys.path`, not the repo root).

## Architecture

- `fastenough/__init__.py` holds `__version__` (read by `setup.cfg`) and `execute_from_command_line()`, the entry point used by both `__main__.py` and the `feb` script.
- `fastenough/dom/`: `DOMLoader.from_string(html)` parses HTML with lxml's `etree.HTMLParser` and wraps the tree in a `DOMElement`. `DOMElement` exposes a browser-style API (`queryselector`, `queryselectorall` via `lxml.cssselect.CSSSelector`); `children`, `text`, `attributes`, `class_list` and `computed_style` are stubs.
- `fastenough/css/data/default_css/html.css` is the user-agent stylesheet (taken from WebKit/KHTML, LGPL header retained). The CSS engine that will consume it does not exist yet.

Packaging metadata lives in `setup.cfg`; `setup.py` is a minimal shim for editable installs.
