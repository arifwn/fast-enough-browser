# Design documents

This directory holds the design of `fastenough`: what each module is for, how the modules relate, and the decisions behind them. The code is still at an early stage, so most of what is described here does not exist yet. Treat these documents as the target the code moves toward, and update them when the target changes.

## Contents

| Document | What it covers |
| --- | --- |
| [architecture.md](architecture.md) | Vision, goals and non-goals, module map, dependency rules, page load data flow, runtime modes. Start here. |
| [api.md](api.md) | Public API reference and stability policy for 0.1.x. |
| [testing.md](testing.md) | How the project is tested: tools, layout, conventions, conformance suites, coverage, CI. |
| [modules/dom.md](modules/dom.md) | HTML parsing and the DOM tree. The module under active development. |
| [modules/css.md](modules/css.md) | CSS parsing, selectors, cascade and computed values. |
| [modules/js.md](modules/js.md) | The JavaScript engine interface and the pure Python engine. |
| [modules/net.md](modules/net.md) | Fetching resources: URL schemes, HTTP, cookies, cache. |
| [modules/renderer.md](modules/renderer.md) | Layout, painting, and output backends (raster, PNG, text mode, UI surfaces). |
| [modules/ui.md](modules/ui.md) | The standalone browser application and its platform shells. |
| `modules/NAME-notes.md` | What each finished step added to a module, with measured browser behaviour, limits and traps. Long: search them for a name. |
| [adr/](adr/README.md) | Architecture decision records: individual decisions with their context and consequences. |

## Conventions

- Documents are plain Markdown, readable on GitHub and in a terminal.
- Module documents share one template: Purpose, Scope, Dependencies, Public API sketch, Internal structure, Standalone usage, Current state, Roadmap, Open questions.
- Package paths in "Internal structure" sections (`fastenough/dom/...`) are relative to `src/`.
- Code in API sketches is illustrative, not final. The code and its docstrings are the source of truth for the actual API once it exists.
- A change to module boundaries, the dependency rules, or the dependency policy needs an ADR (see [adr/README.md](adr/README.md)). Smaller design changes can be made directly in the module document.
- Keep "Open questions" sections current. When a question is resolved, move the answer into the body of the document (or an ADR) and remove the question.
