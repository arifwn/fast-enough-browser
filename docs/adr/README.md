# Architecture decision records

An ADR records one significant decision: the situation that called for it, what was decided, and what follows from it. ADRs are not rewritten when circumstances change. A new ADR supersedes the old one, and the old one's status is updated to point to it.

## When to write one

Write an ADR when a change affects:

- module boundaries or the dependency rules in [../architecture.md](../architecture.md),
- the dependency policy (adding any runtime dependency, or allowing one in a new module),
- packaging and distribution,
- an interface that several modules or external users rely on (for example `js.api`, the CSS element protocol, the renderer `Surface`).

## Process

1. Copy the template below to `NNNN-short-title.md`, using the next free number.
2. Set the status to `Proposed` and open a pull request.
3. Once agreed, change the status to `Accepted` and update the affected design documents in the same change.

Statuses: `Proposed`, `Accepted`, `Rejected`, `Deprecated`, `Superseded by NNNN`.

## Index

| # | Title | Status |
| --- | --- | --- |
| [0001](0001-record-architecture-decisions.md) | Record architecture decisions | Accepted |
| [0002](0002-pure-python-and-dependency-policy.md) | Pure Python and dependency policy | Accepted |
| [0003](0003-module-boundaries-and-dependency-direction.md) | Module boundaries and dependency direction | Accepted |
| [0004](0004-single-distribution-with-extras.md) | Single distribution with optional extras | Accepted |
| [0005](0005-pluggable-js-engine-interface.md) | Pluggable JavaScript engine interface | Accepted |
| [0006](0006-renderer-display-list-and-output-backends.md) | Renderer display list and output backends | Accepted |
| [0007](0007-src-layout.md) | src layout | Accepted |
| [0008](0008-browser-launcher-module.md) | Browser launcher module | Accepted |
| [0009](0009-platform-shells-extras-and-discovery.md) | Platform shells, extras and shell discovery | Accepted |
| [0010](0010-stdlib-terminal-shell.md) | Standard library terminal shell | Accepted |
| [0011](0011-element-namespaces.md) | Element namespaces | Accepted |
| [0012](0012-terminal-color-images-and-pixel-mode.md) | Terminal colors, character-cell images and pixel mode | Accepted |
| [0013](0013-license-mpl-2.md) | License: Mozilla Public License 2.0 | Accepted |
| [0014](0014-element-state-for-pseudo-classes.md) | Element state for pseudo-classes | Accepted |
| [0015](0015-document-stylesheets-protocol.md) | Document stylesheets protocol | Accepted |
| [0016](0016-renderer-bitmap-font-first.md) | Renderer fonts: a bundled bitmap font first | Accepted |
| [0017](0017-terminal-output-in-renderer.md) | Terminal output encoders in the renderer | Accepted |
| [0018](0018-presentational-hints-in-the-cascade.md) | Presentational hints in the cascade | Accepted |
| [0019](0019-replaceable-components-and-image-decoders.md) | Replaceable components and image decoders | Accepted |
| [0020](0020-progress-reports-and-cancellation.md) | Progress reports and cancellation | Accepted |
| [0021](0021-sandboxed-engine-process.md) | The engine runs in a sandboxed process | Accepted |
| [0022](0022-vector-paths-and-replaceable-path-rasterizer.md) | Vector paths in the display list, and the replaceable path rasterizer | Accepted |
| [0023](0023-semantic-borders-radii-and-outlines-in-the-display-list.md) | Borders, rounded corners and outlines stay semantic in the display list | Accepted |
| [0024](0024-gradients-shadows-and-text-clips-in-the-display-list.md) | Gradients, shadows and text clips stay semantic in the display list | Accepted |
| [0025](0025-clips-with-radii-and-opacity-groups-in-the-display-list.md) | Clips with radii and opacity groups stay semantic in the display list | Accepted |
| [0026](0026-transforms-as-matrices-in-the-display-list.md) | Transforms are matrices in the display list | Accepted |
| [0027](0027-container-queries.md) | Container queries across CSS and the renderer | Accepted |
| [0031](0031-events-and-mutation-observers.md) | Events and mutation observers in `dom` | Accepted |
| [0033](0033-incremental-parsing-and-script-hooks.md) | Incremental parsing, script hooks and `document.write` in `dom` | Accepted |
| [0034](0034-svg-gradients-clip-paths-and-opacity.md) | SVG gradients, clip paths, group opacity and fractional tiles | Accepted |
| [0035](0035-fetching-with-net.md) | Fetching with `net`: model, schemes and limits | Accepted |
| [0036](0036-web-fonts.md) | Web fonts through `@font-face` | Accepted |
| [0037](0037-cff-outlines.md) | CFF outlines in OpenType fonts | Accepted |
| [0038](0038-svg-text.md) | SVG text | Accepted |
| [0039](0039-cookies-and-the-http-cache.md) | Cookies and the HTTP cache | Accepted |
| [0040](0040-javascript-api-and-engines.md) | The JavaScript API and its engines | Accepted |
| [0041](0041-reference-engine-execution-model.md) | How the reference engine runs scripts | Accepted |
| [0042](0042-node-compatible-runtime.md) | A Node-compatible runtime | Accepted |
| [0043](0043-page-driver-and-front-ends.md) | A browser without JavaScript: the page driver and three front ends | Accepted |
| [0044](0044-downloads.md) | Downloads: streaming bodies and a download manager | Accepted |
| [0045](0045-scrolling.md) | Scrolling: drawing at the page scale and moving the last frame | Accepted |
| [0046](0046-progressive-display.md) | Progressive display | Accepted |
| [0047](0047-text-selection.md) | Text selection | Accepted |
| [0048](0048-the-context-menu.md) | The context menu | Accepted |
| [0049](0049-saving-a-page.md) | Saving a page | Accepted |
| [0050](0050-fixed-and-sticky-while-scrolling.md) | Fixed and sticky boxes while scrolling | Accepted |
| [0051](0051-input-first-scrolling.md) | Input first scrolling | Accepted |
| [0052](0052-css-masks.md) | CSS masks | Accepted |

## Template

```markdown
# NNNN. Title

- Status: Proposed
- Date: YYYY-MM-DD

## Context

What situation or problem calls for a decision. Facts, constraints, forces.

## Decision

What we will do, stated plainly.

## Consequences

What becomes easier, what becomes harder, follow-up work, risks.
```
