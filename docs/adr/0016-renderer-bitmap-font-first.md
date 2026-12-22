# 0016. Renderer fonts: a bundled bitmap font first

- Status: Accepted
- Date: 2026-12-09

## Context

The raster backend ([ADR 0006](0006-renderer-display-list-and-output-backends.md)) must draw text without native dependencies ([ADR 0002](0002-pure-python-and-dependency-policy.md)), and headless output (screenshots, thumbnails, the terminal's pixel mode in [ADR 0012](0012-terminal-color-images-and-pixel-mode.md)) must be deterministic: the same page and viewport give the same pixels on every machine. The renderer module doc listed three options: bundle a bitmap font, write a pure Python TrueType/OpenType parser and rasterizer, or let a `Surface` supply native text. A TrueType rasterizer with anti-aliasing is a project of its own and would hold back the first raster output by a long way.

## Decision

1. Text measurement goes through a `TextMeasurer` protocol (`renderer.fonts.metrics`): advance widths, line box metrics, and snapping of lengths. Layout never assumes a particular font. The text backend uses a `CellMeasurer` (a fixed character grid), the raster backend a font measurer, and a `Surface` may later supply native metrics.
2. The first raster font is [Spleen](https://github.com/fcambus/spleen) by Frederic Cambus, a monospaced bitmap font under the BSD 2-Clause license, shipped as BDF files under `renderer/fonts/data/` (gzip-compressed if that keeps the wheel small) and read through `importlib.resources`. Step 1b picks the sizes to ship (8x16 at least, for the default 16px font size) and records the font's Unicode coverage.
3. A font size picks the bundled size and integer scale whose rendered height (bundled height × scale) is the largest that does not exceed it, with the scale at most 2 below 128px (a bitmap scaled more looks blocky) and the larger bundled height on a tie, so 48px is the 24px font doubled; from 128px the 64px font is scaled by `size // 64`. (Clarified 2026-12-10: the first wording, "the largest bundled size whose height does not exceed it, scaled when the size is at least twice that height", drew 48px text with the 32px font.) bold is synthesized by smearing each glyph right by one stroke width (one font pixel up to the 24px font, two at 32px, four at 64px), italic by shearing; a missing code point draws a replacement box. No anti-aliasing.
4. Licensing: the Spleen license text goes into `THIRD_PARTY_NOTICES`, the `license` expression in `pyproject.toml` gains `BSD-2-Clause`, and the font files are listed in `[tool.setuptools.package-data]` (`tests/test_package.py` checks both).
5. A pure Python TrueType (`glyf`) parser and anti-aliased scanline rasterizer is a later roadmap step. It plugs in as another `TextMeasurer` plus glyph source and does not change layout, paint or the display list (implemented in [ADR 0028](0028-truetype-fonts-measurer-and-glyph-drawing.md)).

## Consequences

- Raster output arrives early and is identical everywhere, which suits golden tests and thumbnails.
- Pages render in a monospaced font, so raster layout differs from a real browser's until TrueType support lands; that is expected for this stage.
- Non-Latin scripts show replacement boxes wherever Spleen has no glyph. A fallback font with wider coverage can be added later through the same interface.
- The wheel grows by the size of the bundled font files.
