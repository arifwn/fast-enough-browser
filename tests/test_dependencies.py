"""Architecture checks from docs/adr/0002 (stdlib only) and 0003 (dependency direction)."""

import ast
import importlib.util
import subprocess
import sys
import sysconfig
from importlib.resources import files
from pathlib import Path

import pytest

# Core modules that must import nothing outside the standard library and fastenough.
CORE_MODULES = [
    "fastenough",
    "fastenough.css",
    "fastenough.css._states",
    "fastenough.css.document",
    "fastenough.css.parser",
    "fastenough.css.protocols",
    "fastenough.css.selectors",
    "fastenough.css.tokenizer",
    "fastenough.dom",
    "fastenough.js",
    "fastenough.js.api",
    "fastenough.js.python",
    "fastenough.js.python.parser",
    "fastenough.js.python.regexp",
    "fastenough.net",
    "fastenough.renderer",
    "fastenough.sandbox",
    "fastenough.utils",
    "fastenough.utils.data_url",
    "fastenough.utils.encoding",
    "fastenough.utils.fontfiles",
    "fastenough.utils.microsyntax",
    "fastenough.utils.progress",
    "fastenough.utils.resource",
    "fastenough.utils.url",
    # Not core, but importing them must not pull in a toolkit: shells load lazily.
    "fastenough.ui",
    "fastenough.ui.term.capabilities",
    "fastenough.ui.term.demo",
    "fastenough.ui.term.input_windows",
    "fastenough.ui.wayland",
    "fastenough.ui.wayland.demo",
    "fastenough.browser",
]

# Allowed fastenough imports per module (ADR 0003, ADR 0008). Only modules with
# code are listed. `ui` may import anything, so it is not listed.
ALLOWED_IMPORTS = {
    "utils": set(),
    "css": {"utils"},
    "dom": {"css", "utils"},
    "js": {"utils"},
    "net": {"utils"},
    "renderer": {"css", "dom", "utils"},
    "sandbox": {"css", "dom", "driver", "js", "renderer", "utils", "webapi"},
    "browser": {"ui"},
}

# `js` subpackages, by full module name (ADR 0040): `js.api` sees only `utils`,
# engines see `js.api`, and nothing but `js/__main__.py` imports `js.node`.
JS_IMPORTS = {
    "api": {"fastenough.utils", "fastenough.js.api"},
    "python": {"fastenough.utils", "fastenough.js.api", "fastenough.js.python"},
    "node": {
        "fastenough.utils",
        "fastenough.js.api",
        "fastenough.js.node",
        "fastenough.net",
    },
    "test262": {"fastenough.utils", "fastenough.js.api", "fastenough.js.test262"},
}

