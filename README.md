# fast-enough-browser

A web browser written in pure Python, with no runtime dependencies outside the standard library. Early stage: only the DOM layer and a CSS selector engine exist so far.

The browser is built from modules meant to be reusable on their own: `dom` (HTML parsing and DOM), `css`, `js` (a pure Python JavaScript engine), `net`, `renderer` (graphics buffer, PNG or text-mode output) and `ui` (the standalone browser). See [docs/](docs/README.md) for the design, starting with [docs/architecture.md](docs/architecture.md).

## Getting started

### 1. Prerequisites

- Python 3.15 or newer. Check with `python3 --version`. The exact version the project is developed against is pinned in `.tool-versions`. If you use [asdf](https://asdf-vm.com/) or [mise](https://mise.jdx.dev/), run `asdf install` or `mise install` in the repo to get it. Otherwise install 3.15 with [pyenv](https://github.com/pyenv/pyenv) or from [python.org](https://www.python.org/downloads/).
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
- the `feb` command,
- the dev tools from the `dev` group in `pyproject.toml` (pytest, ruff).

### 5. Run the tests

```sh
pytest
```

All tests should pass. To run a subset:

```sh
pytest tests/dom/test_element.py                                    # one file
pytest tests/dom/test_element.py::test_invalid_selector_raises      # one test
pytest -k query_selector                                            # tests whose name matches
```

Tests import the installed package, so if you see `ModuleNotFoundError: No module named 'fastenough'`, the virtual environment is not active or step 4 was skipped.

### 6. Run the app

```sh
python -m fastenough.browser [URL]   # or: feb [URL], python -m fastenough [URL]
```

The launcher picks the best user interface that can run: a native shell if its extra is installed (`pip install fastenough[gnome]` on Linux, `fastenough[macos]` on macOS), otherwise the terminal shell, which needs nothing beyond `pip install fastenough`. Choose one explicitly with `--shell`, for example `--shell terminal`, and run `--list-shells` to see each shell and why it can or cannot run. None of the shells are implemented yet, so for now each one only says so.

## Writing tests

Tests use pytest and live under `tests/`, mirroring the package layout (`tests/dom/` covers `src/fastenough/dom/`). Name files `test_*.py`, write plain functions with `assert`, and put fixtures in the nearest `conftest.py` (for example `tests/dom/conftest.py`). Warnings are treated as errors.

## Linting and formatting

```sh
ruff check .
ruff format .
```

Before opening a pull request, run `pytest`, `ruff check .` and `ruff format --check .`.

## License

fastenough is licensed under the [Mozilla Public License 2.0](LICENSE) (see [ADR 0013](docs/adr/0013-license-mpl-2.md)). You can use it from code under any license, proprietary included. If you distribute a modified version of a fastenough file, that file's source must stay available under MPL-2.0. Release 0.0.1 was published under GPL-3.0-only.

> This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy of the MPL was not distributed with this file, You can obtain one at https://mozilla.org/MPL/2.0/.

Bundled third-party material keeps its own license: the user-agent stylesheet `src/fastenough/css/data/default_css/html.css` (BSD 3-Clause, WHATWG) and the test suites under `tests/data/`, each with its own `LICENSE`.
