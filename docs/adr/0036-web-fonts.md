# 0036. Web fonts through `@font-face`

- Status: Accepted
- Date: 2026-12-24

## Context

[ADR 0030](0030-font-sources-and-matching.md) introduced replaceable font sources and opt-in system font matching. CSS already parses `@font-face`; a page needs to turn its enabled rules into faces without fetching every declared font, retain the bitmap default, and bound work on untrusted resources.

## Decision

`WebFontSource` turns a resolver's rules into `FontFace` objects. `Page(fonts=...)` places those faces before the supplied source or matcher's sources, with a separate matcher for each viewport's resolver. Web families shadow system families of the same name. Width, style and weight descriptor ranges participate in matching; for a matching composite family, `unicode-range` is tested before the face is loaded. Equal overlapping ranges prefer the later rule, as measured in Chrome 158 with Liberation Sans and Liberation Serif. When the best-matching weight lacks the character, Chrome goes to the next family rather than a different weight in the same family. A broken face may advance to another face. System sources index full and PostScript names for `local()`.

Sources are tried in `src` order. URLs resolve against the declaring sheet's base URL; `data:` URLs are decoded without a loader. Unsupported format and technology hints are skipped. Successful and failed URL loads are cached across a page's viewport widths, and `Page.font_errors` contains failures. `size-adjust` scales outlines, advances and vertical metrics; ascent, descent and line-gap overrides replace their metrics in em units before that scaling. A Chrome probe at 100px measured the regular font's `A` at 66.703px and its line at 115px, at 150% adjustment 100.063px and 173px, with 150%/40%/20% metric overrides 66.703px and 210px, and with both adjustment and overrides 100.063px and 315px.

Font files are limited to 8 MiB and each page to 64 distinct attempted URLs by default; `Page(max_font_bytes=..., max_font_fetches=...)` and the corresponding `WebFontSource` arguments configure them. WOFF inflation has its existing bound. Font fetches and parsing report progress, and completed bytes survive cancellation during parsing so retry does not refetch them. Glyph outlines are checked when a web face is first used for a character; malformed glyphs become reported face failures. Callers should choose limits appropriate for their loader, which itself is responsible for bounding data received from the network.

There are no asynchronous timers: all `font-display` values behave as `block` without a timeout, because layout synchronously finishes the load or records the failure. `Page` without `fonts=` ignores web fonts and keeps bitmap behavior. Web-font-only pages are not a separate mode: an opted-in page needs a usable supplied fallback source. Text mode remains cell based.

Chrome 158 at 100px with Liberation Sans followed by DejaVu Sans and Noto Sans Devanagari measured normal line heights of 115px for Latin, 117px for Latin plus Arabic, and 133px for Latin plus Devanagari; `line-height: 1`, `1.2` and `200px` remained 100px, 120px and 200px. Fallback glyph metrics therefore contribute to normal line height. With a default-size parent, relative `larger`, `smaller`, `1em` and percentages across a switch to or from lone `monospace` use 13px or 16px respectively as their base. Explicit pixel sizes do not switch; relative sizes inherited from a default size do. A math function such as `calc(1em + 2px)` does not switch: Chrome computes it from the parent's size as is (18px under a 16px parent, 15px under a 13px monospace one).

## Comparison and limits

One hundred separate 800px-wide pages at 16–28px compared inline-block width and height to Chrome 158 at device scale 1. Cases cover descriptor weight and style selection, split and overlapping ranges, `local()`, metric overrides, size adjustment, a failing first URL, and a web family shadowing a system family. Widths were within 0.5px in 82/100 cases, heights in 91/100, and both in 74/100. Some larger width differences occur on strings with kerning that this engine does not implement; Chrome also rounds some normal line heights differently. The installed fonts used for this comparison were TrueType; this host's font index did not list WOFF files.

Ten 800×600 screenshots of these short single-line pages were compared channel by channel against Chrome with scrollbars hidden. Differences below are absolute RGB differences on a 0–255 scale over the whole image; the mostly white area makes the means small.

| Case | Mean | Maximum |
| --- | ---: | ---: |
| Normal | 0.0917 | 255 |
| Weight ranges | 0.0673 | 255 |
| Style | 0.0639 | 255 |
| Split ranges | 0.0577 | 255 |
| `local()` | 0.1131 | 255 |
| Size adjustment | 0.0843 | 255 |
| Metric overrides | 0.0258 | 253 |
| Failed first source | 0.0782 | 255 |
| Overlapping ranges | 0.0484 | 255 |
| Family shadow | 0.0266 | 240 |

The source path was tested with all 1,816 truncations of a generated font, 10,000 fixed-seed bit flips, an out-of-bounds `loca`, 65,535 glyphs in a deep composite chain, and a 65,535-group cmap. On this host the hostile rule tests measured 0.527s/0.926s for 5,000/10,000 range rules, 0.052s/0.068s for 500/1,000 failing families, and 0.008s/0.016s for 500/1,000 source entries. These timings include parsing and are sensitive to concurrent load.

With `tools/bench_render.py --sections 20`, each tree's own interpreter, and three alternating runs, master bitmap layout was 16.97/18.49/17.15ms, display-list paint 8.82/9.32/8.09ms, viewport raster 9.67/9.12/9.81ms and system-font layout/paint/raster 85.16/105.44/83.64ms. This step measured 17.96/16.92/16.70ms, 8.77/7.63/7.92ms, 10.16/8.35/8.45ms and 89.41/83.16/84.82ms respectively; its new web-font line was 131.92/128.17/125.85ms. The first step run preceded a restriction of the fallback-metrics cache to immutable computed styles; the remaining runs used that restriction. The web-face descriptor-group correction was made after these measurements. These are host-specific best-of-three timings, not pixel equivalence claims.

WOFF2, `CFF2`, colour font technologies (CFF 1 is read since [ADR 0037](0037-cff-outlines.md)), variable-font axes, font-display timers, all localized aliases, shaping and GPOS remain unsupported. Normal line metrics use the implementation's fractional values rather than Chrome's integer line-height rounding.
