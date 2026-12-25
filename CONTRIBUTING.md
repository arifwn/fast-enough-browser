# Contributing to fastenough

## Getting started

### 1. Prerequisites

- Python 3.15 or newer for development. The package itself supports Python 3.11 and newer, every CPython version still in support, but day-to-day work happens on the latest release and the other versions are tested when a release is cut (see "Releasing" below). Check with `python3 --version`. The exact version the project is developed against is pinned in `.tool-versions`. If you use [asdf](https://asdf-vm.com/) or [mise](https://mise.jdx.dev/), run `asdf install` or `mise install` in the repo to get it. Otherwise install 3.15 with [pyenv](https://github.com/pyenv/pyenv) or from [python.org](https://www.python.org/downloads/).
- Git.

### 2. Get the code

```sh
git clone https://github.com/arifwn/fast-enough-browser.git
cd fast-enough-browser
```

### 3. Create and activate a virtual environment

```sh
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
```

Make sure `python3` here is the 3.15 interpreter (for example `python3.15 -m venv .venv`). The venv is tied to the interpreter that created it. Your prompt should now show `(.venv)`, and `python --version` should report 3.15.

### 4. Install dependencies

```sh
python -m pip install --upgrade pip
python -m pip install -e . --group dev
```

The first command upgrades pip, because installing dependency groups (`--group`) needs pip 25.1 or newer. The second installs:

- the `fastenough` package itself in editable mode, so code changes take effect without reinstalling,
- the `fastenough` command,
- the dev tools from the `dev` group in `pyproject.toml` (pytest, pytest-xdist, ruff).

### 5. Run the tests

```sh
pytest
```

All tests should pass. To run a subset:

```sh
pytest tests/dom/test_element.py                                    # one file
pytest tests/dom/test_element.py::test_invalid_selector_raises      # one test
pytest -k query_selector                                            # tests whose name matches
pytest -m "not slow"                                                # everything but the slow tests (about 2 minutes)
pytest -n auto                                                      # the whole suite on every core
```

Tests import the installed package, so if you see `ModuleNotFoundError: No module named 'fastenough'`, the virtual environment is not active or step 4 was skipped.

### 6. Run the app

```sh
python -m fastenough.browser [URL]   # or: fastenough [URL], python -m fastenough [URL]
```

The launcher picks the best user interface that can run: a native shell for the platform if one can, otherwise the terminal shell, which needs nothing beyond `pip install fastenough`. Only the terminal shell is implemented so far. Choose one explicitly with `--shell`, for example `--shell terminal`, and run `--list-shells` to see each shell and why it can or cannot run. `python -m fastenough.ui.term.demo` shows the terminal layer without loading a page.

## Writing tests

Tests use pytest and live under `tests/`, mirroring the package layout (`tests/dom/` covers `src/fastenough/dom/`). Name files `test_*.py`, write plain functions with `assert`, and put fixtures in the nearest `conftest.py` (for example `tests/dom/conftest.py`). Warnings are treated as errors.

## Linting and formatting

```sh
ruff check .
ruff format .
```

Before opening a pull request, run the whole suite (`pytest -n auto`), `ruff check .` and `ruff format --check .`. While you work, the tests of the files you changed and `pytest -m "not slow"` are enough (see `docs/testing.md`, "Running tests"). A new test that takes about a second or more gets `@pytest.mark.slow`.

## Supporting older Python versions

Development uses the latest CPython (pinned in `.tool-versions`), while the published package supports every version the Python Software Foundation still maintains (`requires-python = ">=3.11"` today). Two rules keep that working without testing every version on every change:

- Ruff's `target-version` is the oldest supported version (`py311`), so `ruff check .` reports syntax that older interpreters reject, such as `type X = ...` aliases or an unparenthesized `except A, B:`.
- Every module that has annotations starts with `from __future__ import annotations`. Python 3.11 to 3.13 evaluate annotations when a function or class is defined, so an annotation naming a class defined later in the module raises `NameError` at import time there.

When a CPython version reaches its end of life, raise `requires-python` and ruff's `target-version` together (the classifiers do not list individual versions; `requires-python = ">=3.11"` is the only place the range lives).

## Releasing

First update the public suffix list that `net` ships, and commit the result if it changed:

```sh
.venv/bin/python tools/update_public_suffixes.py
```

Before cutting a release, run the whole test suite on every supported CPython version, not only the development one. With the interpreters installed (asdf, mise, pyenv or uv), for each version:

```sh
python3.11 -m venv /tmp/feb-3.11
/tmp/feb-3.11/bin/pip install . pytest==9.2.0
/tmp/feb-3.11/bin/python -m pytest -q -p no:cacheprovider
```

`pip install .` (not `-e`) tests the package as it is installed from a wheel. Run the versions one after another: the scaling tests measure time, and suites running in parallel slow each other down enough to fail them.

