# 0030. Font sources, matching and web fonts

- Status: Accepted
- Date: 2026-12-23

## Context

[ADR 0028](0028-truetype-fonts-measurer-and-glyph-drawing.md) added a single TrueType font as an explicit measurer. CSS needs ordered families, matching within a family, and fallback per character. The pure Python implementation must be replaceable ([ADR 0019](0019-replaceable-components-and-image-decoders.md)). This decision covers steps 6h-1 to 6h-3; the matcher and web fonts are not implemented by the source index alone.

## Decision

1. **Sources.** `FontSource.faces()` lists `FontFace` objects. Each exposes `family`, `weight` (OpenType weight class), `width` (OpenType width class, 1–9), `style` (`normal`, `italic`, or `oblique`), `open()` returning a `VectorFont`, and `has_character(code_point)` for coverage. A caller can implement both protocols. `SystemFontSource(directories=None, *, progress=None)` indexes `.ttf`, `.otf`, `.ttc`, and `.woff`; its `errors` records `(path, reason)` for skipped files, inaccessible directories and failed opens or coverage reads. Indexing reads directories and the `name` and `OS/2` tables, preferring typographic family name ID 16 over ID 1. Coverage reads `maxp` and `cmap` only on demand; opening reads and parses the full face only on demand. The per-object index and successful face reads are cached in memory, with no persistent cache. Cancellation discards the incomplete index. WOFF decompression is bounded. CFF outlines are indexed since [ADR 0037](0037-cff-outlines.md); `CFF2`-only files are reported as unsupported. Collection faces are indexed individually. Directory symlinks are not followed.

2. **Defaults.** Linux searches `/usr/share/fonts`, `/usr/local/share/fonts`, and `~/.local/share/fonts`; macOS searches `/System/Library/Fonts`, `/Library/Fonts`, and `~/Library/Fonts`; Windows searches `%WINDIR%/Fonts` and `%LOCALAPPDATA%/Microsoft/Windows/Fonts` (the latter via the usual home-directory path). Only the Linux defaults have been checked. Fontconfig is not a runtime dependency. `Page(fonts=source_or_matcher)` opts into matched fonts; `tools/render.py --fonts system` uses a system source. Without this option `Page` continues to use the bitmap measurer. The default will not switch automatically: reproducible output and avoiding unexpected filesystem scans take precedence; a future change requires an explicit design decision.

3. **Generics and matching (6h-1).** `FontMatcher(sources, generic=None).match(style, code_point, *, base=None)` accepts computed font properties and returns `FontMatch(face, synthetic_oblique, synthetic_bold, oblique_angle)`. Its replaceable generic table maps CSS generic keywords to ordered family names. Linux defaults, measured with Chrome 158 and multiple Latin, non-Latin and mathematical strings, are: `serif`, `cursive`, `fantasy`, `ui-serif`, `ui-sans-serif`, `ui-monospace`, `ui-rounded`, `math` and `fangsong` → Liberation Serif; `sans-serif` → Liberation Sans; `monospace` → Noto Sans Mono; `system-ui` → Noto Sans; `emoji` → Noto Color Emoji. These are host and locale dependent; matching widths alone can leave aliases indistinguishable. `fc-match` on this host instead returns Noto Serif for serif, Noto Sans for sans-serif and fantasy, Z003 for cursive, DejaVu Math TeX Gyre for math, and Noto Fangsong KSS Rotated for fangsong. Noto Color Emoji lacks supported TrueType outlines, so it is skipped when opened. A caller can replace the entire generic map.

   Matching narrows by width, style and weight in that order, with OpenType width classes mapped to percentages and ranges retained. Names use Unicode case folding without normalization. For each requested family the closest face is checked for coverage; a missing glyph goes to the next family, then the generic serif default, the configurable `fallback` list, and finally remaining families in case-folded name order. Each family uses the same face selection. If no face has the character, `.notdef` comes from the first usable requested face, else the first usable source face. Source and face failures are recorded in `FontMatcher.errors` and failed faces are skipped. A 4096-entry per-matcher LRU bounds `(style, code point, base face)` choices. A combining mark stays on its base's face, even when that face lacks the mark. In a Chrome 158 canvas test, `Ж` plus combining acute with `Noto Sans Coptic, Liberation Sans` painted identically to Liberation Sans alone: the first family covered the mark but not the base, and the mark stayed with the fallback base. Source order breaks otherwise equal matches within a family.

   The default fallback order is DejaVu Sans, Noto Sans Devanagari, Noto Sans Bengali, Noto Sans Thai, Noto Sans Ethiopic, and Noto Color Emoji; [ADR 0037](0037-cff-outlines.md) added Source Han Sans CN, JP and KR before the emoji font. Chrome 158 on this host measured Arabic, Armenian, Georgian and symbols like DejaVu Sans; Devanagari, Bengali, Thai and Ethiopic matched their respective Noto Sans families. Hebrew, Greek, Cyrillic, arrows, box drawing and math matched Liberation Sans. Bengali UI and some arrow and math families have indistinguishable widths in these samples. Emoji matched Noto Color Emoji, which cannot currently be opened. These results compare 100px canvas `measureText` widths for sample strings with named installed families, restricted to faces covering the sample. `fc-match` on the first character instead selected DejaVu Sans for Arabic, Hebrew, Armenian, Georgian, symbols, arrows, box drawing, math and emoji; Noto Sans for Greek and Cyrillic; and the same Noto Sans script families for Devanagari, Bengali, Thai and Ethiopic. Width equality cannot prove which face Chrome used, and the choice depends on the installed fonts and locale.

   In a Chrome 158 `@font-face` probe using distinct-width local fonts, requested weight 400 selected the declared 500 face over 300 and requested width 100% selected 75% over 125%. When two declarations differed only as italic versus oblique, Chrome selected the later declared face for both requests; this matcher retains the specification’s distinction, so that case differs.

   On Chrome 158/Linux, a single Liberation Sans Regular face measured at 200px shows a roughly 14° synthetic slant; at 160px, synthesized bold first appears at requested weight 600. At 200px the bold glyph's ink expands approximately five pixels, but drawing synthesis is deferred to 6h-2. Both operations are suppressed by the respective `font-synthesis` longhands.

