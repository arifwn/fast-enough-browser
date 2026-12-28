"""The runner's ``$262.detachArrayBuffer``."""

from __future__ import annotations

import pytest

from fastenough import js
from fastenough.js.test262 import _install_host, parse_test


def evaluate(source):
    agent = js.get_engine("python").create_agent()
    realm = agent.create_realm()
    _install_host(agent, realm, [])
    return realm.evaluate_script(source)


def test_detaches_an_array_buffer():
    script = """
    const buffer = new ArrayBuffer(4);
    const array = new Uint8Array(buffer);
    const result = $262.detachArrayBuffer(buffer);
    [result, buffer.detached, array.length].join()
    """
    assert evaluate(script) == ",true,0"


def test_detaches_the_buffer_of_another_realm():
    script = """
    const other = $262.createRealm().global;
    const buffer = new other.ArrayBuffer(1);
    $262.detachArrayBuffer(buffer);
    buffer.byteLength
    """
    assert evaluate(script) == 0.0


@pytest.mark.parametrize("argument", ["", "1", "{}", "new Uint8Array(1)"])
def test_refuses_what_is_no_array_buffer(argument):
    with pytest.raises(js.ThrownError, match="not an ArrayBuffer") as caught:
        evaluate(f"$262.detachArrayBuffer({argument})")
    assert caught.value.name == "TypeError"


def test_a_test_that_includes_the_harness_file_is_run(tmp_path):
    path = tmp_path / "a.js"
    path.write_text("/*---\nincludes: [detachArrayBuffer.js]\n---*/\n")
    assert parse_test(path, "test/a.js").skip_reason() is None
