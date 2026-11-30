"""Named character references for the HTML tokenizer.

The table is the standard library's ``html.entities.html5`` dictionary, which is
generated from the WHATWG ``entities.json`` and therefore is the same data we
would otherwise ship ourselves. It includes the 106 legacy names that are valid
without a trailing semicolon.
"""

from html.entities import html5 as NAMED_CHARACTER_REFERENCES

__all__ = ["MAX_NAMED_REFERENCE_LENGTH", "NAMED_CHARACTER_REFERENCES"]

MAX_NAMED_REFERENCE_LENGTH = max(len(name) for name in NAMED_CHARACTER_REFERENCES)
