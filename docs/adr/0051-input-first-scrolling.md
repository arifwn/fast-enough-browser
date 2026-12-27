# 0051. Input first scrolling

- Status: Accepted
- Date: 2026-12-27

## Context

[ADR 0045](0045-scrolling.md) and
[ADR 0050](0050-fixed-and-sticky-while-scrolling.md) made a scrolled frame
cheap, but the window still showed a scroll only when the engine's frame for it
came back. When the engine was busy (a long page, system fonts, scale 2, an
image arriving and costing a layout, an animation step), the page stopped
following the wheel. The terminal was worse: its loop waited for every engine
call. Browsers move the pixels they have the moment the user scrolls, and draw
the rest later.

## Decision

### The shell shows the scroll, the engine follows

A shell keeps two positions: the one the user asked for, moved by every input
at once and clamped to the page's size as last known, and that of the frame it
holds. On input it composes the held frame moved by their difference, fills
what the frame does not cover with the page's canvas colour, and commits at
the next frame callback. It never waits for the engine, and several inputs
between two commits add up.

The engine is asked for the asked position (absolute, not a delta, so that a
render cut short is neither lost nor applied twice). When a frame arrives, what
the user scrolled since the render was posted is kept on top of the position
the frame shows, which also takes the engine's clamping and its own moves
(find, a fragment, history).

A position is only sent when the user scrolled, so find and fragments keep
their own. Before an input that depends on the position (a press, a key, a
command that leaves the page), the shell sends the position it shows.

### What the frame says

A pixel frame now has, besides the page's size it already had:

- `canvas`: the colour behind everything (the root's or body's background over
  white; `rgb(18,18,18)` under a dark root),
- `fixed`: `[x, y, width, height, axes]` in device pixels for each box that
  stays in the view as the page scrolls on (from the anchors of ADR 0050;
  `axes` 1 sideways, 2 up and down, 3 both). Found by probing the anchor a few
  device pixels on, so a sticky box that is not stuck yet moves with the page.

The window keeps those rectangles where they are while it moves the held
pixels, and blanks the place where the move took them.

What is wrong in this until the engine's frame comes:

- a sticky box that should start or stop sticking is where the held frame had
  it,
- a box that covers more than half the frame, a box with unknown bounds (a
  transform) and a fixed background are moved with the page,
- what a fixed box hid (under a fixed header) is blank canvas colour, and a
  translucent fixed box carries what was under it,
- only the first 32 boxes are named.

### Frames reach past the view

So that the canvas colour is rare, `frame_pixels(margins=[above, below,
sides])` draws more than the view: half a view's height above and below on
average, three quarters of it on the side the user last scrolled to (so the
frame is twice the view high), and likewise sideways on a page wider than the
view. The frame says where the view lies in it (`view`), layout, media queries
and `vh` still see the view alone, and what stays in the view is placed for the
view's position.

A frame painted whole (a new page, a jump past the margins, a changed
selection) is the view alone, so that the first paint costs what it did. Once
nothing has happened for 80 ms the shell asks for the same frame with
`extend`, in two steps; the engine grows it (`from`, its old size), painting
only the new parts, and the next scrolls move it as before. A scroll within
the margins needs no paint at all.

Cost (system fonts): a 1100x700 view at scale 1 holds 2.9 MiB and grows to
5.9 MiB; 2560x1440 (scale 2) holds 14 MiB and grows to 28 MiB, held by the
engine and by the shell. Growing costs about as much as a scroll of half a
view: 0.15 s on a simple long page, 0.5 to 0.7 s on a long Wikipedia article.
A scroll that comes meanwhile is shown at once, and it, a click, a key or a
command cuts the extension short at its next paint report: the engine drops
the new buffer and keeps the frame it had, under the same id, so the next
scroll still moves it.

### A click on a part not drawn yet does nothing

Hovering and clicking go by the frame shown. A press on the canvas-coloured
block (not on a fixed box) is dropped, and hovering it shows no link: there is
nothing there yet that the user could have aimed at. Keys that only scroll
(arrows, Page Up/Down, Space, Home, End) scroll at once when no element of the
page has the keys; with a focused element they go to the engine first, as
before.

### Slow renders are cut short, carefully

A render that has run for 30 ms and whose place is by now entirely out of view
is stopped, but only while it paints (a layout would be thrown away with it)
and never two in a row, so that frames keep coming while the user keeps
scrolling. This is narrower than stopping every render on every new input:
at 120 Hz that would leave no render ever finishing.

### The terminal

The terminal does not get a new protocol, it moves the rows of the last frame
(cells, or one picture per row in pixel mode), leaves the rows it does not
have in the canvas colour, and moves the scroll bar. Engine calls block, so
the frame for a scroll, and only that, is made on a thread of its own: it
scrolls the page and asks for the frame. The loop waits 30 ms for it, so that
a quick page is drawn once, and then draws the moved frame and goes on reading
the terminal. Every other engine call first waits for that thread (still
reading Stop keys), so the engine is never called from two threads; Escape,
Ctrl+C, quit and closing the tab stop it. News from a navigator (a resource
that arrived) waits for it too, without holding the loop. The same thread is
used with and without the sandbox.

Every other engine call still blocks the terminal's loop, as before: a first
render, a relayout, typing, find.

### Not done

See `docs/modules/ui.md`.

## Consequences

- A scroll shows within a frame's compose time, however busy the engine is.
- Blank canvas-coloured parts are visible when the engine falls behind.
