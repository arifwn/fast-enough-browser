"""Architecture checks from docs/adr/0002 (stdlib only) and 0003 (dependency direction)."""

import ast
import subprocess
import sys
from importlib.resources import files

import pytest

# Core modules that must import nothing outside the standard library and fastenough.
CORE_MODULES = [
    "fastenough",
    "fastenough.css",
    "fastenough.css.selectors",
    "fastenough.dom",
    # Not core, but importing them must not pull in a toolkit: shells load lazily.
    "fastenough.ui",
    "fastenough.browser",
]

# Allowed fastenough imports per module (ADR 0003, ADR 0008). Only modules with
# code are listed. `ui` may import anything, so it is not listed.
ALLOWED_IMPORTS = {
    "css": set(),
    "dom": {"css"},
    "browser": {"ui"},
}


@pytest.mark.parametrize("module", CORE_MODULES)
def test_core_module_imports_only_stdlib(module):
    code = (
        "import sys\n"
        "before = set(sys.modules)\n"
        f"import {module}\n"
        "print('\\n'.join(sorted(set(sys.modules) - before)))\n"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True
    )
    loaded = {name.partition(".")[0] for name in result.stdout.split()}

    third_party = sorted(loaded - set(sys.stdlib_module_names) - {"fastenough"})
    assert third_party == []


def _fastenough_imports(path):
    """Top-level fastenough subpackages imported by a source file."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        else:
            continue
        for name in names:
            parts = name.split(".")
            if parts[0] == "fastenough" and len(parts) > 1:
                found.add(parts[1])
    return found


@pytest.mark.parametrize("package", sorted(ALLOWED_IMPORTS))
def test_dependency_direction(package):
    root = files("fastenough") / package
    for path in sorted(root.rglob("*.py")):
        disallowed = _fastenough_imports(path) - ALLOWED_IMPORTS[package] - {package}
        assert not disallowed, f"{path} imports fastenough.{disallowed}"
