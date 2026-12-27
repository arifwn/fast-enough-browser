"""The string length limit."""

import pytest

from fastenough.js.python.runtime import operations
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.strings import MAX_STRING_LENGTH, check_string_length


def test_string_length_limit(realm, run):
    check_string_length(MAX_STRING_LENGTH)
    with pytest.raises(JSThrow) as caught:
        check_string_length(MAX_STRING_LENGTH + 1)
    error = caught.value.value
    assert run(operations.get(error, "name")) == "RangeError"
    assert run(operations.get(error, "message")) == "Invalid string length"
