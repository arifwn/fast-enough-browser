# AGENTS.md

This file provides guidance to AI Coding Agent when working with code in this repository.

## Project

`fastenough` is an early-stage web browser written in Python (GPLv3). Most of it is still scaffolding: the CLI entry point only prints "coming soon...", and `fastenough/js`, `fastenough/renderer`, `fastenough/ui` and `fastenough/utils` are empty directories reserved for future subsystems. The only real code so far is the DOM layer.

There is no rendering/UI dependency yet. `pygame` was removed because upstream has no Python 3.15 support; when the renderer starts, `pygame-ce` is the intended candidate (it is a drop-in `import pygame` replacement).

## Environment

- Python 3.15.2, pinned in the committed `.tool-versions` (asdf/mise). `.venv/bin/python` is a symlink into the asdf 3.15.2 install, so the venv only works when that asdf version is installed.
- Runtime dependencies are pinned in `pyproject.toml` (`requires-python = ">=3.15"`): `lxml==6.2.1` (HTML parsing) and `cssselect==1.6.0` (CSS selector matching, pulled in via `lxml.cssselect`).
- Dev tools live in PEP 735 dependency groups in `pyproject.toml`: `test` (pytest), `lint` (ruff), and `dev` (both). Installing groups needs pip >= 25.1.
- `html5lib`, `six` and `webencodings` were removed: nothing imported them and html5lib has been unmaintained since 2020. Parsing is done by lxml.

```sh
python -m venv .venv                  # only needed if .venv is missing
.venv/bin/pip install --upgrade pip   # --group needs pip >= 25.1
.venv/bin/pip install -e . --group dev
```

`.tool-versions` is committed and is the single source for the exact interpreter version (asdf and mise read it). When bumping Python, update it together with `requires-python` and the ruff `target-version` in `pyproject.toml` as needed. The step-by-step setup for new contributors lives in `README.md` ("Getting started"); keep it in sync when setup changes.

## Commands

```sh
python -m fastenough                  # run the app (same as the `feb` console script)
.venv/bin/pytest                      # run all tests
.venv/bin/pytest tests/dom/test_element.py::test_invalid_selector_raises  # one test
.venv/bin/ruff check .                # lint
.venv/bin/ruff format .               # format
```

Run `pytest`, `ruff check .` and `ruff format --check .` before considering a change done.

## Testing

- pytest only, configured under `[tool.pytest]` in `pyproject.toml` (native TOML config, pytest >= 9).
- Test files are `tests/**/test_*.py`, mirroring the package layout (`tests/dom/` for `fastenough/dom/`). Write plain `assert`-style test functions, not `unittest.TestCase` classes. Use `pytest.mark.parametrize` for input tables and `pytest.raises` for errors.
- `--import-mode=importlib` is set, so `tests/` has no `__init__.py` files and test modules cannot import each other. Put shared fixtures in `conftest.py` (`tests/conftest.py` provides `loader` and `document`, a parsed sample page).
- Tests import the installed package, so `pip install -e .` is required.
- `strict = true` turns unknown markers/config keys and unexpected xfail passes into errors, and `filterwarnings = ["error"]` turns warnings into failures. Fix the cause, or add a narrowly scoped `filterwarnings` entry with a comment explaining why.
- `tests/test_package.py` checks that the user-agent stylesheet is reachable via `importlib.resources`. When adding non-Python files to the package, add them to `[tool.setuptools.package-data]` too, or they will be missing from built wheels (editable installs hide this).

## Architecture

- `fastenough/__init__.py` holds `__version__` (read by `pyproject.toml`) and `execute_from_command_line()`, the entry point used by both `__main__.py` and the `feb` script.
- `fastenough/dom/`: `DOMLoader().from_string(html)` parses HTML with a per-instance lxml `etree.HTMLParser` (lxml parsers are not thread-safe) and wraps the tree in a `DOMElement`. `DOMElement` exposes a browser-style API (`queryselector`, which returns `None` when nothing matches, and `queryselectorall` via `lxml.cssselect.CSSSelector`); `children`, `text`, `attributes` and `class_list` are stubs. Per-element state such as `computed_style` is set in `__init__`, never as mutable class attributes.
- `fastenough/css/data/default_css/html.css` is the user-agent stylesheet (taken from WebKit/KHTML, LGPL header retained). The CSS engine that will consume it does not exist yet. It is shipped via `[tool.setuptools.package-data]`; load it with `importlib.resources.files("fastenough")`, not a filesystem path.

Packaging metadata, dependencies, the `feb` entry point, and pytest/ruff config live in `pyproject.toml` (setuptools backend, version read dynamically from `fastenough.__version__`). There is no `setup.py`/`setup.cfg`, no `requirements.txt`, and no separate `pytest.ini`/`ruff.toml`.
