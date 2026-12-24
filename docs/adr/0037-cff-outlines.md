# 0037. CFF outlines in OpenType fonts

- Status: Accepted
- Date: 2026-12-24

## Context

[ADR 0028](0028-truetype-fonts-measurer-and-glyph-drawing.md) read only `glyf` outlines. OpenType fonts with PostScript outlines (`OTTO`, a `CFF ` table) include most CJK fonts (Source Han, Noto CJK) and the URW faces in `gsfonts`, so those were skipped and CJK text drew as `.notdef`. The formats are Adobe Technical Notes #5176 (CFF) and #5177 (Type 2 charstrings).

## Decision

1. **One font class.** `TrueTypeFont` keeps its name and `parse_truetype` stays the entry point; CFF is a second outline backend inside it, not a sibling class. Everything outside the outlines (`hhea`, `hmtx`, `OS/2`, `cmap`, `name`, `post`, `kern`, `maxp` 0.5) is shared, and the measurer's ASCII path, the glyph mask cache, `glyph_bounds`, kerning and synthetic styles need no second implementation. An `OTTO` font uses `CFF `; other sfnt flavours use `glyf` when present and `CFF ` otherwise. `CFF2` raises `FontError`.

2. **Lazy parsing (`renderer/fonts/truetype/_cff.py`).** Opening reads the header, the Top DICT, the INDEX headers and, for CID fonts, the FDSelect. INDEX offsets are checked when an item is read, so a charstring, subroutine, Font DICT or Private DICT costs nothing until a glyph needs it. Opening also interprets the glyph for `x` when `OS/2` gives no x-height.

3. **Interpreter.** All Type 2 path, hint, subroutine, flex, arithmetic and storage operators, as an explicit-stack loop with no recursion. Hints only count stems, to find the length of `hintmask`/`cntrmask` data. Advance widths come from `hmtx`, so charstring widths are dropped. `random` returns 0.5 to keep output reproducible. `FontMatrix` (the Font DICT's, then the Top DICT's) scales charstring units to font units.

4. **Limits.** 48 operands, 10 subroutine levels, 32 transient entries, 100,000 operators and 100,000 points per glyph (`MAX_CHARSTRING_OPERATORS`, `MAX_CFF_POINTS`), and coordinates within one million font units. Every violation is a `FontError`. The outline cache of a font now also holds at most 2,000,000 numbers, for `glyf` too, because a small file can make every glyph huge.

5. **CID-keyed fonts.** `ROS` selects `FDArray` and `FDSelect` (formats 0 and 3, the format 3 ranges checked for order and coverage at open). Each Font DICT's Private DICT and local subroutines are read once, on first use.

6. **`seac`.** The four-operand form of `endchar` runs the base and accent charstrings, finding them through StandardEncoding and the charset (formats 0 to 2 and ISOAdobe; the predefined Expert charsets are refused). Components cannot nest, and CID fonts cannot use it. The `Encoding` table is not read.

7. **Fonts from everywhere.** `SystemFontSource` indexes `OTTO` files, CFF faces in collections and `OTTO`-flavoured WOFF 1.0, and records `CFF2`-only files in `errors`. A web font's glyph 0, and a combining mark kept on its base's web face, are interpreted before use, so that a broken charstring is reported in `Page.font_errors` instead of raising during paint.

8. **CJK fallback.** The default fallback list gains Source Han Sans CN, JP and KR, after the script families and before the emoji font. Chrome 158 on the measurement host takes Han, kana, bopomofo, jamo and full-width forms from CN, Extension B from JP and Hangul syllables from KR, in every generic family, whatever `lang` says (locale `en_US`). This order gives the same choices.

## Consequences

- With `fonts=`, CJK text is drawn, and named `gsfonts` families and `OTTO` web fonts work. Without `fonts=` nothing changes.
- Because system CFF faces are now candidates, fallback and named-family matching can pick different faces than before with `fonts=`.
- Chrome picks fallback per shaped run, we per character: CJK punctuation standing alone (`abc。`) comes from Noto Sans Mongolian in Chrome and from Source Han Sans CN here. Inside CJK text both use Source Han.
- The fallback names are those of one host; Noto CJK installations are reached only by the name-order scan.
- `CFF2`, variable fonts, hinting, Type 1, bare `.cff` files and WOFF2 stay unsupported.
