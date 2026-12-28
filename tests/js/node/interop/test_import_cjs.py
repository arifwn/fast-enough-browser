"""``import`` of CommonJS files. The programs and what Node prints for them are
in ``tests/data/js-node/interop/make_interop_cases.mjs``.
"""

from __future__ import annotations


def test_like_node(run, importing):
    result = run(importing["files"], importing["main"])
    assert result == (0, importing["stdout"], "")
