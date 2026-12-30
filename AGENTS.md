# AGENTS.md

This file provides guidance to AI Coding Agent when working with code in this repository.

## Project

`fastenough` is an early-stage web browser in pure Python (MPL-2.0, ADR 0013). What works: fetching (`net`), the DOM (`dom`), CSS (`css`), layout and drawing (`renderer`), the sandboxed page driver, a browser without JavaScript in the terminal (`fastenough [URL]`) and in a Wayland window (`fastenough --shell wayland`), `fastenough --dump` and `--screenshot`, and a JavaScript engine with a Node-like runtime (`python -m fastenough.js`) that is not connected to the browser yet. The `macos`, `windows` and `android` shells are placeholders. The package uses the `src/` layout: code lives in `src/fastenough/`.

The base install has no UI dependency: the terminal shell is stdlib only (ADR 0010). Native shells get their toolkit from an extra named after the shell: `fastenough[macos]` (PyObjC); the Windows toolkit is not decided yet (ADR 0009). The `gnome` shell and extra are gone (ADR 0043): the Linux desktop shells (`wayland`, later `x11`) are pure Python.

## Environment

- Python 3.15.2, pinned in the committed `.tool-versions` (asdf/mise). `.venv/bin/python` is a symlink into the asdf 3.15.2 install, so the venv only works when that asdf version is installed.
- There are no runtime dependencies (`dependencies = []` in `pyproject.toml`, `requires-python = ">=3.11"`). The core modules are standard library only (ADR 0002), enforced by `tests/test_dependencies.py`. Do not add a runtime dependency without a new ADR.
- Dev tools live in PEP 735 dependency groups in `pyproject.toml`: `test` (pytest, pytest-xdist), `lint` (ruff), and `dev` (both). Installing groups needs pip >= 25.1.
- `lxml` and `cssselect` were removed (rationale in `docs/modules/dom.md`): HTML is parsed with our own WHATWG tokenizer and tree builder, and selectors are matched by `fastenough.css.selectors`. `html5lib`, `six` and `webencodings` were removed earlier (unused, html5lib unmaintained since 2020).

```sh
python -m venv .venv                  # only needed if .venv is missing
.venv/bin/pip install --upgrade pip   # --group needs pip >= 25.1
.venv/bin/pip install -e . --group dev
```

`.tool-versions` is committed and is the single source for the exact interpreter version (asdf and mise read it). Development tracks the latest CPython, but the package supports every CPython version still in support (3.11 to 3.15 today): `requires-python` and ruff's `target-version` (`py311`) name the oldest one, so ruff reports newer syntax. Every annotated module needs `from __future__ import annotations` (3.11 to 3.13 evaluate annotations eagerly, so a forward reference raises `NameError` at import). Do not run the suite on every version during normal work; the multi-version run is part of cutting a release (`CONTRIBUTING.md`, "Releasing"). When a version reaches its end of life, raise `requires-python` and `target-version` together; the trove classifiers do not list individual Python versions, so `requires-python = ">=3.11"` is the only place the range lives. The step-by-step setup for new contributors lives in `CONTRIBUTING.md` ("Getting started"); keep it in sync when setup changes.

## Secrets

`.envrc` (git-ignored, loaded by direnv) holds secrets such as the PyPI upload token (`TWINE_PASSWORD`, `UV_PUBLISH_TOKEN`). Never read, print, `cat`, `grep` or `source`-and-echo it, and never commit it: anything you read ends up in the session transcript. To check that a variable is set without revealing it, use something like `test -n "$TWINE_PASSWORD" && echo set`. If you need to change `.envrc`, ask the user to do it, or write placeholder values only.

## Commands

```sh
python -m fastenough.browser [URL]    # run the app (same as `python -m fastenough`, `fastenough` and the short `fbrowse`)
.venv/bin/pytest -m "not slow"        # fast subset, about 2 minutes: run this while working
.venv/bin/pytest -n 4                 # whole suite: before a usability test or a release only
.venv/bin/pytest tests/dom/test_element.py::test_invalid_selector_raises  # one test
.venv/bin/ruff check .                # lint
.venv/bin/ruff format .               # format
.venv/bin/python tools/bench_parse.py [--tokenizer]  # parser benchmark
.venv/bin/python tools/bench_css.py                  # CSS tokenizer and parser benchmark
.venv/bin/python tools/bench_cascade.py [--user-agent] [--memory] [--stats] ...  # stylesheet and cascade benchmark (see --help)
.venv/bin/python tools/bench_render.py [--sections N] [--profile]  # parse, cascade, CFF font, layout, text, display list, raster, PNG encode/decode, cell-art, and terminal encoder benchmark
.venv/bin/python tools/bench_net.py [--size MB] [--runs N]  # fetch benchmark against a local server, with cookies and cache hits
.venv/bin/python tools/update_public_suffixes.py    # rebuild net/data/public_suffix_list.dat.gz (at each release)
.venv/bin/python tools/render.py FILE_OR_DASH_OR_URL [--width 1024] [--height 768] [--png OUT] [--full-page] [--text] [--columns 80] [--ansi DEPTH] [--overflow grow|wrap] [--images METHOD] [--terminal kitty|iterm2|sixel] [--cell-size WxH] [--pixel] [--progress]  # render HTML to PNG, text, or terminal graphics (a file, `-`, or an http(s): URL fetched through `net`)
.venv/bin/python tools/spec_section.py ID [ID ...]   # print spec sections by anchor id
```

