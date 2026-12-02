# AGENTS.md

This file provides guidance to AI Coding Agent when working with code in this repository.

## Project

`fastenough` is an early-stage web browser written in Python (GPLv3). Most of it is still scaffolding: the launcher (`browser`) picks a platform shell from `ui`, but every shell is a placeholder that prints "not implemented yet", and `src/fastenough/js`, `renderer` and `utils` are empty directories reserved for future subsystems. The only real code so far is the DOM layer (`dom`) and the CSS selector engine (`css.selectors`). The package uses the `src/` layout: code lives in `src/fastenough/`.

The base install has no UI dependency: the terminal shell is stdlib only (ADR 0010). Native shells get their toolkit from an extra named after the shell: `fastenough[gnome]` (PyGObject, GTK 4) and `fastenough[macos]` (PyObjC); the Windows toolkit is not decided yet (ADR 0009).

## Environment

- Python 3.15.2, pinned in the committed `.tool-versions` (asdf/mise). `.venv/bin/python` is a symlink into the asdf 3.15.2 install, so the venv only works when that asdf version is installed.
- There are no runtime dependencies (`dependencies = []` in `pyproject.toml`, `requires-python = ">=3.15"`). The core modules are standard library only (ADR 0002), enforced by `tests/test_dependencies.py`. Do not add a runtime dependency without a new ADR.
- Dev tools live in PEP 735 dependency groups in `pyproject.toml`: `test` (pytest), `lint` (ruff), and `dev` (both). Installing groups needs pip >= 25.1.
- `lxml` and `cssselect` were removed (rationale in `docs/modules/dom.md`): HTML is parsed with our own WHATWG tokenizer and tree builder, and selectors are matched by `fastenough.css.selectors`. `html5lib`, `six` and `webencodings` were removed earlier (unused, html5lib unmaintained since 2020).

```sh
python -m venv .venv                  # only needed if .venv is missing
.venv/bin/pip install --upgrade pip   # --group needs pip >= 25.1
.venv/bin/pip install -e . --group dev
```

`.tool-versions` is committed and is the single source for the exact interpreter version (asdf and mise read it). When bumping Python, update it together with `requires-python` and the ruff `target-version` in `pyproject.toml` as needed. The step-by-step setup for new contributors lives in `README.md` ("Getting started"); keep it in sync when setup changes.

## Secrets

`.envrc` (git-ignored, loaded by direnv) holds secrets such as the PyPI upload token (`TWINE_PASSWORD`, `UV_PUBLISH_TOKEN`). Never read, print, `cat`, `grep` or `source`-and-echo it, and never commit it: anything you read ends up in the session transcript. To check that a variable is set without revealing it, use something like `test -n "$TWINE_PASSWORD" && echo set`. If you need to change `.envrc`, ask the user to do it, or write placeholder values only.

## Commands

```sh
python -m fastenough.browser [URL]    # run the app (same as `python -m fastenough` and `feb`)
.venv/bin/pytest                      # run all tests
.venv/bin/pytest tests/dom/test_element.py::test_invalid_selector_raises  # one test
.venv/bin/ruff check .                # lint
.venv/bin/ruff format .               # format
.venv/bin/python tools/bench_parse.py [--tokenizer]  # parser benchmark
.venv/bin/python tools/spec_section.py ID [ID ...]   # print spec sections by anchor id
```

