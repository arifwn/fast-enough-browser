"""Replaced elements, starting with ``<img>`` (step 1c).

Planned: intrinsic sizes from the decoded image, the ``width``/``height``
attributes and CSS sizes, and the ``alt`` text fallback when the loader
returns nothing or decoding fails. Step 1a renders ``<img>`` as its alt text
in brackets, which this module replaces.
"""
