# 0045. Scrolling: drawing at the page scale and moving the last frame

- Status: Accepted
- Date: 2026-12-26

## Context

A scrolled frame painted the whole view again and sent all its pixels from the
engine process to the shell. On a long page at scale 2 (a HiDPI screen) that
took 2 to 3 seconds: `Page.paint` wrapped every command in a transform, and the
backend cannot map text under a scale, so each run of text was drawn at 1x and
resampled.

## Decision

### The page scale is not a transform

`Page.paint(scale=s)` maps the display list into device pixels
(`backends/_page_scale.py`) and draws it from the whole device pixel
`round(scroll × s)`. Nothing is resampled. CSS transforms keep the rules of
[ADR 0026](0026-transforms-as-matrices-in-the-display-list.md), conjugated by
the scale. At scale 1 no pixel changed.

### A scrolled frame is the last one moved

`PageSession` keeps the pixels of its last frame. When the next one differs only
in the scroll position (same size, scale and overlays, and the page reports no
other change than rectangles), it moves them and paints only the uncovered
strip, plus those rectangles and the animated images whose frame changed. A
jump of the view's width or height or more, and anything that rebuilds the
page, paint everything.

To make that exact, a frame shows the scroll position to the nearest device
pixel. The position itself stays fractional.

This needs no exception for `position: fixed`, `position: sticky` or
`background-attachment: fixed`, because the engine does not implement them
against the scroll position: all of them scroll with the page, as do the
contents of `overflow: scroll` boxes. **Whoever makes any of them stay in the
view has to revisit this**: such boxes must be painted again at their old and
new places, or the frame painted whole.

### The frame says what moved

Every pixel frame has a number, `id`. A caller that holds the pixels of a frame
passes its number as `base`. If that is the last frame drawn and it could be
moved, the answer has

- `moved`: `[dx, dy]` in device pixels, pixel `(x, y)` being the old
  `(x + dx, y + dy)`,
- `rects`: the rectangles, in frame pixels, painted after the move,
- `rgba`: the pixels of those rectangles only, one after the other,
- `damage`: `None` after a move (all of it changed), and the changed rectangles
  when nothing moved.

`utils.frames.apply_moved` applies it. Without `base`, with a `base` that is not
the last frame, with more than 64 rectangles or more than half the frame to
send, the whole frame is sent as before. A caller that drops an answer holds an
old number and so gets a whole frame next; `advance_animations` numbers the
frame again when it patches it, for the same reason. A `moved` answer is checked
by the browser process: the rectangles lie in the frame, the move is smaller
than it, and the bytes are exactly the rectangles'. It is never larger than a
whole frame, so the byte limit of `frame_pixels` stands. A `moved`
answer to a call without `base` ends the engine, so a caller that takes
`rgba` for the whole frame can rely on its size.

Cell frames are unchanged: a scrolled one takes about 2 ms to make.

### Not done

- Moving the pixels of the window's shared memory buffer. The shell keeps the
  page's pixels, moves those, and composes the window from them: the caret,
  menus and scroll bar lie over the page, and an older back buffer would need
  the changes of two frames.
- Damaging only the strip on screen: after a move every page pixel on screen has
  changed, so the whole page area is damaged.

## Consequences

A scroll step of a long page costs a few milliseconds of painting and a strip of
bytes. The page's commands' bounds are computed once for each display list, so
that painting a strip does not look at the whole page's text. Every new command
kind has to be drawn the same whatever part of the frame is painted;
`tests/driver/test_scroll.py` compares moved frames with whole paints byte for
byte.

Fixed and sticky boxes and fixed backgrounds stay in the view since
[ADR 0050](0050-fixed-and-sticky-while-scrolling.md), which says how the moved
frame paints them again.
