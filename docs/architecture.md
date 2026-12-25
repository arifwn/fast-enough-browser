# Architecture

## Vision

`fastenough` is a web browser written in Python. Its goal is to run anywhere Python runs: desktop, mobile, servers, and headless or console-only environments.

The browser is assembled from modules that are useful on their own. Another project should be able to take only the HTML parser and DOM, or only the JavaScript engine, or only the renderer, without pulling in the rest of the browser and without installing native dependencies. The standalone browser application is just one consumer of these modules.

## Goals

1. **Pure Python core.** `dom`, `css`, `js`, `net` and `renderer` depend only on the Python standard library. See [ADR 0002](adr/0002-pure-python-and-dependency-policy.md).
2. **Independent modules.** Each module has a documented public API, a narrow set of allowed dependencies, and can be used without the others (beyond those dependencies). See [ADR 0003](adr/0003-module-boundaries-and-dependency-direction.md).
3. **Swappable JavaScript engine.** The pure Python engine is the default. Wrappers around SpiderMonkey and V8 can be selected at runtime through the same interface. See [ADR 0005](adr/0005-pluggable-js-engine-interface.md).
4. **Many output targets.** The same rendering pipeline produces pixels for a GUI window, a raw RGBA buffer, a PNG file, or a character grid for a text-mode browser. See [ADR 0006](adr/0006-renderer-display-list-and-output-backends.md).
5. **Multiplatform UI.** `pip install fastenough` alone gives a stdlib-only terminal shell. On Linux the desktop shells for Wayland and X11 are pure Python too ([ADR 0043](adr/0043-page-driver-and-front-ends.md)); native shells elsewhere (macOS, later Windows and Android) are one extra away, for example `fastenough[macos]`, and every shell is picked automatically when it can run ([ADR 0009](adr/0009-platform-shells-extras-and-discovery.md), [ADR 0010](adr/0010-stdlib-terminal-shell.md)). Platform dependencies are confined to `ui`.

## Non-goals (for now)

- Full web compatibility. Standards are implemented incrementally, with the commonly used parts first.
- Performance parity with C++ engines. "Fast enough" is the target: correct first, then optimized where profiling shows it matters.
- Media playback, WebGL, WebAssembly, and other large subsystems. They can be designed later as separate modules.

## Security

The engine (`dom`, `css`, `renderer`, `js`, `webapi`) will run in a sandboxed process without files, network or other programs, one per tab at first, while the browser process keeps those and never parses page content. Without a sandbox the browser refuses web pages unless a setting allows them ([ADR 0021](adr/0021-sandboxed-engine-process.md)). The Linux lock and the engine process exist, and `fastenough --dump` and `--screenshot` use them; macOS, Windows and one process per site do not yet, so the browser should not be treated as safe for untrusted sites that share a process.

## Modules

All modules live under the single `fastenough` package (see [ADR 0004](adr/0004-single-distribution-with-extras.md)).

| Module | Responsibility | Allowed dependencies |
| --- | --- | --- |
| `fastenough.utils` | Small shared helpers (e.g. URL handling, encoding detection) used by two or more modules. | stdlib |
| `fastenough.css` | CSS tokenizer and parser, selector engine, cascade, computed values, user-agent stylesheet. | stdlib, `utils` |
| `fastenough.dom` | HTML parser, DOM node tree, DOM operations, events model, serialization. | stdlib, `utils`, `css.selectors` |
| `fastenough.net` | Fetching: `http(s):`, `file:`, `data:` schemes, redirects; cookies and cache later. See [ADR 0035](adr/0035-fetching-with-net.md). | stdlib, `utils` |
| `fastenough.js` | Engine-agnostic API (`js.api`), the pure Python reference engine (`js.python`) and the Node-compatible runtime (`js.node`, `python -m fastenough.js`). Native engines are separate distributions found by entry point. See [ADR 0040](adr/0040-javascript-api-and-engines.md), [0041](adr/0041-reference-engine-execution-model.md) and [0042](adr/0042-node-compatible-runtime.md). | stdlib, `utils`; `js.node` also `net`. |
| `fastenough.webapi` | Bindings that expose `dom`, `net`, timers, `console`, etc. to any engine through `js.api`. | `dom`, `css`, `net`, `js.api`, `utils` |
| `fastenough.renderer` | Style resolution, layout, painting to a display list, output backends. | stdlib, `utils`, `dom`, `css` |
| `fastenough.driver` | The page driver: `driver.page` holds a page's document, layout, scrolling, focus, forms and frames (engine process), `driver.navigator` holds navigation, history and downloads (browser process), with a plain-data API that the sandbox turns into messages. See [ADR 0043](adr/0043-page-driver-and-front-ends.md). | `driver.page`: stdlib, `utils`, `css`, `dom`, `renderer`; `driver.navigator`: stdlib, `utils`, `net` |
| `fastenough.sandbox` | Process isolation: `sandbox.lock` and `prepare_engine` (Linux Landlock + `no_new_privs` + seccomp allow list + `resource` limits), and the engine process with its host, its messages and its client (`SandboxPages`, `EngineProcess`). The browser-process half loads no engine module. See [ADR 0021](adr/0021-sandboxed-engine-process.md) and [modules/sandbox.md](modules/sandbox.md). | stdlib, `utils`, `dom`, `css`, `renderer`, `js`, `webapi`, `driver` |
| `fastenough.ui` | The standalone browser: windows, tabs, chrome, input, event loop, page lifecycle, platform shells and shell selection. | everything above, plus platform toolkits behind extras |
| `fastenough.browser` | Launcher (`python -m fastenough.browser`, `fastenough`): parses the command line and runs the shell `ui` selects for the platform. See [ADR 0008](adr/0008-browser-launcher-module.md) and [ADR 0009](adr/0009-platform-shells-extras-and-discovery.md). | `ui` |

