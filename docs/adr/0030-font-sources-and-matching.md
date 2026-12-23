# 0030. Font sources, matching and web fonts

- Status: Accepted
- Date: 2026-12-23

## Context

[ADR 0028](0028-truetype-fonts-measurer-and-glyph-drawing.md) added a single TrueType font as an explicit measurer. CSS needs ordered families, matching within a family, and fallback per character. The pure Python implementation must be replaceable ([ADR 0019](0019-replaceable-components-and-image-decoders.md)). This decision covers steps 6h-1 to 6h-3; the matcher and web fonts are not implemented by the source index alone.

## Decision

1. **Sources.** `FontSource.faces()` lists `FontFace` objects. Each exposes `family`, `weight` (OpenType weight class), `width` (OpenType width class, 1–9), `style` (`normal`, `italic`, or `oblique`), `open()` returning a `VectorFont`, and `has_character(code_point)` for coverage. A caller can implement both protocols. `SystemFontSource(directories=None, *, progress=None)` indexes `.ttf`, `.otf`, `.ttc`, and `.woff`; its `errors` records `(path, reason)` for skipped files, inaccessible directories and failed opens or coverage reads. Indexing reads directories and the `name` and `OS/2` tables, preferring typographic family name ID 16 over ID 1. Coverage reads `maxp` and `cmap` only on demand; opening reads and parses the full face only on demand. The per-object index and successful face reads are cached in memory, with no persistent cache. Cancellation discards the incomplete index. WOFF decompression is bounded. CFF outlines are reported as unsupported. Collection faces are indexed individually. Directory symlinks are not followed.

2. **Defaults.** Linux searches `/usr/share/fonts`, `/usr/local/share/fonts`, and `~/.local/share/fonts`; macOS searches `/System/Library/Fonts`, `/Library/Fonts`, and `~/Library/Fonts`; Windows searches `%WINDIR%/Fonts` and `%LOCALAPPDATA%/Microsoft/Windows/Fonts` (the latter via the usual home-directory path). Only the Linux defaults have been checked. Fontconfig is not a runtime dependency. Existing `Page` output continues to use the bitmap measurer unless a caller opts into a future matching measurer. This preserves reproducible output across hosts and avoids unexpected filesystem scans.

3. **Generics and matching (6h-1).** The matcher will accept a configurable mapping of the CSS generic families (`serif`, `sans-serif`, `monospace`, `cursive`, `fantasy`, `system-ui`, `ui-serif`, `ui-sans-serif`, `ui-monospace`, `ui-rounded`, `math`, `emoji`, and `fangsong`) to ordered family names. The mapping is supplied to the matcher by the caller; a built-in Linux-oriented table will provide ordered family lists. Its exact defaults and Chrome/Linux measurements are established with the matcher, not by the index. The matcher accepts computed font properties and a code point and returns a face plus synthetic oblique and bold flags. It follows CSS Fonts 4 width, style, then weight selection, including descriptor ranges. It tries the requested families, generic default and then the whole source by coverage; if no face covers the character, it uses the first available face's `.notdef`. A bounded cache keys results by style and character; combining marks prefer the preceding base face when it covers them. Source and open failures must be recorded visibly while CSS fallback continues.

4. **Measuring and painting (6h-2).** A matching measurer will select faces for a computed style, split text where fallback changes the face, and measure and paint each run with its face's `FontSpec.key`. This retains the display list's explicit glyph source and makes a custom source usable without modifying layout's font parser.

5. **Web fonts (6h-3).** `@font-face` faces form a source ranked ahead of system faces. Loading uses the page loader, descriptor ranges and `unicode-range`; bounded loading and parsing are required. CSS skips failed faces, but every failure is recorded in a page-visible collection analogous to `Page.image_errors`, never silently replaced.

## Inventory comparison

On this Linux host, `fc-list --format '%{file}\t%{index}\t%{family}\t%{style}\t%{weight}\t%{width}\n'` reports 792 patterns and 789 distinct file/index pairs. The index reports 709, all present in fontconfig; all 709 family names occur in the corresponding fontconfig family aliases. It records 60 CFF files and one nonexistent default directory. The remaining 20 fontconfig pairs are named variable-font instances (fontconfig encodes the instance in the upper bits of the index), which this parser does not expose. Width classes 2, 3, 4, 5 and 7 correspond respectively to fontconfig widths 63, 75, 87, 100 and 125. Weight classes 100, 200, 300, 400, 500, 600, 700, 800 and 900 correspond to fontconfig weights 0, 40, 50, 80, 100, 180, 200, 205 and 210; one variable face instead advertises the range `[0 210]`. Style labels are fontconfig names rather than descriptor values: in particular ten named Oblique faces have the OS/2 italic bit and the index reports `italic`, and one face named Semi Bold Italic reports normal from its OS/2 bits. Family aliases, name-derived style labels, fontconfig configuration, variable instances and CFF support therefore remain differences, not evidence of equivalent matching.

## Consequences

The source is replaceable and indexing does not activate real fonts in `Page`. System fonts make results host-dependent when opted in. Matching, generics, synthesis, CSS integration, variable variations, CFF, shaping and web-font loading remain future work until their respective steps are complete.