Spec pages are large (the HTML Standard's parsing page is about 870 KB, roughly 200k tokens), so do not load one whole. `tools/spec_section.py` prints only the sections you name, from the anchor to the next heading. The default page is the HTML parsing page; use `--page URL` for another (for example `https://dom.spec.whatwg.org/`) and `--list SUBSTRING` to find anchor ids. Downloads are cached in the system temporary directory. A section without inner headings, such as `parsing-main-inbody`, still prints in full.

Before considering a change done, run the tests of the module you changed (slow tests included), the tests of every module that imports it (the allowed-dependency table of ADR 0003; for `js` there are none), `tests/test_dependencies.py`, `tests/test_public_api.py`, `tests/test_readme.py` and `tests/test_package.py`, plus `ruff check .` and `ruff format --check .`. Use `-n 4` when that is many tests. **Run at most 4 test processes at a time in total**, pytest and test262 together and across parallel agents, and check `free -m` first: 8 test262 workers once used up the machine's memory. For a self-contained module, such as `js`, that is all, also when commits are reviewed; a JS engine change also runs the test262 directories it can affect (`tools/js_test262.py CHECKOUT -j 4 test/built-ins/Function ...`, seconds to minutes). The full test262 run (about 40 minutes with `-j 4`) is only for a release, before the engine is connected to the browser, or after a change to the core every test goes through (the driver, the interpreter's evaluation, the object model). A change that reaches shared code (`utils`, `pyproject.toml`, a `conftest.py`, shared tools) or several modules adds `pytest -m "not slow"`. The whole suite (`pytest -n 4`; about 25 minutes on one core) runs only before a usability test of the browser and before a PyPI release; rerun a timing failure alone with `--lf` before it counts. Mark any new test that takes about a second or more with `@pytest.mark.slow`.

## Testing

The full testing guide (conventions, markers, conformance suites, planned coverage/nox/CI) is `docs/testing.md`. Follow it when writing tests. Summary:

- pytest only, configured under `[tool.pytest]` in `pyproject.toml` (native TOML config, pytest >= 9).
- Test files are `tests/**/test_*.py`, mirroring the package layout (`tests/dom/` for `src/fastenough/dom/`). Write plain `assert`-style test functions, not `unittest.TestCase` classes. Use `pytest.mark.parametrize` for input tables and `pytest.raises` for errors.
- `--import-mode=importlib` is set, so `tests/` has no `__init__.py` files and test modules cannot import each other. Put fixtures in the closest `conftest.py` (`tests/dom/conftest.py` provides `document`, a parsed sample page).
- Tests import the installed package (the `src/` layout makes the source tree unimportable without installing), so `pip install -e .` is required.
- `strict = true` turns unknown markers/config keys and unexpected xfail passes into errors, and `filterwarnings = ["error"]` turns warnings into failures. Fix the cause, or add a narrowly scoped `filterwarnings` entry with a comment explaining why.
- `tests/test_package.py` checks that the user-agent stylesheet and `py.typed` are reachable via `importlib.resources` and that licensing metadata matches `THIRD_PARTY_NOTICES`. `tests/test_public_api.py` checks `__all__` and parameter/return annotations on the public API, and `tests/test_readme.py` executes the Python code blocks in `README.md`. When adding non-Python files to the package, add them to `[tool.setuptools.package-data]` too, or they will be missing from built wheels (editable installs hide this).
- The html5lib-tests tokenizer and tree-construction conformance harnesses live in `tests/dom/conformance/` with their data in `tests/data/html5lib-tests/`; run them with `pytest -m conformance`. After an intentional tree-builder change regenerate `expected_failures.txt` with `.venv/bin/python tools/update_html5lib_expected_failures.py`; the tokenizer's `tokenizer_expected_failures.txt` is maintained by hand and is currently empty. The css-parsing-tests harness lives in `tests/css/conformance/` with its data in `tests/data/css-parsing-tests/` and its expected failures in `expected_failures.txt`, grouped by cause.