4. **Measuring and painting (6h-2).** `MatchingMeasurer` selects faces for a computed style, splits text where fallback changes the face, and measures each run with its face's advances and kern pairs. The first available face supplies the line strut; fallback glyphs can enlarge normal line-height (updated in ADR 0036). On Chrome 158, a 100px line of Devanagari with Noto Sans Coptic first and Noto Sans Devanagari second is 148px high, the same as Coptic alone; Devanagari alone is 131px high. Chrome computes a lone generic `monospace` family's `medium` size as 13px; a named family, a family list, or `ui-monospace` retains 16px. A change of family adjusts an inherited `medium` size, but not an inherited explicit pixel size. Painting emits each run with its face's `FontSpec.key`; `RasterBackend(fonts=measurer)` keeps a live mapping of faces opened by the measurer, including custom faces. Synthetic oblique shears outlines by the selected angle, and synthetic bold expands their coverage by 1/64 of the font size in each direction, without changing advances. In a 200px Liberation Sans canvas screenshot, against Chrome 158, mean per-pixel grayscale error over the 350×347 image was 0.233 for oblique and 1.336 for bold (maximum errors 98 and 255 respectively). These differences include rasterization and hinting. Noto Color Emoji has no supported `glyf` outlines and is skipped on opening; unmatched characters use `.notdef`.

   A `Page` using its own resolver and the pre-existing bitmap or caller-supplied nonmatching measurer keeps the former 16px monospace default, preserving existing page output. Standalone CSS resolvers and opted-in matching pages use the measured 13px rule. Cell-mode layout uses a separate resolver with the prior default, so `em` widths and text wrapping remain unchanged by opting in. A caller-supplied resolver retains its own behavior. The private resolver setting is passed through `ComputeContext.legacy_bitmap_font_sizes` during font-size computation; relative sizes derived from the default medium size follow family switches as described in ADR 0036.

5. **Web fonts (6h-3).** Implemented in [ADR 0036](0036-web-fonts.md): `@font-face` faces form a source ranked ahead of system faces, with lazy loading, descriptor ranges, `unicode-range`, resource limits and `Page.font_errors`. The first face supplies the line strut and fallback faces used by glyphs can enlarge a normal line. Relative sizes derived from the default medium size adjust across a lone monospace family switch.

## Inventory comparison

