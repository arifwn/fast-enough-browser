"""ArrayBuffer (``builtins/array_buffer.py``).

The expected strings are ``String(value)`` (or ``throws Name``) from Node
v26.15.0.
"""

from __future__ import annotations

import pytest

from fastenough import js


def evaluate(source, **limits):
    agent = js.get_engine("python").create_agent(limits=js.Limits(**limits))
    realm = agent.create_realm()
    try:
        return realm.global_object.get("String").call(
            None, realm.evaluate_script(source)
        )
    except js.ThrownError as error:
        return f"throws {error.name}"


BUFFER = [
    ("new ArrayBuffer(8).byteLength", "8"),
    ("new ArrayBuffer().byteLength", "0"),
    ("new ArrayBuffer('3').byteLength", "3"),
    ("new ArrayBuffer(2, {maxByteLength: 4}).resizable", "true"),
    ("new ArrayBuffer(2, {maxByteLength: 4}).maxByteLength", "4"),
    ("new ArrayBuffer(2).maxByteLength", "2"),
    (
        "const b = new ArrayBuffer(2, {maxByteLength: 8}); b.resize(6); [b.byteLength, new Uint8Array(b).join()].join()",
        "6,0,0,0,0,0,0",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.fill(7); b.resize(1); b.resize(4); a.join()",
        "7,0,0,0",
    ),
    (
        "const b = new ArrayBuffer(4); new Uint8Array(b).set([1,2,3,4]); new Uint8Array(b.slice(1, -1)).join()",
        "2,3",
    ),
    ("new ArrayBuffer(4).slice(5).byteLength", "0"),
    (
        "const b = new ArrayBuffer(4); const c = b.transfer(); [b.detached, b.byteLength, c.byteLength, c.detached].join()",
        "true,0,4,false",
    ),
    (
        "const b = new ArrayBuffer(2); new Uint8Array(b).set([1,2]); new Uint8Array(b.transfer(4)).join()",
        "1,2,0,0",
    ),
    (
        "const b = new ArrayBuffer(2, {maxByteLength: 8}); const c = b.transfer(5); [c.resizable, c.maxByteLength, c.byteLength].join()",
        "true,8,5",
    ),
    (
        "const b = new ArrayBuffer(2, {maxByteLength: 8}); const c = b.transferToFixedLength(5); [c.resizable, c.byteLength].join()",
        "false,5",
    ),
    ("Object.prototype.toString.call(new ArrayBuffer(1))", "[object ArrayBuffer]"),
    (
        "class B extends ArrayBuffer {}; const b = new B(4).slice(1); [b instanceof B, b.byteLength].join()",
        "true,3",
    ),
    ("new ArrayBuffer(-1)", "throws RangeError"),
    ("new ArrayBuffer(4, {maxByteLength: 2})", "throws RangeError"),
    ("ArrayBuffer(4)", "throws TypeError"),
    ("const b = new ArrayBuffer(4); b.transfer(); b.slice()", "throws TypeError"),
    ("const b = new ArrayBuffer(4); b.resize(2)", "throws TypeError"),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 5}); b.resize(6)",
        "throws RangeError",
    ),
    ("const b = new ArrayBuffer(4); b.transfer(); b.transfer()", "throws TypeError"),
]


@pytest.mark.parametrize(("source", "expected"), BUFFER)
def test_array_buffer(source, expected):
    assert evaluate(source) == expected


@pytest.mark.parametrize(
    "source",
    [
        "new ArrayBuffer(2 ** 40)",
        "new ArrayBuffer(0, {maxByteLength: 2 ** 40})",
        "new Uint8Array(2 ** 40)",
        "new Float64Array(2 ** 52)",
    ],
)
def test_a_buffer_past_the_limit_is_a_range_error(source):
    assert evaluate(source) == "throws RangeError"


def test_the_memory_limit_bounds_the_buffers_together():
    keep = (
        "const kept = []; for (let i = 0; i < 9; i++) kept.push(new ArrayBuffer(100))"
    )
    assert evaluate(keep, memory=500) == "throws RangeError"


def test_dropped_and_transferred_buffers_give_their_memory_back():
    drop = "for (let i = 0; i < 50; i++) new ArrayBuffer(100).transfer(); 'done'"
    assert evaluate(drop, memory=500) == "done"


@pytest.mark.parametrize("method", ["transfer", "transferToFixedLength"])
def test_a_buffer_of_over_half_the_limit_can_be_transferred(method):
    script = f"new ArrayBuffer(300).{method}().{method}().byteLength"
    assert evaluate(script, memory=500) == "300"


def test_a_transfer_past_the_limit_leaves_the_buffer_counted():
    script = (
        "const a = new ArrayBuffer(300);"
        "try { a.transfer(600) } catch (e) {}"
        "const kept = [a.byteLength];"
        "try { new ArrayBuffer(300) } catch (e) { kept.push(e.name) }"
        "kept.join()"
    )
    assert evaluate(script, memory=500) == "300,RangeError"