`webapi` is a proposed module. It exists so that `dom` stays usable without any JavaScript engine, `js` stays usable without a DOM, and the DOM bindings are written once and work with every engine.

### Dependency graph

Arrows point from a module to what it depends on. Dependencies only point downward, and cycles are forbidden.

```
  browser   ──► ui
  ui        ──► sandbox, driver, renderer, webapi, net, js, dom, css
  sandbox   ──► driver, renderer, webapi, js, dom, css
  driver    ──► renderer, dom, css (driver.page); net (driver.navigator)
  webapi    ──► dom, css, net, js.api
  renderer  ──► dom, css
  dom       ──► css.selectors
  css       ──► (nothing)
  net       ──► (nothing)
  js        ──► (nothing; js.node ──► net)
  utils     ──► (nothing; any module may depend on it)
```

```mermaid
graph TD
  browser --> ui
  ui --> sandbox
  ui --> driver
  sandbox --> driver
  driver --> renderer
  driver --> net
  sandbox --> renderer
  sandbox --> webapi
  sandbox --> js
  ui --> renderer
  ui --> webapi
  ui --> net
  ui --> js
  webapi --> dom
  webapi --> css
  webapi --> net
  webapi --> js
  renderer --> dom
  renderer --> css
  dom --> css
  js -. js.node .-> net
```

Key rules:

- `css` never imports `dom`. Selector matching and the cascade work against a small duck-typed *element protocol* (tag name, attributes, parent, siblings, and a few state flags). `dom` elements implement it, and so can lxml trees, other DOM libraries, or test doubles.
- `dom` never imports `js` or `net`. Scripts and subresources are discovered by the parser and handed to whoever drives the page (normally `ui`, or a headless driver).
- `renderer` never fetches anything. Images, fonts and stylesheets reach it through a loader callback supplied by the caller.
- No module imports `ui` except `browser`, the entry point ([ADR 0008](adr/0008-browser-launcher-module.md)).
- Only `ui` and optional engine backends may have third-party dependencies, and only behind extras.

## Page load data flow

```
 URL ──► net.fetch ──► bytes ──► dom parser ──► Document
                                     │              │
                       <link>, <style>, <script>,   │
                       <img> discovered             │
                                     │              │
          net.fetch (subresources) ◄─┘              │
                │                                   │
                ├── stylesheets ──► css.document_stylesheets ──► css.StyleResolver ──► computed styles
                │                                   │
                └── scripts ──► js engine (via webapi bindings) ──► mutates Document
                                                    │
                                                    ▼
                         renderer: box tree ──► layout ──► display list
                                                                │
                      ┌──────────────────┬─────────────────┬────┴─────────────┐
                      ▼                  ▼                 ▼                  ▼
                 ui Surface         RGBA buffer          PNG file        text grid
```

The component that runs this loop (the *page driver*) owns the event loop. It feeds the response to a `dom.Parser` in chunks and is its `ScriptHost`: it loads what `fetch` asks for, runs scripts in `execute` (where they call `document.write`), and, once everything that delays `load` has loaded, calls `finish_loading()` and fires `load` ([ADR 0033](adr/0033-incremental-parsing-and-script-hooks.md)). It also schedules script execution and re-layout, and routes input events into the DOM (with `dom.fire_event`). It also runs the microtask checkpoint that delivers mutation records, through `dom.set_mutation_microtask_hook` ([ADR 0031](adr/0031-events-and-mutation-observers.md)). It lives in `fastenough.driver` ([ADR 0043](adr/0043-page-driver-and-front-ends.md)), split into the page (engine process) and the navigator (browser process), and serves `ui`, `fastenough --dump`, screenshots and tests alike.

## Runtime modes

