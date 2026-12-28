"""Trees of files for the module tests."""

import os

import pytest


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
