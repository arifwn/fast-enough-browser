"""Run test262 on a JavaScript engine of ``js.api``.

Usage: ``python tools/js_test262.py TEST262 [PATH ...] [--engine NAME]
[-j N] [--update]``. ``TEST262`` is a checkout made by
``tools/fetch_test262.py``; the expected failures are
``tests/js/conformance/test262_expected_failures.txt`` (run from the
repository root). See ``fastenough.js.test262``.
"""

from __future__ import annotations

import sys

from fastenough.js.test262.run import main

if __name__ == "__main__":
    sys.exit(main())
