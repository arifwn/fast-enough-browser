# 0017. Terminal output encoders in the renderer

- Status: Accepted
- Date: 2026-12-09
- Amends: [0012](0012-terminal-color-images-and-pixel-mode.md) (point 2, division of work)

## Context

[ADR 0012](0012-terminal-color-images-and-pixel-mode.md) gave `ui`'s terminal layer everything terminal-specific: capability detection, color quantization, SGR output, and the kitty, iTerm2 and sixel image encoders. `ui` is parked, and it is expected to move into its own project ([modules/ui.md](../modules/ui.md)). Rendering a page to a terminal headlessly (a `--dump`-like command, a library user printing HTML in color, documentation and tests that show the output) needs the SGR writer and the image encoders, but none of the interactive parts. Keeping those pure functions in `ui` would make headless use depend on the shell project.

## Decision

1. `renderer` owns the pure terminal output functions:
   - `TextGrid.to_ansi(depth)` writes a cell grid as text with SGR escape sequences at the depth the caller passes: `"truecolor"`, `"256"` (the xterm 6×6×6 cube and grey ramp), `"16"` (the standard ANSI colors) or `"none"` (attributes only). Quantization to that depth happens here.
   - `renderer.terminal` holds the kitty graphics protocol, iTerm2 inline image and sixel encoders (sixel with its own palette quantization). They take an RGBA image and a placement in cells and return the escape sequence bytes.
   - `TextBackend` reports image placements (a cell rectangle and the decoded image) next to the cell grid, so a caller can draw real images over the cell-art fallback.
2. These functions do no I/O: they never read the environment, query the terminal or write to a stream.
3. `ui` keeps the interactive and environment-dependent parts: capability detection (environment variables and terminal queries), settings and command-line overrides, the choice of depth and image method, cursor movement, screen updates, input, and tmux passthrough wrapping.
4. The rest of ADR 0012 (the three output levels, the image methods, the detection rules, no external programs) is unchanged.

## Consequences

- Headless users can render a page to colored terminal text, with images, using only `renderer`.
- The encoders and the quantizer are tested in `renderer`'s suite with small fixed images and golden output, with no terminal.
- When `ui` moves out, it depends on these functions instead of carrying its own copies.
- `renderer` grows a small, terminal-specific corner. It stays standard library only and has no knowledge of any particular terminal.
