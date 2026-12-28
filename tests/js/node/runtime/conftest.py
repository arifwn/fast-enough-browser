from __future__ import annotations

import io

import pytest

from fastenough.js.node.runtime import Runtime


class Node:
    """A runtime with its own streams."""

    def __init__(self, **options):
        self.out = io.StringIO()
        self.err = io.StringIO()
        options.setdefault("env", {})
        self.runtime = Runtime(stdout=self.out, stderr=self.err, **options)
        self.runtime.realm.global_object.set(
            "require", self.runtime._internal.get("requireBuiltin")
        )

    def run(self, code, url="[eval]"):
        value = self.runtime.run_script(code, url=url)
        self.runtime.run_loop()
        return value


@pytest.fixture
def node():
    return Node


@pytest.fixture(scope="module")
def shared_node():
    return Node()
