# Testing

This document describes how `fastenough` is tested. It follows common practice in the Python community: pytest, plain `assert` statements, fixtures, a `tests/` tree separate from the package, coverage.py for coverage, and nox for running the suite across interpreters. Items marked **(planned)** are not set up yet. Everything else reflects the current configuration in `pyproject.toml`.

## Principles

- **Test behaviour, not implementation.** Tests use each module's public API and check observable results. This matters especially for `dom`, whose parser combines the WHATWG tokenizer with a simplified tree builder that will grow into the full insertion-mode algorithm. Tests that check the resulting tree through `tag_name`, `children` and `text_content` survive that replacement.
- **Fast and deterministic.** The default test run finishes in seconds, needs no network, no display and no third-party services, and gives the same result every time.
- **Each module is tested on its own.** Tests for a module import only that module and its allowed dependencies ([ADR 0003](adr/0003-module-boundaries-and-dependency-direction.md)). That way the module stays reusable, and failures point at the right module.
- **Standards are measured with their official test suites.** Hand-written unit tests cover our API and edge cases. Spec conformance is tracked with the suites the standards bodies and other implementers maintain.
- **Warnings are errors.** Deprecations and resource warnings surface immediately instead of piling up.

## Tools

| Tool | Purpose | Status |
| --- | --- | --- |
| [pytest](https://docs.pytest.org/) | Test runner and framework. | In use (`test` dependency group) |
| [pytest-xdist](https://pytest-xdist.readthedocs.io/) | Runs the suite on several cores (`-n auto`). | In use (`test` dependency group) |
| [coverage.py](https://coverage.readthedocs.io/) via [pytest-cov](https://pytest-cov.readthedocs.io/) | Line and branch coverage. | Planned |
| [Hypothesis](https://hypothesis.readthedocs.io/) | Property-based testing for parsers, serializers and value conversion. | Planned |
| [nox](https://nox.thea.codes/) | Run tests, lint and docs checks in fresh virtualenvs across Python versions. | Planned |
| GitHub Actions | CI running the nox sessions on Linux, macOS and Windows. | Planned |

All of these are development dependencies, declared in PEP 735 dependency groups in `pyproject.toml`. They are never runtime dependencies, so they do not conflict with the stdlib-only policy ([ADR 0002](adr/0002-pure-python-and-dependency-policy.md)). `unittest` is not used for new tests. pytest can still run `unittest` style tests, but the project standard is plain functions.

## Configuration

pytest is configured under `[tool.pytest]` in `pyproject.toml` (native TOML configuration, pytest 9 and newer). There is no `pytest.ini`, `setup.cfg` or `tox.ini`.

| Setting | Why |
| --- | --- |
| `testpaths = ["tests"]` | `pytest` with no arguments runs the whole suite and nothing else. |
| `--import-mode=importlib` | Test files are imported without modifying `sys.path`, so `tests/` needs no `__init__.py` files and test modules cannot import each other by accident. This is the mode pytest recommends for new projects. |
| `-ra` | Prints a short summary of skips, xfails and errors at the end of the run. |
| `strict = true` | Unregistered markers, unknown config keys, and unexpected xfail passes become errors. |
| `filterwarnings = ["error"]` | Every warning fails the test that triggered it. |

Tests run against the **installed** package (`pip install -e . --group dev`), not against the source tree on `sys.path`. The `src/` layout ([ADR 0007](adr/0007-src-layout.md)) guarantees this: `src/fastenough` is not importable from the repository root without installing. Combined with `importlib` import mode, this catches packaging mistakes, such as a data file missing from `[tool.setuptools.package-data]`, which `tests/test_package.py` checks.

## Layout

```
tests/
  test_package.py             packaging checks: version, bundled data files
  test_cli.py                 the fastenough entry point
  test_dependencies.py        stdlib-only and dependency-direction checks
  data/                       shared input files, conformance suites (each with its LICENSE)
    html5lib-tests/           vendored html5lib-tests (LICENSE, SOURCE, tree-construction/, tokenizer/)
  dom/
    conftest.py               dom fixtures (sample documents, parsers)
    test_attributes.py
    test_element.py
    test_fragment.py
    test_nodes.py
    test_parser.py
    test_serialize.py
    test_templates.py
    test_tokenizer.py         tokenizer API behaviours (state switching, errors, ...)
    conformance/
      expected_failures.txt   known tree-construction failures, grouped by cause
      suite.py                .dat parser and tree dump shared with the updater
      test_tree_construction.py
      tokenizer_expected_failures.txt  hand-maintained, currently empty
      tokenizer_suite.py      .test loader and token comparison shared with the runner
      test_tokenizer.py
  css/
  js/
  net/
  renderer/
  ui/
```

Repository-level developer scripts live in `tools/`. `tools/update_html5lib_expected_failures.py` regenerates `tests/dom/conformance/expected_failures.txt` from the vendored tree-construction suite. `tools/bench_parse.py` times `dom.parse` (and optionally the tokenizer alone with `--tokenizer`) on a deterministic 1 MB synthetic page, a deterministic 1 MB content-heavy page (character references, comments and inline scripts), and the concatenated tree-construction `#data` inputs, best of 5. The tokenizer expected-failures file is edited by hand (there is no generator for it).

Rules:

- `tests/<module>/` mirrors `src/fastenough/<module>/`, and `tests/<module>/test_<file>.py` covers `src/fastenough/<module>/<file>.py` where that mapping makes sense. Larger behaviours can get their own file named after the behaviour (`test_adoption_agency.py`).
- File names are `test_*.py`. Test functions are `test_*` and are named after the behaviour they check, written as a sentence: `test_query_selector_returns_none_without_match`, not `test_queryselector_3`.
- Fixtures live in the closest `conftest.py` that covers every test using them. Module-specific fixtures belong in `tests/<module>/conftest.py` (for example `tests/dom/conftest.py` provides `document`, a parsed sample page). A root `tests/conftest.py` is only for fixtures that several modules share, and there are none yet.
- Test input that is larger than a few lines goes into `tests/data/` (or `tests/<module>/data/`), not inline strings. Read it relative to the test file with `pathlib.Path(__file__).parent`.

## Writing tests

Use plain functions with `assert`. pytest's assertion rewriting shows the compared values on failure, so custom messages are rarely needed.

```python
import pytest

from fastenough import dom


@pytest.mark.parametrize(
    ("selector", "expected_tag"),
    [
        pytest.param("#main", "div", id="id"),
        pytest.param(".intro", "p", id="class"),
        pytest.param("div > p", "p", id="child-combinator"),
    ],
)
def test_query_selector_returns_first_match(document, selector, expected_tag):
    element = document.query_selector(selector)

    assert element.tag_name == expected_tag


def test_invalid_selector_raises(document):
    with pytest.raises(dom.SelectorError, match="expected a selector"):
        document.query_selector("p >")
```

Conventions:

- **Arrange, act, assert.** Separate the three parts with blank lines, and test one behaviour per function.
- **Parametrize** tables of inputs instead of looping inside a test. Use `pytest.param(..., id=...)` when the default ids are unreadable.
- **`pytest.raises(..., match=...)`** for exceptions, always with `match` when the message matters, so the test cannot pass because of an unrelated error of the same type.
- **Fixtures over setup code.** Prefer small fixtures composed together, with the default function scope. Use wider scopes (`module`, `session`) only for expensive, immutable resources such as a loaded conformance suite.
- **Built-in fixtures** instead of hand-rolled helpers: `tmp_path` for files, `capsys` for output, `monkeypatch` for environment variables and attributes, `caplog` for logging.
- **No real network.** `net` tests start a local `http.server` in a fixture (on `127.0.0.1`, port 0) or use `file:` and `data:` URLs. Tests that must touch the internet are not part of the suite.
- **No sleeping.** Code that waits (timers, the event loop, timeouts) takes an injectable clock, so tests can advance time explicitly.
- **Mocks sparingly.** Prefer real objects, then simple fakes that implement a protocol (a fake `Surface`, a fake loader), then `unittest.mock` as a last resort. Interfaces such as the CSS element protocol and `js.api` exist partly so that fakes are easy to write.
- **Mark expected failures with a reason**: `@pytest.mark.xfail(reason="...", strict=True)`. `strict` is already the global default, so a test that starts passing fails until the marker is removed.
- **Skip with a reason**, and only for environment limits (`pytest.importorskip("pygame")` in an optional `ui` shell test, or a platform check), never to hide a bug.

## Markers

Markers are registered under `[tool.pytest]` `markers` in `pyproject.toml`. With `strict = true`, an unregistered marker is an error. Registered markers:

| Marker | Meaning | Run by default |
| --- | --- | --- |
| `conformance` | Generated from an external conformance suite (html5lib-tests, css-parsing-tests, Test262). | Yes |
| `slow` | Takes about a second or more (large conformance suites, adversarial and scaling tests, benchmarks used as tests). Mark the whole test function when any of its cases is that slow. | Yes, deselect with `-m "not slow"` |

Planned marker:

| Marker | Meaning | Run by default |
| --- | --- | --- |
| `ui` | Needs an optional toolkit or a display. Skipped automatically when unavailable. | When available |

## Conformance suites

Standards work is measured with external suites, vendored as data under `tests/data/<suite>/` with the suite's license file and a `SOURCE` note recording the upstream URL and commit.

| Module | Suite |
| --- | --- |
| `dom` | [html5lib-tests](https://github.com/html5lib/html5lib-tests): tokenizer, tree construction, serializer |
| `css` | [css-parsing-tests](https://github.com/SimonSapin/css-parsing-tests); selector tests derived from [web-platform-tests](https://github.com/web-platform-tests/wpt) |
| `js` | [test262-parser-tests](https://github.com/tc39/test262-parser-tests), then [Test262](https://github.com/tc39/test262) |

Each suite is turned into parametrized pytest cases by a small runner in `tests/<module>/conformance/`, one test id per upstream case, so a single case can be run by id. The CSS runners are `tests/css/conformance/test_syntax.py` and `test_color.py`, with data in `tests/data/css-parsing-tests/`; the syntax runner runs one entry point per suite file, the color runner runs the sRGB `color_*.json` files. Each keeps its expected failures in a file next to it (`expected_failures.txt`, `color_expected_failures.txt`).

Cases we do not pass yet are listed in an **expected-failures file** next to the runner (`expected_failures.txt`, one test id per line, with comments grouping them by cause). The runner marks those cases `xfail(strict=True)`:

- a regression (a listed-passing case fails) fails the run,
- a fix (a listed-failing case passes) also fails the run until the id is removed from the file.

That way the file always shows the current conformance status and progress shows up in diffs. The full Test262 suite is large enough that it may run as a separate nox session instead of in the default run.

## Property-based tests (planned)

Hypothesis fits the parts of the project that transform data and have properties that hold for any input:

- the HTML tokenizer and tree builder never raise on arbitrary text, and always produce a well-formed tree,
- serializing a parsed tree and parsing it again gives the same tree,
- CSS tokenization covers the input exactly (concatenated token sources reproduce the input),
- Python to JS to Python value conversion round-trips,
- the PNG encoder output decodes back to the same pixels.

Property tests live next to the unit tests of the same module, named `test_*_properties.py`.

## Module independence checks

`tests/test_dependencies.py` enforces the architecture rules:

- **stdlib-only** ([ADR 0002](adr/0002-pure-python-and-dependency-policy.md)): for each core module, import it in a fresh subprocess (`python -I -c "import fastenough.dom"`) and check that every newly loaded module in `sys.modules` belongs to the standard library (`sys.stdlib_module_names`) or to `fastenough`.
- **dependency direction** ([ADR 0003](adr/0003-module-boundaries-and-dependency-direction.md)): parse each module's source with `ast` and check its `fastenough.*` imports against the allowed table.

When a module gets its first code, add it to `CORE_MODULES` and `ALLOWED_IMPORTS` in that file.

## Renderer tests

Renderer output is checked at the cheapest level that catches the bug:

1. **Layout**: assert box positions and sizes from the layout tree.
2. **Display list**: compare the paint output with an expected list of commands. Serialized display lists are text, so diffs are readable.
3. **Pixels and text** (golden files): render small pages to PNG or to the text backend and compare with files in `tests/renderer/golden/`. Pixel comparisons allow a small per-channel tolerance. A failing comparison writes the actual output next to the expected file for inspection. A pytest option (planned, `--update-golden`) rewrites the golden files after a reviewed, intentional change.

## Coverage (planned)

Run with `pytest --cov` (pytest-cov), configured under `[tool.coverage]` in `pyproject.toml`:

- `branch = true`, `source = ["fastenough"]`,
- report missing lines in the terminal, and HTML (`htmlcov/`, git-ignored) on demand.

Coverage is a tool for finding untested code, not a target. No minimum is enforced while the project is in early development. A floor (`fail_under`) can be added per module once its API settles.

## Doctests (optional)

Short examples in docstrings of the public API can be run with `--doctest-modules` so they stay correct. They complement tests and do not replace them. Doctests are added only to public functions whose examples are worth showing to users.

## Running tests

```sh
pytest                                   # whole suite
pytest tests/dom                         # one module
pytest tests/dom/test_element.py::test_invalid_selector_raises   # one test
pytest -k selector                       # by name
pytest -m "not slow"                     # skip slow tests (about 2 minutes)
pytest -n auto                           # whole suite on every core (about 10 minutes)
pytest -x --lf                           # stop at first failure, rerun last failures
pytest --cov                             # with coverage (planned)
nox                                      # all sessions in clean environments (planned)
nox -s tests-3.11                        # one session (planned)
```

The whole suite takes about 25 minutes on one core, almost all of it in the few hundred tests marked `slow`, so it is not run after every change. Each worker needs memory as well as a core (one pytest worker reached 811 MB in `tests/js`), so use `-n 4` rather than `-n auto` when memory is short:

- **During work, before a change is done and when commits are reviewed:** the tests of the module you changed (slow ones included), the tests of every module that imports it (ADR 0003's allowed-dependency table), the four package-wide files (`tests/test_dependencies.py`, `tests/test_public_api.py`, `tests/test_readme.py`, `tests/test_package.py`), `ruff check .` and `ruff format --check .`. A self-contained module such as `js` needs nothing more; its engine changes also run the test262 directories they can affect. The full test262 run (about 40 minutes with `-j 4`) is only for a release, before the engine is connected to the browser, or after a change to the core every test goes through (the driver, evaluation, the object model). A change to shared code (`utils`, `pyproject.toml`, a `conftest.py`) or to several modules adds `pytest -m "not slow"`.
- **Before a usability test of the browser:** the whole suite, `pytest -n auto`. Scaling tests assert wall-clock limits, and parallel workers slow each other down, so rerun a timing failure alone (`pytest --lf`) before treating it as a bug.
- **When a release is cut:** the whole suite on each supported Python version, one process at a time (`CONTRIBUTING.md`, "Releasing").

A new test that takes about a second or more gets `@pytest.mark.slow`; `pytest --durations=20` shows the slowest ones.

## nox and CI (planned)

A `noxfile.py` at the repository root defines the sessions, each installing the project from source into a fresh virtualenv with `uv` or pip:

| Session | Runs |
| --- | --- |
| `tests` | `pytest` on each supported Python version (3.11 to 3.15 today, run when a release is cut; later also PyPy where it supports the version) |
| `lint` | `ruff check .` and `ruff format --check .` |
| `conformance` | the large suites (Test262), if they are split out of the default run |
| `coverage` | the test suite with coverage and the report |

GitHub Actions calls `nox` on Linux, macOS and Windows, so CI and local runs use the same commands. Platform-specific `ui` shell tests run only on the matching runner.

## Open questions

- **Benchmarks.** Parser speed is tracked with `tools/bench_parse.py`, kept out of the default test run. Layout speed will need a similar script once layout exists, likely with `pytest-benchmark`.
