"""Trees of files for the module tests."""

import os

import pytest

from fastenough.js.node import Runtime


def write_tree(root, tree):
    """Write ``{path: text | bytes | {"symlink": target}}`` under ``root``."""
    for name, content in tree.items():
        full = os.path.join(root, name)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        if isinstance(content, dict):
            os.symlink(content["symlink"], full)
        elif isinstance(content, bytes):
            with open(full, "wb") as file:
                file.write(content)
        else:
            with open(full, "w", encoding="utf-8") as file:
                file.write(content)


@pytest.fixture
def make_tree(tmp_path):
    """Write a tree under ``tmp_path``; returns its real path."""

    def make(tree):
        root = os.path.realpath(tmp_path)
        write_tree(root, tree)
        return root

    return make


class Program:
    """A runtime over a tree, with a ``print`` that collects lines."""

    def __init__(self, root):
        self.root = root
        self.lines = []
        self.runtime = Runtime(cwd=root)
        realm = self.runtime.realm
        # Arguments as JS strings, joined as the expected outputs were.
        make = realm.evaluate_script(
            "(write) => { globalThis.print = (...a) => write(a.join(' ')); }"
        )

        def write(text):
            self.lines.extend(text.split("\n"))

        realm.call(make, None, realm.host_function(write, "write", 1))

    def main(self, path="main.js"):
        self.runtime.run_main(path)
        self.runtime.run_loop()
        return self.lines

    def evaluate(self, source):
        return self.runtime.run_script(source, url="[eval]")


@pytest.fixture
def program(make_tree):
    def make(tree):
        return Program(make_tree(tree))

    return make
