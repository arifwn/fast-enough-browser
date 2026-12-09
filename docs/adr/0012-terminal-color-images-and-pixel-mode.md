# 0012. Terminal colors, character-cell images and pixel mode

- Status: Accepted
- Date: 2026-12-02
- Amended by: [0017](0017-terminal-output-in-renderer.md) (point 2: SGR output, quantization and the image encoders move to `renderer`)

## Context

[ADR 0010](0010-stdlib-terminal-shell.md) plans the terminal shell as a lynx-style text browser on VT escape sequences, with truecolor and a fallback to 256 and 16 colors, and "optional later" inline images through the kitty or sixel protocols. That leaves three things undecided:

- how page styling (CSS colors, bold, italics, underline) reaches the terminal, and what happens on terminals with fewer colors or none;
- how images appear on the many terminals that cannot show real pixels;
- whether a capable terminal can show the page as it would look in a GUI browser, not only images inside a text layout.

Modern terminals differ widely. kitty, Ghostty, WezTerm and Konsole support the kitty graphics protocol; iTerm2, WezTerm and mintty support iTerm2 inline images; foot, xterm (in VT340 mode), Windows Terminal 1.22+, Konsole and mlterm support sixel. Tools such as [viu](https://github.com/atanunq/viu) and chafa show the usual approach: use a graphics protocol when the terminal has one, otherwise draw the image with Unicode block or braille characters in color. The base install must stay standard library only ([ADR 0002](0002-pure-python-and-dependency-policy.md)), so we cannot depend on those tools or on an imaging library.

## Decision

1. **Three output levels**, chosen per terminal from detected capabilities and user settings. Text mode is always available, and each level falls back to the one before it.
   - **Text mode with styling** (default). The renderer's `TextBackend` works from the layout tree ([ADR 0006](0006-renderer-display-list-and-output-backends.md)) and produces a grid of styled cells: character, foreground and background RGB color, bold, italic, underline, strikethrough, and the link or form field the cell belongs to. The terminal layer maps colors to the terminal's depth (24-bit, 256, 16, or none) and attributes to SGR sequences. Color is off when `NO_COLOR` is set, when output is not a TTY, or when the user turns it off. Page background colors can be shown in full, limited to foreground colors, or ignored, because a page's backgrounds can clash with the terminal's own theme.
   - **Images as character-cell art** inside text mode. An image is scaled to its box in cells and drawn with one of these methods, best first:
     - half blocks (`▀`/`▄`, two vertical pixels per cell, each with its own color), the default on color terminals;
     - quadrant and sextant blocks (2×2 and 2×3 pixels per cell), as an option, because sextants need a font with Unicode's Symbols for Legacy Computing;
     - braille patterns (2×4 dots per cell with one foreground color), the highest resolution, best for line art and low color depths;
     - an ASCII brightness ramp, for terminals without Unicode or color.

     The conversion uses the terminal's cell aspect ratio (about 1:2 when unknown) and dithering at low color depths.
   - **Real images and pixel mode** on terminals with a graphics protocol (kitty graphics, iTerm2 inline images, sixel):
     - *Inline images*: text mode stays, and images are drawn with real pixels in their boxes instead of character art (ADR 0010's optional item).
     - *Pixel mode*: the whole page viewport is rasterized by the renderer's `RasterBackend` from the display list at the terminal's pixel size and shown as one image, so the page looks as it would in a GUI shell. The chrome (address bar, status line) stays in text rows. Mouse input maps to page pixels for hit testing, using SGR pixel mouse reporting (mode 1016) where the terminal supports it and cell coordinates scaled by the cell size otherwise.
2. **Division of work.** `renderer` stays terminal-agnostic: `TextBackend` produces styled cells with full RGB colors, a pure image-to-cells converter (the methods above) turns decoded images into styled cells, and `RasterBackend` produces RGBA pixels. `ui`'s terminal layer owns everything terminal-specific: capability detection, color quantization to the terminal's depth, SGR output, and the kitty, iTerm2 and sixel encoders (sixel needs its own palette quantization to at most 256 colors).
3. **Capability detection** combines environment variables (`NO_COLOR`, `COLORTERM`, `TERM`, `TERM_PROGRAM`, `KITTY_WINDOW_ID`, `WT_SESSION`, `TMUX`) with short-timeout terminal queries: primary device attributes (sixel), the kitty graphics query, `XTVERSION`, and the cell size in pixels (`TIOCGWINSZ` pixel fields, or `CSI 16 t`). Detection can be wrong, so every choice has an override in settings and on the command line: color depth (`auto`, `truecolor`, `256`, `16`, `none`), image method (`auto`, `kitty`, `iterm2`, `sixel`, `halfblocks`, `quadrants`, `sextants`, `braille`, `ascii`, `none`) and render mode (`text`, `pixels`). Inside tmux or screen, graphics protocols need passthrough, so detection defaults to character-cell art there unless the user opts in.
4. **No external programs.** The encoders are written in Python with the standard library (`zlib`, `base64`, `struct`). viu and chafa serve as references for behaviour, not as dependencies.

## Consequences

- The same terminal shell scales from a plain VT100-like console (monochrome text and ASCII images) to a pixel-accurate page view in kitty, Ghostty, iTerm2 or WezTerm, without a dependency.
- Pixel mode is only as good as the pure Python rasterizer and fonts (see the open questions in [modules/renderer.md](../modules/renderer.md)), and it is the slowest mode. Mitigations: rasterize a strip taller than the viewport and crop it while scrolling, send raw RGBA with zlib compression to kitty instead of encoding PNG, reuse image ids so unchanged images are not sent again, and repaint only changed regions where the protocol allows it.
- Pixel mode has no character grid, so keyboard link navigation needs a focus ring painted into the raster, and text cannot be selected with the terminal's own selection. Text mode remains the mode for those uses.
- Two output paths, styled cells and pixels, must both be kept working as layout grows. ADR 0006 already accepts this for the text backend.
- The encoders, the color quantizer and the image-to-cells converter can be tested headlessly with small fixed images and golden output, without a terminal.