On this Linux host, `fc-list --format '%{file}\t%{index}\t%{family}\t%{style}\t%{weight}\t%{width}\n'` reports 792 patterns and 789 distinct file/index pairs. The index reports 709, all present in fontconfig; all 709 family names occur in the corresponding fontconfig family aliases. It records 60 CFF files and one nonexistent default directory. The remaining 20 fontconfig pairs are named variable-font instances (fontconfig encodes the instance in the upper bits of the index), which this parser does not expose. Width classes 2, 3, 4, 5 and 7 correspond respectively to fontconfig widths 63, 75, 87, 100 and 125. Weight classes 100, 200, 300, 400, 500, 600, 700, 800 and 900 correspond to fontconfig weights 0, 40, 50, 80, 100, 180, 200, 205 and 210; one variable face instead advertises the range `[0 210]`. Style labels are fontconfig names rather than descriptor values: in particular ten named Oblique faces have the OS/2 italic bit and the index reports `italic`, and one face named Semi Bold Italic reports normal from its OS/2 bits. Family aliases, name-derived style labels, fontconfig configuration, variable instances and CFF support therefore remain differences, not evidence of equivalent matching.

## Consequences

The source is replaceable and system fonts make results host-dependent when opted in. Variable variations, CFF2 and shaping remain future work. The inventory comparison above predates CFF support (ADR 0037).

## Chrome comparison for 6h-2

On the measurement host, 300 `inline-block` spans (30 strings in each family at 16px, with three weights per family and weights 100–900 across the corpus, plus normal and italic styles) were compared to Chrome 158 `getBoundingClientRect()` at device scale 1. The strings cover Latin, digits, punctuation, Cyrillic, Greek, Arabic, Devanagari, combining marks, emoji and symbols. The table gives all cases within 0.5px and, separately, those within 0.5px after excluding the six Arabic/Devanagari strings and the emoji string per family. The latter column still includes GPOS and other differences; it is not a claim that all remaining strings agree.

| Family | All within 0.5px | Excluding shaping and emoji |
| --- | ---: | ---: |
| serif | 24/30 | 23/23 |
| sans-serif | 22/30 | 22/23 |
| monospace | 23/30 | 23/23 |
| system-ui | 19/30 | 18/23 |
| Liberation Sans | 22/30 | 21/23 |
| Liberation Serif | 22/30 | 22/23 |
| DejaVu Sans | 24/30 | 23/23 |
| Noto Sans | 15/30 | 14/23 |
| Noto Serif | 16/30 | 16/23 |
| Noto Sans Mono | 24/30 | 23/23 |

For a GPOS example, Noto Sans Medium `AVATAR To Wa` measures 106.734px in Chrome and 111.680px here. Chrome with `font-kerning: none` measures 111.688px; this installed font has GPOS and no `kern` table. Arabic `العربية` at 16px serif measures 43.734px in Chrome versus 69.313px here without joining. Devanagari `नमस्ते` at sans-serif 800 italic measures 33.797px versus 44.320px without Indic shaping. Colour emoji often differ because Chrome uses its bitmap emoji font while this engine skips it. Other differences include font selection, unsupported shaping/kerning and subpixel rounding.

Ten 800×600 screenshots of four-paragraph pages were compared against `tools/render.py --fonts system` at device scale 1, with Chrome scrollbars hidden. Mean and maximum absolute RGB channel differences are on a 0–255 scale over the full image. Break differences count the symmetric difference between sets of word indices starting a new line, summed across the paragraphs; a moved break can contribute two. Chrome positions were measured with a range on the first character of each word.

| Family | Mean | Maximum | Different break boundaries |
| --- | ---: | ---: | ---: |
| serif | 2.263 | 231 | 0 |
| sans-serif | 6.188 | 232 | 1 |
| monospace | 3.983 | 232 | 3 |
| system-ui | 6.828 | 242 | 1 |
| Liberation Sans | 8.569 | 242 | 3 |
| Liberation Serif | 2.708 | 243 | 0 |
| DejaVu Sans | 2.016 | 231 | 0 |
| Noto Sans | 6.452 | 231 | 0 |
| Noto Serif | 5.045 | 231 | 0 |
| Noto Sans Mono | 4.855 | 231 | 0 |

With one 50-family list (only the last installed) and one paragraph alternating Latin and Arabic characters, warm-source layout took 0.577s for 50,000 characters and 1.280s for 100,000, a 2.22× ratio. The progress tests cancel at every report during indexing and font parsing, for both `ProgressCancelled` and ordinary callback errors.

The `--sections 20` render benchmark was run in alternating master and step worktrees three times, each using its own interpreter. Master bitmap layout took 42.63/16.79/17.03ms, display-list paint 17.11/7.77/7.59ms and viewport raster 28.16/9.83/9.18ms. The step took 17.15/16.89/36.55ms, 8.34/7.97/17.29ms and 11.76/9.52/23.22ms respectively. Its warm-source system-font layout, paint and viewport raster line took 89.95/80.67/107.72ms. Times are host-specific and subject to concurrent load; they are not pixel-equivalence tests.