Spec pages are large (the HTML Standard's parsing page is about 870 KB, roughly 200k tokens), so do not load one whole. `tools/spec_section.py` prints only the sections you name, from the anchor to the next heading. The default page is the HTML parsing page; use `--page URL` for another (for example `https://dom.spec.whatwg.org/`) and `--list SUBSTRING` to find anchor ids. Downloads are cached in the system temporary directory. A section without inner headings, such as `parsing-main-inbody`, still prints in full.

Run `pytest`, `ruff check .` and `ruff format --check .` before considering a change done.

## Testing

The full testing guide (conventions, markers, conformance suites, planned coverage/nox/CI) is `docs/testing.md`. Follow it when writing tests. Summary:

- pytest only, configured under `[tool.pytest]` in `pyproject.toml` (native TOML config, pytest >= 9).
- Test files are `tests/**/test_*.py`, mirroring the package layout (`tests/dom/` for `src/fastenough/dom/`). Write plain `assert`-style test functions, not `unittest.TestCase` classes. Use `pytest.mark.parametrize` for input tables and `pytest.raises` for errors.
- `--import-mode=importlib` is set, so `tests/` has no `__init__.py` files and test modules cannot import each other. Put fixtures in the closest `conftest.py` (`tests/dom/conftest.py` provides `document`, a parsed sample page).
- Tests import the installed package (the `src/` layout makes the source tree unimportable without installing), so `pip install -e .` is required.
- `strict = true` turns unknown markers/config keys and unexpected xfail passes into errors, and `filterwarnings = ["error"]` turns warnings into failures. Fix the cause, or add a narrowly scoped `filterwarnings` entry with a comment explaining why.
- `tests/test_package.py` checks that the user-agent stylesheet is reachable via `importlib.resources`. When adding non-Python files to the package, add them to `[tool.setuptools.package-data]` too, or they will be missing from built wheels (editable installs hide this).
- The html5lib-tests tokenizer and tree-construction conformance harnesses live in `tests/dom/conformance/` with their data in `tests/data/html5lib-tests/`; run them with `pytest -m conformance`. After an intentional tree-builder change regenerate `expected_failures.txt` with `.venv/bin/python tools/update_html5lib_expected_failures.py`; the tokenizer's `tokenizer_expected_failures.txt` is maintained by hand and is currently empty.

## Architecture

The target design lives in `docs/`: `docs/architecture.md` (module map and dependency rules), `docs/modules/*.md` (one per module) and `docs/adr/` (decision records). Read the relevant module doc before working on a module. Respect the allowed-dependency table in `docs/adr/0003-module-boundaries-and-dependency-direction.md` and the stdlib-only policy in ADR 0002. Changes to module boundaries, dependency rules, packaging or shared interfaces need a new ADR, and design changes should update the matching doc in the same change.

What exists today:

- `src/fastenough/__init__.py` holds `__version__` (read by `pyproject.toml`) and `execute_from_command_line()`, used by `__main__.py` and the `feb` script. It lazily delegates to `fastenough.browser.main`.
- `src/fastenough/browser/`: the launcher (ADR 0008). `main(argv)` parses `[URL] [--shell NAME] [--list-shells] [--version]` and calls `ui.launch` (or `ui.probe_shells` for `--list-shells`). It is the only module allowed to import `ui`.
- `src/fastenough/ui/` (ADR 0009): shells are discovered through the `fastenough.shells` entry point group in `pyproject.toml` (`installed_shells()`), so after adding or renaming a shell re-run `pip install -e .` or it will not be found. `default_shells(platform)`, `load_shell(name)`, `probe(name)`, `probe_shells()`, `launch(url, name=None)` (tries shells in platform order, falls back on probe failure or `ShellStartupError`), `ShellUnavailableError`. Shell modules in `ui/shells/` (`gnome`, `macos`, `windows`, `android`, `terminal`) provide `probe() -> str | None` (a reason when the shell cannot run) and `run(url) -> int`, and are imported lazily so `import fastenough.ui` never needs a toolkit (checked in `tests/test_dependencies.py`). Do not name a function in `ui/__init__.py` after a subpackage (`shells`): importing the subpackage overwrites it.
- `src/fastenough/dom/`: `dom.parse(html)` returns a `Document`; `dom.parse_fragment(html, context="body")` returns a `DocumentFragment`. `html/treebuilder.py` implements the WHATWG tree construction stage: the insertion modes from "initial" through the frameset modes, the table modes ("in table", "in table text", "in caption", "in column group", "in table body", "in row", "in cell") and "in template", the spec's stack of open elements and stack of template insertion modes, the head and form element pointers, frameset-ok, quirks mode from the DOCTYPE (`Document.mode`, one of `"no-quirks"`, `"quirks"`, `"limited-quirks"`), "reset the insertion mode appropriately", "the appropriate place for inserting a node" with foster parenting and insertion into template contents, implicit `<tbody>`/`<colgroup>`, the live standard's `<select>` parsing (there are no separate select modes), and the spec's fragment parsing setup. Text is buffered as pending text, with its insertion location tracked, so parsing stays linear even when foster parenting inserts it before a table. The list of active formatting elements (markers, the Noah's Ark clause, "reconstruct the active formatting elements") and the adoption agency algorithm are implemented, as are the tree construction dispatcher and the foreign content rules (roadmap step 6e): `svg` and `math` create SVG and MathML elements, attribute and tag names are case-adjusted, `xlink`/`xml`/`xmlns` attributes get their namespace, breakout tags and integration points follow the spec, and CDATA sections work inside foreign content. A new builder is created per call, so parsing is thread-safe. `nodes.py` holds `Node`, `ParentNode`, `Document`, `DocumentFragment`, `DocumentType`, `Element`, `TemplateElement`, `CharacterData`, `Text`, `Comment` (with `__slots__`); `DocumentType` also has `public_id` and `system_id` (empty when absent), and `TemplateElement` has a `content` `DocumentFragment` holding the template contents. There is exactly one Python object per node. Elements expose `query_selector` (returns `None` when nothing matches), `query_selector_all`, `matches`, `tag_name`, `namespace_uri`, `attributes` (read-only mapping), `get/set/has/remove_attribute`, `set_attribute_ns`, `get_attribute_ns`, `attribute_namespace_uri`, `id`, `class_list` (a live `ClassList` from `attributes.py`), `children`, `child_nodes`, sibling/parent accessors, `text_content`, `inner_html` (get and set) and `outer_html`; none of the traversal or query methods look inside template contents. Mutation is `append`, `insert_before`, `replace_child`, `replace_with`, `remove` and `clone(deep=False)`; a deep clone of a template also clones its contents, and cloning copies the element and attribute namespaces. Inserting a `DocumentFragment` inserts its children in order and leaves it empty, with validation before mutation. `Document` adds `create_element`, `create_element_ns`, `create_text_node`, `create_comment`, `create_document_fragment` and `outer_html`; `DocumentFragment` has `inner_html`. Namespace URIs live in `dom/namespaces.py` (`HTML_NAMESPACE`, `SVG_NAMESPACE`, `MATHML_NAMESPACE`, `XLINK_NAMESPACE`, `XML_NAMESPACE`, `XMLNS_NAMESPACE`, exported from `fastenough.dom`). Only HTML-namespace elements lowercase their local and attribute names; foreign names keep their case (ADR 0011). The parser creates SVG and MathML elements through `_create_element` with the adjusted current node's namespace. Invalid tree operations raise `HierarchyRequestError` (a `ValueError`), exported from `fastenough.dom`, including a doctype placed after the document element. Per-element state such as `computed_style` is set in `__init__`, never as mutable class attributes. `serialize.py` implements the HTML fragment serialization algorithm, and serializes a template's contents between its tags; `elements.py` holds the element categories shared with the parser. `html/tokenizer.py` is a pure Python WHATWG tokenizer (`Tokenizer(text)` yields `StartTag`, `EndTag`, `Character`, `Comment` and `Doctype`; only the content-mode states can be set from outside, `last_start_tag` and `allow_cdata` are set between tokens, and `has_cdata_marker` says whether the input contains a CDATA section start at all), and `html/entities.py` exposes the stdlib `html.entities.html5` table.
- `src/fastenough/dom/attributes.py`: `ClassList`, the live set-like view of the `class` attribute (`add`, `remove`, `toggle`, `replace`; changes write back to the attribute).
- `src/fastenough/css/selectors.py`: selector parser and matcher (`compile(text)` is cached and returns a `Selector` with `matches`/`select`; invalid or unsupported selectors raise `SelectorError`, a `ValueError`). It matches any object implementing the element protocol in its docstring and must never import `dom`. Type selectors and attribute names are case-insensitive for HTML elements and case-sensitive for foreign ones, using the optional `namespace_uri` protocol property; namespace prefixes in selectors raise `SelectorError` (ADR 0011).
- `src/fastenough/css/data/default_css/html.css` is the user-agent stylesheet (taken from WebKit/KHTML, LGPL header retained). The CSS engine that will consume it does not exist yet. It is shipped via `[tool.setuptools.package-data]`; load it with `importlib.resources.files("fastenough")`, not a filesystem path.

Packaging metadata, dependencies, the `feb` entry point, and pytest/ruff config live in `pyproject.toml` (setuptools backend, version read dynamically from `fastenough.__version__`). There is no `setup.py`/`setup.cfg`, no `requirements.txt`, and no separate `pytest.ini`/`ruff.toml`.
