# 0050. Fixed and sticky boxes while scrolling

- Status: Accepted
- Date: 2026-12-27

## Context

A `position: fixed` box was laid out against the viewport at scroll 0 and
scrolled away with the page, `position: sticky` was offset for scroll 0 only,
and `background-attachment: fixed` was drawn as `scroll`. Sites with a fixed
header or sticky table heads lost them on the first wheel step. A layout takes
seconds on a long page, so a scroll must not run one.
[ADR 0045](0045-scrolling.md) moves the last frame on a scroll and said that
this would have to be revisited.

## Decision

### Layout keeps scroll 0 and records anchors

Layout does not depend on the scroll position. It puts an anchor on a box
(`Box.scroll_anchor`, `renderer/_scrolling.py`): the viewport for a fixed box
whose containing block is the viewport, and for a sticky box whose scrollport is
the viewport the rectangles and insets from which its offset at any position
follows. The display list brackets the commands of an anchored box with
`PushScrolling(anchor)` and `PopScrolling`. Whoever draws, or asks where
something is, resolves the anchors for a scroll position:

- pixels: `backends/_scrolled.py` moves the commands by whole device pixels
  before they are drawn (`Page.paint`, after the page scale);
- hit testing, find, links, the caret, the selection, focus rings and damage:
  `HitIndex.at(x, y)`, a view of the index with the moved entries shifted;
- text mode: `TextBackend.render(detach=True)` leaves the anchored boxes out of
  the grid and `TextGrid.scrolled(...)` draws them over the rows shown, at whole
  cells.

A box under a transformed ancestor is not anchored (the ancestor is its
containing block, or it does not stick). A fixed background is an anchor for
the image alone: it is positioned and tiled in the viewport and clipped to the
box.

A sticky box is pushed by its insets and held inside its containing block less
its margins; when two opposite insets cannot both be met, the near one (top,
left) wins. The parts of a table are held by the table.

### The moved frame

A move is still right for everything that scrolls. What stays is painted again,
both where it was and where the move took its old pixels, and where it is now.
When the rectangles of all that are unknown (a transform, a shape without
bounds) or add up to more than half the frame, the whole frame is painted, as
for any other damage.

### The window's scroll bars have strips

A bar lying over the page hid what was under it. `frame_pixels(scrollbar=)`
takes the whole view; the engine lays the page out and draws it beside the bars
it needs and answers with `bars`. As in Chrome 158, layout is narrowed while
media queries and viewport units see the whole view, a bar that was needed
without it stays even if the page then fits, and `overflow` on the viewport
removes or forces a bar. The engine decides, since only it has the layout, and
keeps the decision until the layout changes. A new page is taken to be long, so
that a long page is laid out once.

### The terminal's pixel mode keeps rows

The terminal takes moved frames as the window does and cuts the picture into one
image for each row of cells. A row found in the last frame is that image again:
kitty places it without its pixels, sixel and iTerm2 need not encode it, and do
not write it where it stays. No scroll region is used to move sixel or iTerm2
pixels: what a region does to images differs between terminals and cannot be
asked. So a scroll still writes every row that moved there. Each sixel row has a
palette of its own, which can show as seams in photographs.

## Consequences

- A scroll of a page with a small fixed header costs the strip and the header.
  A page with a fixed background over most of the view is painted whole on every
  step.
- Pixels at scroll 0 are what they were, except that a fixed background is now
  positioned in the viewport and that a sticky box already stuck at scroll 0
  respects its containing block, its margins and both insets.
- In text mode, a view of a page with fixed or sticky boxes draws them after
  everything else, whatever their `z-index`, and a fixed background scrolls with
  its box. A whole-page rendering (`--dump`) is unchanged.
- Not done: sticky inside an `overflow: scroll` or `hidden` box (there is no
  inner scrolling, so it stays at its offset for position 0), sticky inline
  boxes, a fixed background under a transform or with `background-clip: text`
  (drawn as `scroll`), and collapsed borders of sticky cells (they stay with
  the table).