## Architecture

The design lives in `docs/`: `docs/architecture.md` (module map and dependency rules), `docs/modules/NAME.md` (one per module, the current design) and `docs/adr/` (decision records). Read the relevant part of the module's doc before working on it. Respect the allowed-dependency table in `docs/adr/0003-module-boundaries-and-dependency-direction.md` and the stdlib-only policy in ADR 0002. Changes to module boundaries, dependency rules, packaging or shared interfaces need a new ADR, and design changes update the matching doc in the same change.

`docs/modules/NAME-notes.md` holds what each finished step added, function by function, with measured Chrome and Node rules, limits and gaps. Those files are long: before changing a function or a file, search the notes for its name (`grep -n NAME docs/modules/*-notes.md`) instead of reading them whole.

**Keep this file short.** It is loaded into every session. New facts go into `docs/modules/NAME.md`; only a rule that someone would break without knowing it, before opening that doc, gets a line below.

### Module map

| Module (`src/fastenough/`) | What it is | May import |
| --- | --- | --- |
| `browser/` | The launcher: `fastenough [URL]`, `--shell`, `--dump`, `--screenshot` | `ui` (the only module that may) |
| `ui/` | Shells (`ui/shells/`), the event loop (`loop.py`), the terminal layer and browser (`term/`), the pure Python Wayland client and window (`wayland/`), `dump.py` | the browser-process half: no engine module |
| `driver/` | `page.PageSession` (engine side, one document) and `navigator.Navigator`, `Downloads`, `save.py` (browser side) | engine side `utils`, `css`, `dom`, `renderer`; browser side `utils`, `net` |
| `sandbox/` | The locked engine process: `lock`, `SandboxPages`, `EngineProcess`, message tables | browser half and lock half only `utils` |
| `renderer/` | Box tree, layout, display list, raster, text and terminal backends, fonts, images, SVG, `Page` | `css`, `dom`, `utils` |
| `css/` | Tokenizer, parser, selectors, values, properties, cascade, media, supports, serializer, the UA sheet | `utils`; never `dom` (elements come through the protocols in `css/protocols.py`) |
| `dom/` | WHATWG tokenizer and tree builder, nodes, events, mutation observers, incremental `Parser`, serializer, forms | `utils`, `css.selectors` |
| `net/` | `Session`: `http`, `file`, `data`, `about`, cookies, the HTTP cache | `utils` |
| `js/` | `js.api` (engine protocols), `js.python` (the reference interpreter), `js.node` (Node 26.15.0-like runtime), `js.test262` (the runner) | see "JavaScript" |
| `utils/` | Encodings, URLs, HTML microsyntaxes, progress, resources, font files | stdlib |

`tests/test_dependencies.py` checks these rules, and also which modules are loaded at import. ADR 0003 has the exact table.

### Rules that cross modules

- **Progress and cancelling** (`utils/progress.py`, ADR 0020): every slow piece of work reports progress from its loops, costs no more than a `None` check per item without a callback, leaves no shared state half changed at a report, and has a case in the cancel-at-every-report tests. `ProgressCancelled` is a `BaseException`: a thread must catch it.
- **Resources that are not there yet** (ADR 0046): a loader may raise `utils.resource.ResourcePending`. Every loader call site in `css`, `renderer` or `sandbox` treats it as "not yet", never as a failure to cache or report, and handles it before any broad `except`. A new cache that depends on an image, font or style sheet is dropped in `Page.resources_arrived` or `PageSession._forget_drawing`.
- **The locked engine**: a new public `PageSession` method or frame field needs a row in `sandbox/_api.py` and in the JSON test's table; one with large results also goes in `EngineProcess._limit_answer`. A new lazy import or file read in the engine must be warmed in `sandbox/_prepare.py`, or it fails only under the lock. The locked process cannot start threads, write files or pass file descriptors.
- **Whatever comes from a page is untrusted**: everything a page writes to the terminal goes through `Frame`, engine URLs are judged with `Navigator.refusal(url, opener=...)` before any action (`Downloads.start` checks nothing), and file names go through `driver.downloads.clean_filename`.
- **After a DOM mutation or a state change** use a new `StyleResolver`: its caches and its selector memo are never invalidated. Computed values are shared between elements: treat them, and cells of a frame, as read-only.
- **No recursion with the input.** Parsing, layout, cascade, painting and the interpreter use explicit stacks or a tested nesting limit.
- Every difference from Chrome 158 or Node 26.15.0 is deliberate and written in the module doc.

