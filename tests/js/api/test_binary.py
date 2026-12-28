"""The binary data part of ``js.api``, for every installed engine."""

from __future__ import annotations

import pytest

from fastenough import js


@pytest.fixture(params=js.available_engines())
def realm(request):
    return js.get_engine(request.param).create_agent().create_realm()


def set_global(realm, name, value):
    realm.global_object.set(name, value)


def test_a_buffer_holds_a_copy_of_the_bytes(realm):
    data = bytearray(b"abc")
    buffer = realm.create_array_buffer(data)
    data[0] = 0
    set_global(realm, "buffer", buffer)
    assert realm.evaluate_script("new Uint8Array(buffer).join()") == "97,98,99"


@pytest.mark.parametrize("data", [b"ab", bytearray(b"ab"), memoryview(b"a-b")[::2]])
def test_a_buffer_takes_any_bytes_like_object(realm, data):
    assert bytes(realm.buffer_view(realm.create_array_buffer(data))) == b"ab"


def test_an_empty_buffer(realm):
    assert realm.create_array_buffer().get("byteLength") == 0.0


@pytest.mark.parametrize("data", [3, "abc"])
def test_a_buffer_needs_bytes(realm, data):
    with pytest.raises(TypeError):
        realm.create_array_buffer(data)


def test_a_view_shares_the_memory_both_ways(realm):
    buffer = realm.evaluate_script("var b = new ArrayBuffer(3); b")
    view = realm.buffer_view(buffer)
    realm.evaluate_script("new Uint8Array(b)[0] = 7")
    assert view[0] == 7
    view[1] = 8
    assert realm.evaluate_script("new Uint8Array(b)[1]") == 8.0


@pytest.mark.parametrize(
    "source",
    [
        "new Uint8Array(bytes.buffer, 1, 2)",
        "new DataView(bytes.buffer, 1, 2)",
        "new Int16Array(bytes.buffer, 2)",
    ],
)
def test_a_view_of_a_typed_array_or_data_view_covers_its_range(realm, source):
    realm.evaluate_script("var bytes = new Uint8Array([0, 1, 2, 3])")
    view = realm.buffer_view(realm.evaluate_script(source))
    assert view.format == "B"
    assert bytes(view) == (b"\x02\x03" if "Int16" in source else b"\x01\x02")


def test_a_host_makes_a_typed_array_over_its_bytes(realm):
    buffer = realm.create_array_buffer(b"\x01\x02\x03\x04")
    array = realm.global_object.get("Uint8Array").construct(buffer, 1, 2)
    set_global(realm, "array", array)
    assert realm.evaluate_script("array.join()") == "2,3"


def test_a_host_passes_bytes_to_a_subclass_made_in_js(realm):
    cls = realm.evaluate_script("class Buffer extends Uint8Array {}; Buffer")
    made = cls.construct(realm.create_array_buffer(b"hi"))
    set_global(realm, "made", made)
    assert realm.evaluate_script("made instanceof Buffer && made.join()") == "104,105"
    assert bytes(realm.buffer_view(made)) == b"hi"


def test_a_resizable_buffer(realm):
    buffer = realm.create_array_buffer(b"ab", max_byte_length=4)
    view = realm.buffer_view(buffer)
    buffer.get("resize").call(buffer, 4)
    assert bytes(view) == b"ab"
    assert bytes(realm.buffer_view(buffer)) == b"ab\0\0"
    buffer.get("resize").call(buffer, 1)
    # A view taken before writes into what is cut off, which grows back as 0.
    view[1] = 9
    buffer.get("resize").call(buffer, 2)
    assert bytes(realm.buffer_view(buffer)) == b"a\0"


def test_data_longer_than_the_maximum_is_refused(realm):
    with pytest.raises(ValueError, match="max_byte_length"):
        realm.create_array_buffer(b"abc", max_byte_length=2)


def test_the_memory_limit_applies_to_the_host():
    agent = js.get_engine().create_agent(limits=js.Limits(memory=10))
    realm = agent.create_realm()
    with pytest.raises(js.ThrownError) as caught:
        realm.create_array_buffer(bytes(11))
    assert caught.value.name == "RangeError"


def test_detach(realm):
    buffer = realm.create_array_buffer(b"ab")
    view = realm.buffer_view(buffer)
    set_global(realm, "buffer", buffer)
    realm.evaluate_script("var array = new Uint8Array(buffer)")
    assert not realm.is_detached_buffer(buffer)
    realm.detach_array_buffer(buffer)
    realm.detach_array_buffer(buffer)
    assert realm.is_detached_buffer(buffer)
    assert realm.evaluate_script("[buffer.byteLength, array.length].join()") == "0,0"
    # The view handed out keeps the old bytes.
    view[0] = 0
    assert bytes(view) == b"\0b"


@pytest.mark.parametrize("method", ["transfer", "transferToFixedLength"])
def test_a_view_does_not_alias_a_transferred_buffer(realm, method):
    buffer = realm.create_array_buffer(b"ab")
    view = realm.buffer_view(buffer)
    new = buffer.get(method).call(buffer)
    view[0] = 0
    assert realm.is_detached_buffer(buffer)
    assert bytes(realm.buffer_view(new)) == b"ab"


def test_a_view_of_a_detached_buffer_is_refused(realm):
    buffer = realm.evaluate_script("var a = new Uint8Array(2); a.buffer")
    array = realm.evaluate_script("a")
    realm.detach_array_buffer(buffer)
    for value in (buffer, array):
        with pytest.raises(TypeError):
            realm.buffer_view(value)


def test_a_view_of_an_array_out_of_bounds_is_refused(realm):
    array = realm.evaluate_script(
        "const b = new ArrayBuffer(4, {maxByteLength: 4});"
        "const a = new Uint8Array(b, 0, 4); b.resize(2); a"
    )
    with pytest.raises(TypeError):
        realm.buffer_view(array)


@pytest.mark.parametrize(
    "method", ["buffer_view", "detach_array_buffer", "is_detached_buffer"]
)
@pytest.mark.parametrize("source", ["({})", "[1]", "(function () {})"])
def test_other_objects_are_refused(realm, method, source):
    with pytest.raises(TypeError):
        getattr(realm, method)(realm.evaluate_script(source))


@pytest.mark.parametrize("method", ["buffer_view", "detach_array_buffer"])
def test_values_that_are_no_objects_of_this_agent_are_refused(realm, method):
    other = js.get_engine().create_agent().create_realm()
    for value in (b"ab", None, other.create_array_buffer(b"a")):
        with pytest.raises(TypeError):
            getattr(realm, method)(value)


def test_only_an_array_buffer_is_detached(realm):
    with pytest.raises(TypeError):
        realm.detach_array_buffer(realm.evaluate_script("new Uint8Array(1)"))
