"""The js.node runtime skeleton: built-ins, bindings, errors, exit."""

import errno
from importlib.resources import files

import pytest

import fastenough.js.api as js
from fastenough.js.node import ProcessExit, Runtime
from fastenough.js.node.errors import system_error


@pytest.fixture
def runtime():
    return Runtime()


def test_builtins_ship_as_package_data():
    lib = files("fastenough.js.node") / "lib"
    assert (lib / "internal" / "bootstrap.js").is_file()
    assert (lib / "internal" / "errors.js").is_file()


def test_internal_errors_have_node_shapes(runtime):
    errors = runtime.require_builtin("internal/errors")
    error = (
        errors.get("codes").get("ERR_INVALID_ARG_TYPE").construct("path", "string", 1.0)
    )
    realm = runtime.realm
    check = realm.evaluate_script(
        "(e) => [e instanceof TypeError, e.name, e.constructor.name, "
        "Object.keys(e).join(), String(e)].join('|')"
    )
    assert realm.call(check, None, error) == (
        'true|TypeError|TypeError|code|TypeError [ERR_INVALID_ARG_TYPE]: The "path" '
        "argument must be of type string. Received type number (1)"
    )


def test_a_builtin_is_loaded_once(runtime):
    first = runtime.require_builtin("internal/errors")
    same = runtime.realm.evaluate_script("(a, b) => a === b")
    assert runtime.realm.call(
        same, None, first, runtime.require_builtin("node:internal/errors")
    )


def test_unknown_and_unwritten_builtins(runtime):
    with pytest.raises(js.ThrownError) as unknown:
        runtime.require_builtin("node:nope")
    assert unknown.value.message == "No such built-in module: node:nope"
    with pytest.raises(js.ThrownError) as missing:
        runtime.require_builtin("dgram")
    assert missing.value.message == "node:dgram is not supported yet by fastenough.js"


def test_compile_function_keeps_line_numbers(runtime):
    wrapper = runtime.compile_function(
        "\n\nthrow new Error(a) // last line is a comment",
        url="/x.js",
        parameters=("a",),
    )
    with pytest.raises(js.ThrownError) as thrown:
        runtime.realm.call(wrapper, None, "m")
    assert (thrown.value.frames[0].url, thrown.value.frames[0].line) == ("/x.js", 3)


def test_process_exit_skips_finally(runtime):
    realm = runtime.realm
    seen = []

    def leave():
        raise ProcessExit(3)

    realm.global_object.set("leave", realm.host_function(leave, "leave"))
    realm.global_object.set("seen", realm.host_function(seen.append, "seen", 1))
    with pytest.raises(ProcessExit) as exit_:
        realm.evaluate_script(
            "try { leave() } catch (e) { seen(1) } finally { seen(2) }"
        )
    assert (exit_.value.code, seen) == (3, [])


def test_system_error(runtime):
    error = system_error(
        runtime, FileNotFoundError(errno.ENOENT, "No such file"), "open", "/nope"
    )
    check = runtime.realm.evaluate_script(
        "(e) => [String(e), Object.keys(e).join(), e.errno].join('|')"
    )
    assert runtime.realm.call(check, None, error) == (
        f"Error: ENOENT: no such file or directory, open '/nope'|errno,code,syscall,path|-{errno.ENOENT}"
    )


def test_unknown_binding(runtime):
    with pytest.raises(js.TypeError):
        runtime.binding("nope")


def test_host_binding(runtime):
    host = runtime.binding("host")
    assert runtime.realm.call(host.get("cwd"), None) == runtime.cwd
    assert host.get("platform") in ("linux", "darwin", "win32")


def test_builtins_load_after_a_program_replaces_map_methods(runtime):
    runtime.realm.evaluate_script(
        "Map.prototype.get = Map.prototype.set = Set.prototype.has = () => { throw 1 }"
    )
    errors = runtime.require_builtin("internal/errors")
    assert errors.get("codes").has("ERR_INVALID_ARG_TYPE")