### Traps by module

**ui.** Shells are entry points (`fastenough.shells`): run `pip install -e .` after adding or renaming one. Do not name a function in `ui/__init__.py` after a subpackage. A shell's `run()` takes every option `ui.launch` passes. Terminal: engine calls go through `_work`, and a direct `page.` call must call `_settle()` first; a setting that changes frames belongs in `Tab.view_key`. Wayland: engine calls run on the page's thread (`PageWorker`), never on the compositor's loop; per-tab fields go in `Tab`; anything that changes the window uses `_schedule_draw`, not `_queue_draw`; `controls.html` changes only through `PageSession.update_elements`. Tests that run a shell keep `XDG_STATE_HOME` off the real home.

**renderer.** A new display command draws the same under any clip, has bounds or is kept by `commands_in`, and is handled by whatever maps or culls commands (`_transform`, `_animation`, `_page_scale`, `_scrolled`, `_masking`). `forms.py` alone reads a control's state, `_sources.py` alone reads `srcset`, `sizes` and `<picture>`. A new animated image format is added to `images/animation.animation_timing`. Decoder pixels are compared byte for byte with libjpeg's and libwebp's.

**css.** `selectors.py` never imports `dom`. Name comparisons are ASCII case-insensitive, never `str.lower()` on non-ASCII text. A per-candidate check belongs in matching only if the rule index and memo do not already guarantee it. `parse_declaration` and `substitute_vars` return tuples, so that computed values never alias a sheet. The user-agent sheet's declaration and rule counts are pinned by tests, and `-internal-` keywords parse only in that sheet. Load it with `importlib.resources`, not by path.

**dom.** Every new mutation queues its records behind `if _OBSERVING:` (never rebound). The tree builder edits `child_nodes` directly. New tokenizer lookahead calls `_need_more`; a new `_TreeBuilder` loop stops on `paused`. Per-element state is set in `__init__`, never as a mutable class attribute.

**net.** Every wait is bounded and cancellable, so bodies are read by `http.py` itself. A progress callback's exception is never converted into a `NetworkError`. What is added for one hop (`Cookie`, conditions) does not reach the next request. Tests use the local server, never the internet.

**JavaScript** (`docs/modules/js.md`, ADRs 0040 to 0042). `js.api` imports only `utils`; `js.python` only `utils` and `js.api`; `js.node` imports `js.api` as `import fastenough.js.api as js` (the dependency test does not see the `from` form); nothing imports `js.node`.

- Engine strings are `str` of UTF-16 code units; `js/api/strings.py` has the only conversions.
- Anything that may run JS is a generator the driver calls: a yield is a call, a throw is `JSThrow`, never a Python `finally` for a JS one. Read the docstring of `js/python/interpreter/driver.py` and "Evaluation" in `js.md` before writing engine code. ADR 0041 rules out bytecode, closures and generated Python.
- A loop a script controls yields or calls `Agent.charge` every turn, or budgets and `interrupt()` cannot stop it. Work in the regexp matcher is counted with `budget.charge`.
- Short paths (`interpreter/quick.py`, `get_now`, `set_now`) return `MISS` before any visible effect and never recurse.
- A frame that can be inside a suspended slice never changes agent state in a Python `finally`; cleaning up in `except JSThrow` around something that can yield also handles `GeneratorReturn`.
- Code that must see through a proxy uses internal methods, never `.properties`. Ask a buffer's `length()` again after anything that runs JS.
- A new recursive parser path calls `enter()` and joins the depth tests.
- `js.node`: whatever recurses with the program (`require`) is written in JS (`js/node/lib/`), because a host function that runs JS which calls host functions again is stopped after about 18 levels. The event loop calls JS from Python. Built-ins take the intrinsics they use when loaded and never read replaceable globals later. Bindings build errors with `Runtime.error_constructor`. A CommonJS program never loads `esm.py`. Two threads on one Python `SSLSocket` crash CPython 3.15, so test clients use one thread.
- Time changes with `tools/bench_js_eval.py`, `tools/bench_js_driver.py` and `tools/bench_js_node.py`.

Packaging metadata, dependencies, entry points and the pytest and ruff configuration live in `pyproject.toml` (setuptools, version from `fastenough.__version__`); there is no `setup.py`, `requirements.txt`, `pytest.ini` or `ruff.toml`. The public API reference is `docs/api.md`, and `THIRD_PARTY_NOTICES` holds the licence notices of bundled data.
