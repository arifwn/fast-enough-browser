"""Display list command types (step 1b, ADR 0006).

Planned: a flat, backend-independent list of immutable drawing commands:
fill rectangle, border, text run (with enough font information for a PDF
writer to embed the font), image, and push/pop clip and transform. Display
lists are compared in tests instead of pixels.
"""
