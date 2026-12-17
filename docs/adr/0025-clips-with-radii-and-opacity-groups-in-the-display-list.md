# 0025. Clips with radii and opacity groups stay semantic in the display list

- Status: Accepted
- Date: 2026-12-17

## Context

Step 6d-2c draws what `overflow` does to a box with a `border-radius` (children are cut by the rounded padding box) and group `opacity` (an element and everything painted in its stacking context are blended as one picture). The display list is read by consumers other than the raster backend ([ADR 0006](0006-renderer-display-list-and-output-backends.md)): a PDF writer will map a rounded clip to a clipping path and an opacity group to a transparency group with a constant alpha (`ca`). The rules of [ADR 0023](0023-semantic-borders-radii-and-outlines-in-the-display-list.md) and [ADR 0024](0024-gradients-shadows-and-text-clips-in-the-display-list.md) apply: say what is drawn, not how pixels get there.

## Decision

1. A clip with rounded corners is a `PushClip` with `radii` (used radii, the same `Radii` as `FillRect`; `None` is a square clip). A rounded clip is a rounded rectangle for backends that can say so, and square clips keep the list they had. A new command would have made every consumer handle two kinds of clip stacks, and a clip that is not a rectangle at all (`clip-path`) can still be a third command later.
2. A group is a `PushGroup(opacity)` and `PopGroup` pair around the commands of one stacking context, nested like clips. Its alpha multiplies those of the groups around it. A group has no bounds in the list: a layer needs them, but they follow from the commands inside, which the raster backend measures in one pass, and a PDF writer does not need them.
3. The painter emits a group for every stacking context with `0 < opacity < 1`, whether or not its commands can overlap. Deciding that is the backend's business (a backend that fades each colour is as right as one that makes a layer), so the same list serves both. The raster backend draws a group that cannot overlap itself (one simple command, or text and lines in one colour) by multiplying the alpha into the colours, with the same pixels as a layer, and a chain of groups with nothing else between them as one group with the product.
4. `opacity: 0` is not a group: the element is laid out and not painted, as before (css step 11d).
5. The raster backend draws a rounded clip by drawing as for a square one and putting back, when the clip ends, the pixels the curve leaves out (mixed in proportion to the coverage where it cuts a pixel). Only the corners cost anything however much is drawn inside, and nested clips close in order.
6. A layer is as large as the group's bounds, the clip and the buffer allow, and all layers alive at once are held to `LAYER_BUDGET` pixels. A group that would exceed it is drawn with its alpha in each command's colour, which is exact unless commands overlap, and images, gradients and paths are drawn unfaded there: the price of a page with thousands of nested groups is paid in accuracy, never in memory.
7. `TextBackend` paints from the box tree and keeps its rule: opacity 0 hides, other values draw as is, and clips are square.
8. Transforms are not part of this decision: they will be a `PushTransform(Transform)` and `PopTransform` pair on the same pattern, with commands inside in the element's untransformed coordinates. Until they are drawn, `transform` keeps creating a stacking context and a containing block and moves nothing.

## Consequences

- Four new command shapes (`PushGroup`, `PopGroup`, and a field on `PushClip`). A consumer of the display list must handle the two group commands; one that ignores `radii` draws a square clip, and one that ignores groups draws the group's commands opaque.
- The backend measures a bound of every command (text by its longest possible line), so a layer can be larger than its content but never smaller.
- Past `LAYER_BUDGET` pixels of open layers, nested groups with overlapping content are only approximately right.
