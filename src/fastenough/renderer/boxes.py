"""Box tree generation (step 1a).

Planned: walks the element tree with computed styles and builds boxes per
CSS Display 3 and CSS 2.2 chapter 9: block containers, inline boxes, text
runs, anonymous block boxes around inline content that sits beside blocks,
nothing for ``display: none``, children only for ``display: contents``,
``::before``/``::after`` generated text and ``::marker`` boxes for list
items. ``<br>`` is a forced line break. Display types without a layout yet
(tables, flex, grid, inline-block, ruby) are treated as ``block`` (or
inline for the ``inline-*`` values) until their roadmap step.

The traversal is iterative, so very deep documents do not exhaust the
Python stack.
"""
