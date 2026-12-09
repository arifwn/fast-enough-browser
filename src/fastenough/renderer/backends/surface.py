"""The ``Surface`` protocol (step 1b and later, ADR 0006).

Planned: the drawing interface ``ui`` shells implement with their toolkit
(fill rectangle, draw text, draw image, clip), plus text measurement so a
shell can supply native font metrics, and the adapter that replays a
display list onto a surface.
"""
