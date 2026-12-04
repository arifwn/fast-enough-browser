# 0013. License: Mozilla Public License 2.0

- Status: Accepted
- Date: 2026-12-04

## Context

The project started under GPL-3.0-only, chosen when fastenough was meant to be a standalone web browser. Its core strength has since turned out to be its pure Python modules (`dom`, `css`, later `js` and `renderer`), which other Python projects can embed: a sanitizer, an email CSS inliner, an HTML to PDF generator, a headless test DOM, use under Pyodide, and more.

Under the GPL any program that imports fastenough and is distributed must also be GPL. That excludes most of those users. The libraries fastenough would replace or sit next to (lxml, html5lib, bleach, premailer, WeasyPrint, jsdom) are nearly all permissive.

We still want improvements to fastenough itself to come back to the project. The options considered:

- **LGPL-3.0.** Library-friendly copyleft, but written around C linking. In Python it is unclear how subclassing, monkeypatching or copying a module should be treated, and the requirement that users can replace the library is awkward for frozen applications (PyInstaller, Nuitka), zipapps and Pyodide bundles. Its installation-information clause and its place on many corporate "ask first" lists also limit adoption.
- **Apache-2.0 or BSD.** Maximum adoption, but changes to fastenough do not have to be shared.
- **MPL-2.0.** File-level copyleft: whoever distributes a modified fastenough file must make that file's source available under MPL-2.0, while their own files can use any license. It needs no linking theory, works with any packaging, is GPL-compatible by default, and corporate legal teams widely accept it.

Arif Widi Nugroho is the only copyright holder so far, so the project can be relicensed without anyone else's consent.

## Decision

1. fastenough is licensed under the Mozilla Public License 2.0 (`MPL-2.0`), starting with the first release after 0.0.1. `LICENSE` holds the unmodified license text and `pyproject.toml` declares `license = "MPL-2.0"`.
2. The Exhibit B "Incompatible With Secondary Licenses" notice is **not** applied, so fastenough stays usable by GPL, LGPL and AGPL projects.
3. One license covers the whole distribution, browser and shells included ([ADR 0004](0004-single-distribution-with-extras.md)): there is no separate GPL part.
4. The Exhibit A notice lives in the README and in `LICENSE`, the location MPL-2.0 allows when per-file notices are not used. Adding the notice as a header to each source file is allowed but not required.
5. Bundled third-party material keeps its own license: the user-agent stylesheet `html.css` (BSD-3-Clause, WHATWG) and the conformance suites under `tests/data/` (each with its own `LICENSE`).
6. Contributions are accepted under MPL-2.0 (inbound equals outbound). Whether to require a Developer Certificate of Origin sign-off is left to a later decision, before the first outside contribution is merged.

## Consequences

- Python projects of any license, proprietary ones included, can import fastenough, subclass its classes and bundle it into frozen applications or Pyodide builds.
- Anyone who distributes a modified fastenough file must publish that file's source under MPL-2.0. New files of their own, kept separate, are not affected.
- As with the GPL and LGPL, use as a network service carries no obligation to share source. Most of the planned sibling projects run on servers, so this is no loss compared with the GPL.
- Version 0.0.1, already on PyPI, stays GPL-3.0-only. Only later releases are MPL-2.0.
- Once there are outside contributors, relicensing again needs their consent, so this choice should be treated as long-term.