# `driver` has two halves in two processes (ADR 0043), each with its own list.
DRIVER_IMPORTS = {
    "__init__.py": set(),
    "_describe.py": {"css", "dom", "renderer", "utils"},
    "_selection.py": {"dom", "renderer"},
    "downloads.py": {"net", "utils"},
    "navigator.py": {"net", "utils"},
    "page.py": {"css", "dom", "renderer", "utils"},
    "pages.py": set(),
    "save.py": {"utils"},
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

    third_party = sorted(
        name
        for name in loaded - set(sys.stdlib_module_names) - {"fastenough"}
        if not _in_stdlib_dir(name)
    )
    assert third_party == []


def _in_stdlib_dir(name):
    """Whether module ``name`` is a file in the standard library directory.

    ``sys.stdlib_module_names`` omits some private helpers, such as
    ``_missing_stdlib_info`` (imported by ``traceback``).
    """
    spec = importlib.util.find_spec(name)
    if spec is None or spec.origin is None:
        return False
    stdlib = {Path(sysconfig.get_path(key)) for key in ("stdlib", "platstdlib")}
    return Path(spec.origin).parent in stdlib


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


def _fastenough_module_imports(path, package):
    """Full names of the fastenough modules a source file imports.

    Relative imports are resolved against ``package``, the file's own package.
    """
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.split(".")[: len(package.split(".")) - node.level + 1]
                names = [".".join(base + ([node.module] if node.module else []))]
            else:
                names = [node.module] if node.module else []
        else:
            continue
        found.update(name for name in names if name.startswith("fastenough."))
    return found


def _within(name, allowed):
    return any(name == root or name.startswith(root + ".") for root in allowed)


@pytest.mark.parametrize("sub", sorted(JS_IMPORTS))
def test_js_dependency_direction(sub):
    root = files("fastenough") / "js" / sub
    if not root.is_dir():
        pytest.skip(f"fastenough.js.{sub} does not exist yet")
    base = Path(str(files("fastenough")))
    for path in sorted(Path(str(root)).rglob("*.py")):
        parts = path.relative_to(base).with_suffix("").parts
        package = ".".join(("fastenough", *parts[:-1]))
        disallowed = {
            name
            for name in _fastenough_module_imports(path, package)
            if not _within(name, JS_IMPORTS[sub])
        }
        assert not disallowed, f"{path} imports {sorted(disallowed)}"


def test_importing_js_loads_no_node_runtime():
    code = (
        "import sys\n"
        "import fastenough.js\n"
        "print('\\n'.join(n for n in sys.modules if n.startswith('fastenough.')))\n"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True
    )
    assert not [n for n in result.stdout.split() if n.startswith("fastenough.js.node")]


@pytest.mark.parametrize("package", sorted(ALLOWED_IMPORTS))
def test_dependency_direction(package):
    root = files("fastenough") / package
    for path in sorted(root.rglob("*.py")):
        disallowed = _fastenough_imports(path) - ALLOWED_IMPORTS[package] - {package}
        assert not disallowed, f"{path} imports fastenough.{disallowed}"


def test_importing_sandbox_loads_no_engine_module():
    code = (
        "import sys\n"
        "import fastenough.sandbox\n"
        "print('\\n'.join(sorted(n for n in sys.modules if n.startswith('fastenough.'))))\n"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True
    )
    loaded = {
        name.split(".")[1] for name in result.stdout.split() if len(name.split(".")) > 1
    }
    forbidden = loaded & {
        "browser",
        "css",
        "dom",
        "driver",
        "js",
        "net",
        "renderer",
        "ui",
        "webapi",
    }
    assert forbidden == set()


def test_sandbox_lock_half_imports_only_utils():
    root = files("fastenough") / "sandbox"
    for path in sorted(root.rglob("*.py")):
        if path.name in ("_prepare.py", "engine.py"):
            continue
        disallowed = _fastenough_imports(path) - {"utils", "sandbox"}
        assert not disallowed, f"{path} imports fastenough.{disallowed}"


def test_driver_halves():
    root = files("fastenough") / "driver"
    paths = sorted(root.rglob("*.py"))
    assert [path.name for path in paths] == sorted(DRIVER_IMPORTS)
    for path in paths:
        disallowed = _fastenough_imports(path) - DRIVER_IMPORTS[path.name] - {"driver"}
        assert not disallowed, f"{path} imports fastenough.{disallowed}"


def test_ui_and_browser_load_no_engine():
    code = (
        "import sys, fastenough.browser, fastenough.ui,"
        " fastenough.ui.wayland, fastenough.ui.wayland.demo,"
        " fastenough.ui.shells.wayland\n"
        "print([m for m in sys.modules if m.split('.')[:2] in"
        " (['fastenough', 'dom'], ['fastenough', 'css'],"
        " ['fastenough', 'driver'], ['fastenough', 'net'],"
        " ['fastenough', 'renderer'])])"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True
    )
    assert done.stdout.strip() == "[]"


def test_the_window_browser_loads_no_engine():
    code = (
        "import sys, fastenough.ui.shells.wayland, fastenough.ui.wayland.browser,"
        " fastenough.ui.dump\n"
        "parts = [m.split('.') for m in sys.modules if m.startswith('fastenough.')]\n"
        "print(sorted('.'.join(p) for p in parts if p[1] in ('css', 'dom')"
        " or p[1] == 'renderer' and len(p) > 2 and p[2] in"
        " ('layout', 'boxes', 'page', 'paint')"
        " or p[1:] == ['driver', 'page']))"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True
    )
    assert done.stdout.strip() == "[]"


def test_the_client_and_its_font_index_load_no_engine_module(tmp_path):
    code = (
        "import sys\n"
        "from fastenough.sandbox import EngineProcess, SandboxPages\n"
        f"SandboxPages(fonts=[{str(tmp_path)!r}]).close()\n"
        "print([m for m in sys.modules if m.split('.')[:2] in"
        " (['fastenough', 'dom'], ['fastenough', 'css'],"
        " ['fastenough', 'renderer'], ['fastenough', 'driver'])])"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True
    )
    assert done.stdout.strip() == "[]"


@pytest.mark.parametrize(
    "module",
    [
        "fastenough.renderer.cellwidth",
        "fastenough.renderer.colors",
        "fastenough.renderer.terminal_safe",
        "fastenough.renderer.grid",
        "fastenough.renderer.backends.cellart",
        "fastenough.renderer.terminal",
        "fastenough.renderer.images.png",
        "fastenough.ui.term",
        "fastenough.ui.term.capabilities",
        "fastenough.ui.term.widgets",
        "fastenough.ui.dump",
    ],
)
def test_terminal_output_loads_no_engine(module):
    """ADR 0043: the browser process writes to the terminal without the engine."""
    code = (
        f"import sys, {module}\n"
        "parts = [m.split('.') for m in sys.modules if m.startswith('fastenough.')]\n"
        "print(sorted('.'.join(p) for p in parts if p[1] in ('css', 'dom')"
        " or p[1] == 'renderer' and len(p) > 2 and p[2] in"
        " ('layout', 'boxes', 'page', 'paint')))"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True
    )
    assert done.stdout.strip() == "[]"


def test_renderer_engine_names_load_together():
    """A process that locks itself must have everything after one engine name."""
    code = (
        "import sys, fastenough.renderer as r\n"
        "r.TextGrid\n"
        "assert 'fastenough.renderer.page' not in sys.modules\n"
        "r.Page\n"
        "assert {'fastenough.renderer.page', 'fastenough.renderer.backends.raster',"
        " 'fastenough.renderer.images.webp'} <= set(sys.modules)\n"
        "assert all(hasattr(r, name) for name in r.__all__)\n"
        "assert r.layout.block\n"
        "assert not hasattr(r, 'nothing')\n"
    )
    subprocess.run([sys.executable, "-I", "-c", code], check=True)
