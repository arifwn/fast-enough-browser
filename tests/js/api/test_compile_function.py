"""``Realm.compile_function``: a function body parsed by itself."""

from __future__ import annotations

import pytest

import fastenough.js.api as js


@pytest.fixture
def realm():
    return js.get_engine("python").create_agent().create_realm()


def call(realm, body, *args, parameters=()):
    return realm.call(realm.compile_function(parameters, body), None, *args)


@pytest.mark.parametrize(
    "body",
    [
        "});",
        "}",
        "const x = 1; }); (function () {",
        "return 1 }; { ",
        "/*",
        "return 1 --> 0",
    ],
)
def test_the_body_cannot_close_the_function(realm, body):
    with pytest.raises(js.ThrownError) as thrown:
        realm.compile_function([], body)
    assert thrown.value.name == "SyntaxError"


@pytest.mark.parametrize(
    "body",
    ["return 1 // c", "<!-- c\nreturn 1", "--> c\nreturn 1", "return 1\n--> c"],
)
def test_comments(realm, body):
    assert call(realm, body) == 1


def test_return_and_parameters(realm):
    assert call(realm, "return a + b", 2, 3, parameters=("a", "b")) == 5
    assert call(realm, "return 7") == 7
    length = realm.compile_function(["a", "b"], "").get("length")
    assert length == 2


def test_sloppy_unless_it_says_strict(realm):
    assert call(realm, "return this === globalThis") is True
    assert call(realm, '"use strict"; return this === undefined') is True
    with pytest.raises(js.ThrownError):
        realm.compile_function([], '"use strict"; with ({}) {}')
    with pytest.raises(js.ThrownError):
        realm.compile_function(["eval"], '"use strict"')
    with pytest.raises(js.ThrownError):
        realm.compile_function(["a", "a"], '"use strict"')
    realm.compile_function(["a", "a"], "")


@pytest.mark.parametrize("name", ["eval", "yield", "let", "await", "static"])
def test_contextual_parameter_names(realm, name):
    assert call(realm, f"return {name}", 4, parameters=(name,)) == 4


@pytest.mark.parametrize(
    "name", ["if", "class", "a b", "a=1", "...a", "{a}", "a,b", "a)", " a", ""]
)
def test_bad_parameter_names(realm, name):
    with pytest.raises(js.ThrownError) as thrown:
        realm.compile_function([name], "")
    assert thrown.value.name == "SyntaxError"


def test_a_parameter_cannot_be_redeclared(realm):
    with pytest.raises(js.ThrownError):
        realm.compile_function(["a"], "let a")


@pytest.mark.parametrize("body", ["return this.#x", "super.x", "import.meta"])
def test_early_errors(realm, body):
    with pytest.raises(js.ThrownError):
        realm.compile_function([], body)


@pytest.mark.parametrize(
    ("body", "line", "column"),
    [
        ("foo bar", 1, 5),
        ("\n\n  foo bar", 3, 7),
    ],
)
def test_syntax_error_position(realm, body, line, column):
    with pytest.raises(js.ThrownError) as thrown:
        realm.compile_function([], body, url="/m.js")
    frame = thrown.value.frames[0]
    assert (frame.url, frame.line, frame.column) == ("/m.js", line, column)


@pytest.mark.parametrize(
    ("body", "line", "column"),
    [
        ('throw new Error("a")', 1, 7),
        ('"use strict"\n  throw new Error("a")', 2, 9),
        ('\n\n  throw new Error("a")', 3, 9),
    ],
)
def test_error_stack_position(realm, body, line, column):
    function = realm.compile_function([], body, url="/m.js")
    catch = realm.evaluate_script("(f) => { try { f() } catch (e) { return e.stack } }")
    stack = realm.call(catch, None, function)
    assert f"/m.js:{line}:{column}" in stack.splitlines()[1]
    with pytest.raises(js.ThrownError) as thrown:
        realm.call(function)
    frame = thrown.value.frames[0]
    assert (frame.url, frame.line) == ("/m.js", line)


def test_to_string(realm):
    function = realm.compile_function(["a", "b"], "return 1 // c")
    text = realm.call(realm.evaluate_script("(f) => String(f)"), None, function)
    assert text == "function (a, b) {\nreturn 1 // c\n}"


def test_it_is_not_called_and_sees_only_the_global_scope(realm):
    realm.evaluate_script("var seen = 0; const top = 5")
    function = realm.compile_function([], "seen++; return top")
    assert realm.global_object.get("seen") == 0
    assert realm.call(function) == 5
    assert function.construct().get("constructor") == function


def test_lone_surrogates(realm):
    assert call(realm, "return '\ud800' + a", "\udc00", parameters=("a",)) == (
        "\U00010000"
    )