| Mode | Modules used | Example |
| --- | --- | --- |
| Library: parse and query HTML | `dom` (+ `css`) | Scraping, HTML cleanup, testing HTML output. |
| Library: run JavaScript | `js` | Embedding a JS interpreter in a Python app. |
| Library: scripted DOM | `dom`, `js`, `webapi` | Running page scripts against a parsed document without rendering. |
| Headless rendering | `net`, `dom`, `css`, `renderer` (+ `js`) | Generating a PNG screenshot of a page. |
| Text-mode browser | all, with the terminal shell | A lynx-like browser in a console, with colors and images drawn as block or braille characters when the terminal allows. |
| Terminal pixel mode | all, with the terminal shell | The page rasterized and shown as an image in kitty, Ghostty, iTerm2, WezTerm or sixel terminals ([ADR 0012](adr/0012-terminal-color-images-and-pixel-mode.md)). |
| Standalone GUI browser | all, with a platform shell | `python -m fastenough.browser https://example.com` (or `fastenough`) |

## Planned sibling projects

Besides the browser, the core modules should support tools built on them as separate projects that depend on `fastenough`, the way `ui` is expected to move out (see [modules/ui.md](modules/ui.md)). Each one is a check that the module APIs are usable outside the browser. None of them is started; the list records what they need, so the core modules do not design it out.

| Project | Uses | Needs from the core modules |
| --- | --- | --- |
| HTML to PDF generator | `dom`, `css`, `renderer`, optionally `net` and `js` | Print media (`@media print`) and CSS Paged Media in `css` (`@page` size and margins, `break-before`/`break-after`/`break-inside`); layout fragmentation into pages in `renderer`; a PDF writer that consumes the display list (vector shapes, text with embedded fonts, images), which lives in the sibling project. Text in PDFs depends on the font approach (open question in [modules/renderer.md](modules/renderer.md)). |
| Above-the-fold (critical) CSS generator | `dom`, `css`, `renderer`, optionally `net` | The rules that matched each element, with their position in the source stylesheet, from the cascade; rules serialized back to CSS text, keeping the at-rules that wrap them (`@media`, `@supports`) and those they depend on (`@font-face`, `@keyframes`, custom properties); element border boxes from layout at one or more viewport sizes, to tell which elements fall in the first viewport. |
| Website thumbnail generator | `net`, `dom`, `css`, `renderer`, optionally `js` | The headless page driver (`fastenough.driver`, ADR 0043), `RasterBackend` and the PNG writer at a fixed viewport size, and a good downscaling filter for small thumbnails. Fast enough rasterization for batch use. |

## Async API support (planned)

The core modules should be usable from `asyncio` applications, such as a FastAPI service that sanitizes HTML, inlines CSS or renders thumbnails per request, without blocking the event loop. Nothing is built yet. This section records the plan, so the sync APIs do not design it out; the shared interfaces it adds need an ADR when the work starts.

- **I/O is where async belongs.** `dom` and `css` are CPU-bound pure Python, so an `async def` wrapper alone does not make them faster or less blocking. The calls that wait on I/O are the ones that need a real async form: the `@import` loader in `css.parse_stylesheet`, `net`, and the page driver (see the open question below and [modules/net.md](modules/net.md)).
- **One core, two drivers.** Where a module does I/O, its core should not call the loader directly. It should return the loads it needs (sans-I/O style), so one implementation serves a sync driver (`loader=` as today) and an async one (an awaitable loader, loads run concurrently), and the two can never disagree on results.
- **CPU-bound calls off the loop.** For parsing, the cascade and layout, the async surface is a thin layer that runs the sync call in a worker thread (`asyncio.to_thread` or an executor the caller passes), so the event loop keeps serving other requests. Large inputs may also want a cooperative mode that yields between chunks; that is a later measurement.
- **A thread-safety contract first.** Running work in threads needs each module to state what may be shared. Today `dom.parse` and `dom.parse_fragment` are safe to call concurrently (one builder per call), while a `Document` and a `StyleResolver` hold mutable state and caches and must be used from one thread at a time. That contract should be written down per module and tested before async wrappers ship.
- **Free-threaded CPython.** On a free-threaded build, the worker threads run in parallel, which makes the contract above a correctness requirement rather than a convenience.

## Python version policy

Development tracks the latest CPython release (currently 3.15, pinned in `.tool-versions`), while the package supports every CPython version the Python Software Foundation still maintains (3.11 to 3.15 today), tested on all of them when a release is cut. The pure Python modules should avoid CPython-only tricks so that they can also run on other interpreters such as PyPy where feasible. That is a goal, not a guarantee, and is not tested yet.

## Open questions

- Whether `fastenough.driver` gets an async form for `asyncio` applications. The browser itself uses one `selectors` loop per process (ADR 0043).
- The shape of the async API: a separate namespace (for example `fastenough.aio`), `async_` functions next to the sync ones, or only async-aware entry points at the I/O boundaries.
- Whether `webapi` is its own top-level module or a subpackage (for example `fastenough.js.bindings`). A separate module is preferred because it depends on `dom`, which `js` must not.
- How text shaping and fonts are handled without native dependencies (see [modules/renderer.md](modules/renderer.md)).
