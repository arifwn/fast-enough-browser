# AGENTS.md

This file provides guidance to AI Coding Agent when working with code in this repository.

## Project

`fastenough` is an early-stage web browser written in Python (GPLv3). Most of it is still scaffolding: the CLI entry point only prints "coming soon...", and `fastenough/js`, `fastenough/renderer`, `fastenough/ui` and `fastenough/utils` are empty directories reserved for future subsystems. The only real code so far is the DOM layer.

There is no rendering/UI dependency yet. `pygame` was removed because upstream has no Python 3.15 support; when the renderer starts, `pygame-ce` is the intended candidate (it is a drop-in `import pygame` replacement).

## Environment

- Python 3.15.2, pinned in `.tool-versions` (asdf). `.venv/bin/python` is a symlink into the asdf 3.15.2 install, so the venv only works when that asdf version is installed.
- Dependencies are pinned in `pyproject.toml` (`requires-python = ">=3.15"`): `lxml==6.2.1` (HTML parsing) and `cssselect==1.6.0` (CSS selector matching, pulled in via `lxml.cssselect`).
- `html5lib`, `six` and `webencodings` were removed: nothing imported them and html5lib has been unmaintained since 2020. Parsing is done by lxml.

```sh
python -m venv .venv        # only needed if .venv is missing
.venv/bin/pip install -e .  # installs dependencies, the package and the `feb` script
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

`tests/` and `tests/dom/` have `__init__.py` files so that `unittest discover` can import them as packages; without them discovery fails on Python 3.15. When tests import `fastenough`, the package must be importable: run from the repo root with `python -m unittest`, or install it with `.venv/bin/pip install -e .` (running `tests/runtests.py` directly puts `tests/` on `sys.path`, not the repo root).

## Architecture

- `fastenough/__init__.py` holds `__version__` (read by `pyproject.toml`) and `execute_from_command_line()`, the entry point used by both `__main__.py` and the `feb` script.
- `fastenough/dom/`: `DOMLoader.from_string(html)` parses HTML with lxml's `etree.HTMLParser` and wraps the tree in a `DOMElement`. `DOMElement` exposes a browser-style API (`queryselector`, `queryselectorall` via `lxml.cssselect.CSSSelector`); `children`, `text`, `attributes`, `class_list` and `computed_style` are stubs.
- `fastenough/css/data/default_css/html.css` is the user-agent stylesheet (taken from WebKit/KHTML, LGPL header retained). The CSS engine that will consume it does not exist yet.

Packaging metadata, dependencies and the `feb` entry point live in `pyproject.toml` (setuptools backend, version read dynamically from `fastenough.__version__`). There is no `setup.py`/`setup.cfg` and no `requirements.txt`.
