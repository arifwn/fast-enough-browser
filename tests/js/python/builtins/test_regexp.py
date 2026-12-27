import pytest

from fastenough import js


class Script:
    def __init__(self, **limits):
        self.agent = js.get_engine("python").create_agent(limits=js.Limits(**limits))
        self.realm = self.agent.create_realm()

    def __call__(self, path):
        value = self.realm.global_object
        for name in path.split("."):
            value = value.get(name)
        return value

    def function(self, fn, **kwargs):
        return self.realm.host_function(fn, **kwargs)

    def object(self, **properties):
        made = self("Object.create").call(None, self("Object.prototype"))
        for key, value in properties.items():
            made.set(key, value)
        return made

    def array(self, *items):
        return self("Array.of").call(None, *items)

    def items(self, array):
        return [array.get(i) for i in range(int(array.get("length")))]

    def regexp(self, pattern, flags=""):
        return self("RegExp").construct(pattern, flags)

    def string(self, name, this, *args):
        """Call ``String.prototype[name]``."""
        return self.string_prototype().get(name).call(this, *args)

    def string_prototype(self):
        return self("Object.getPrototypeOf").call(None, "")

    def symbol(self, obj, name, *args):
        """Call ``obj[Symbol.name](...)``."""
        return obj.get(self("Symbol").get(name)).call(obj, *args)


@pytest.fixture
def s():
    return Script()


# Node 26.15.0 gave the expected values.
REPLACEMENTS = [
    ("a1b22c", "(\\d+)", "g", "[$1]", "a[1]b[22]c"),
    ("abc", "b", "", "$&$`$'$$", "abac$c"),
    ("abc", "(?<x>b)", "", "$<x>$<y>$<", "ab$<c"),
    ("abc", "(b)", "", "$0$1$2$01$10$", "a$0b$2bb0$c"),
    ("aaa", "", "g", "-", "-a-a-a-"),
    ("😀x", "", "gu", "-", "-😀-x-"),
    ("abc", "(?<n>.)", "g", "$<n>$<n>", "aabbcc"),
    ("hello world", "o", "y", "0", "hello world"),
    ("abcabc", "(c)?b", "g", "<$1>", "a<>ca<>c"),
]

SPLITS = [
    ("a1b2c3", "\\d", "", None, ["a", "b", "c", ""]),
    ("a1b2c3", "(\\d)", "", None, ["a", "1", "b", "2", "c", "3", ""]),
    ("abc", "", "", None, ["a", "b", "c"]),
    ("", "a", "", None, [""]),
    ("", "", "", None, []),
    ("aaa", "a*", "", None, ["", ""]),
    ("aaa", "a*?", "", None, ["a", "a", "a"]),
    ("a<B>c</B>", "<(\\/)?([^<>]+)>", "", None, ["a", None, "B", "c", "/", "B", ""]),
    ("a1b2c3", "\\d", "", 2, ["a", "b"]),
    ("😀😀", "", "u", None, ["😀", "😀"]),
]

SOURCES = [
    ("a/b\n\r\u2028[/]\\/", "", "a\\/b\\n\\r\\u2028[/]\\/"),
    ("", "", "(?:)"),
    ("[/]", "", "[/]"),
    ("\\\n", "", "\\n"),
    ("[[a]]/", "v", "[[a]]\\/"),
    ("\\[/", "", "\\[\\/"),
    ("[\\]/]/", "", "[\\]/]\\/"),
]


@pytest.mark.parametrize(
    ("string", "pattern", "flags", "template", "expected"), REPLACEMENTS
)
def test_replace_templates(s, string, pattern, flags, template, expected):
    rx = s.regexp(pattern, flags)
    assert s.string("replace", string, rx, template) == expected


@pytest.mark.parametrize(("string", "pattern", "flags", "limit", "expected"), SPLITS)
def test_split(s, string, pattern, flags, limit, expected):
    args = [s.regexp(pattern, flags)]
    if limit is not None:
        args.append(limit)
    parts = s.items(s.string("split", string, *args))
    assert [None if p is js.Undefined else p for p in parts] == expected


@pytest.mark.parametrize(("pattern", "flags", "expected"), SOURCES)
def test_source(s, pattern, flags, expected):
    assert s.regexp(pattern, flags).get("source") == expected


@pytest.mark.parametrize(
    ("name", "length"),
    [("compile", 2), ("exec", 1), ("test", 1), ("toString", 0)],
)
def test_prototype_methods(s, name, length):
    function = s(f"RegExp.prototype.{name}")
    assert (function.get("name"), function.get("length")) == (name, length)


@pytest.mark.parametrize(
    ("symbol", "length"),
    [("match", 1), ("matchAll", 1), ("replace", 2), ("search", 1), ("split", 2)],
)
def test_symbol_methods(s, symbol, length):
    function = s("RegExp.prototype").get(s("Symbol").get(symbol))
    assert function.get("name") == f"[Symbol.{symbol}]"
    assert function.get("length") == length


@pytest.mark.parametrize(
    ("name", "length"),
    [
        ("match", 1),
        ("matchAll", 1),
        ("replace", 2),
        ("replaceAll", 2),
        ("search", 1),
        ("split", 2),
    ],
)
def test_string_methods(s, name, length):
    function = s.string_prototype().get(name)
    assert (function.get("name"), function.get("length")) == (name, length)
    for this in (None, js.Null):
        with pytest.raises(js.ThrownError, match="TypeError"):
            function.call(this, "a")


def test_constructor(s):
    assert s("RegExp").get("length") == 2
    rx = s.regexp("a+", "gi")
    assert rx.get("source") == "a+"
    assert rx.get("flags") == "gi"
    assert rx.get("lastIndex") == 0.0
    assert s("RegExp.prototype.toString").call(rx) == "/a+/gi"
    assert s("Object.prototype.toString").call(rx) == "[object RegExp]"
    assert s("RegExp").call(None, rx) == rx
    assert s("RegExp").construct(rx) != rx
    assert s("RegExp").construct(rx, "y").get("flags") == "y"
    like = s.object(source="b", flags="m")
    like.set(s("Symbol.match"), True)
    assert s.regexp(like, js.Undefined).get("flags") == "m"
    assert s("RegExp.prototype.toString").call(s("RegExp.prototype")) == "/(?:)/"


@pytest.mark.parametrize(
    ("pattern", "flags"),
    [("(", ""), ("a", "gg"), ("a", "uv"), ("a", "x"), ("[", "u")],
)
def test_syntax_errors(s, pattern, flags):
    with pytest.raises(js.ThrownError, match="SyntaxError"):
        s.regexp(pattern, flags)


@pytest.mark.parametrize(
    ("name", "flag"),
    [
        ("hasIndices", "d"),
        ("global", "g"),
        ("ignoreCase", "i"),
        ("multiline", "m"),
        ("dotAll", "s"),
        ("unicode", "u"),
        ("unicodeSets", "v"),
        ("sticky", "y"),
    ],
)
def test_flag_getters(s, name, flag):
    assert s.regexp("a", flag).get(name) is True
    assert s.regexp("a").get(name) is False
    proto = s("RegExp.prototype")
    assert proto.get(name) is js.Undefined
    getter = s("Object.getOwnPropertyDescriptor").call(None, proto, name).get("get")
    assert getter.get("name") == f"get {name}"
    with pytest.raises(js.ThrownError, match="TypeError"):
        getter.call(s.object())


def test_flags_getter_reads_in_order(s):
    log = []

    def get(target, key, receiver):
        log.append(key)
        return key in ("global", "sticky")

    proxy = s("Proxy").construct(s.object(), s.object(get=s.function(get)))
    getter = (
        s("Object.getOwnPropertyDescriptor")
        .call(None, s("RegExp.prototype"), "flags")
        .get("get")
    )
    assert getter.call(proxy) == "gy"
    assert log == [
        "hasIndices",
        "global",
        "ignoreCase",
        "multiline",
        "dotAll",
        "unicode",
        "unicodeSets",
        "sticky",
    ]


def test_exec(s):
    rx = s.regexp("(a)(x)?", "g")
    found = rx.get("exec").call(rx, "zaa")
    assert s.items(found) == ["a", "a", js.Undefined]
    assert found.get("index") == 1.0
    assert found.get("input") == "zaa"
    assert found.get("groups") is js.Undefined
    assert not found.has("indices")
    assert rx.get("lastIndex") == 2.0
    assert rx.get("exec").call(rx, "zaa").get("index") == 2.0
    assert rx.get("exec").call(rx, "zaa") is js.Null
    assert rx.get("lastIndex") == 0.0


def test_exec_named_groups_and_indices(s):
    rx = s.regexp("(?<first>a)(?<none>b)?(?:(?<n>x)|(?<n>y))", "d")
    found = rx.get("exec").call(rx, "-ay")
    groups = found.get("groups")
    assert groups.keys() == ["first", "none", "n"]
    names = groups.keys()
    assert [groups.get(k) for k in names] == ["a", js.Undefined, "y"]
    assert s("Object.getPrototypeOf").call(None, groups) is js.Null
    indices = found.get("indices")
    assert s.items(indices.get(0)) == [1.0, 3.0]
    assert indices.get(2) is js.Undefined
    assert s.items(indices.get("groups").get("n")) == [2.0, 3.0]
    assert indices.get("groups").get("none") is js.Undefined


def test_exec_lastindex(s):
    rx = s.regexp("a")
    rx.set("lastIndex", 5.0)
    assert rx.get("exec").call(rx, "a").get("index") == 0.0
    assert rx.get("lastIndex") == 5.0
    sticky = s.regexp("a", "y")
    sticky.set("lastIndex", "1")
    assert sticky.get("exec").call(sticky, "ba").get("index") == 1.0
    assert sticky.get("lastIndex") == 2.0
    assert sticky.get("exec").call(sticky, "ba") is js.Null
    assert sticky.get("lastIndex") == 0.0


def test_exec_in_a_surrogate_pair(s):
    rx = s.regexp(".", "gu")
    rx.set("lastIndex", 1.0)
    found = rx.get("exec").call(rx, "\U0001f600a")
    assert found.get("index") == 0.0
    assert rx.get("lastIndex") == 2.0


def test_exec_read_only_lastindex_throws(s):
    rx = s.regexp("a", "g")
    s("Object.defineProperty").call(None, rx, "lastIndex", s.object(writable=False))
    with pytest.raises(js.ThrownError, match="TypeError"):
        rx.get("exec").call(rx, "a")


def test_exec_needs_a_regexp(s):
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("RegExp.prototype.exec").call(s.object(), "a")


def test_test_uses_a_user_exec(s):
    seen = []
    obj = s.object()
    obj.set("exec", s.function(lambda string: seen.append(string) or s.object()))
    assert s("RegExp.prototype.test").call(obj, 1.0) is True
    obj.set("exec", s.function(lambda string: 1.0))
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("RegExp.prototype.test").call(obj, "a")
    assert seen == ["1"]


def test_match(s):
    assert s.items(s.string("match", "a1b2", s.regexp("\\d", "g"))) == ["1", "2"]
    assert s.string("match", "ab", s.regexp("\\d", "g")) is js.Null
    assert s.string("match", "a1", s.regexp("\\d")).get("index") == 1.0
    assert s.string("match", "a1", "1").get("index") == 1.0
    assert s.items(s.string("match", "aaa", s.regexp("", "g"))) == ["", "", "", ""]


def test_match_all(s):
    rx = s.regexp("(\\d)", "g")
    rx.set("lastIndex", 2.0)
    iterator = s.string("matchAll", "1a2b3", rx)
    assert rx.get("lastIndex") == 2.0
    assert s("Object.prototype.toString").call(iterator) == (
        "[object RegExp String Iterator]"
    )
    found = []
    while True:
        step = iterator.get("next").call(iterator)
        if step.get("done"):
            break
        found.append(step.get("value").get(1))
    assert found == ["2", "3"]
    assert iterator.get("next").call(iterator).get("done") is True
    with pytest.raises(js.ThrownError, match="TypeError"):
        s.string("matchAll", "a", s.regexp("a"))
    with pytest.raises(js.ThrownError, match="TypeError"):
        iterator.get("next").call(s.object())


def test_match_all_empty_matches_advance(s):
    iterator = s.string("matchAll", "\U0001f600", s.regexp("", "gu"))
    found = []
    while not (step := iterator.get("next").call(iterator)).get("done"):
        found.append(step.get("value").get("index"))
    assert found == [0.0, 2.0]


def test_replace_with_a_function(s):
    seen = []

    def replacer(*args):
        seen.append(args[:-1] if not isinstance(args[-1], str) else args)
        return "X"

    rx = s.regexp("(?<k>b)(c)?", "g")
    assert s.string("replace", "abab", rx, s.function(replacer)) == "aXaX"
    assert seen[0][:4] == ("b", "b", js.Undefined, 1.0)


@pytest.mark.parametrize(
    ("this", "search", "template", "expected"),
    [
        ("aaa", "a", "b", "bbb"),
        ("aaa", "", "-", "-a-a-a-"),
        ("abc", "d", "x", "abc"),
        ("aXbX", "X", "$&$$", "aX$bX$"),
        ("abc", "b", "$1", "a$1c"),
        ("abc", "b", "$<n>", "a$<n>c"),
    ],
)
def test_replace_all_of_a_string(s, this, search, template, expected):
    assert s.string("replaceAll", this, search, template) == expected


def test_replace_of_a_string(s):
    assert s.string("replace", "aaa", "a", "b") == "baa"
    seen = []
    result = s.string(
        "replaceAll",
        "abab",
        "b",
        s.function(lambda m, p, string: seen.append((m, p, string)) or "c"),
    )
    assert result == "acac"
    assert seen == [("b", 1.0, "abab"), ("b", 3.0, "abab")]


def test_replace_all_needs_the_g_flag(s):
    with pytest.raises(js.ThrownError, match="TypeError"):
        s.string("replaceAll", "a", s.regexp("a"), "b")
    assert s.string("replaceAll", "aa", s.regexp("a", "g"), "b") == "bb"


@pytest.mark.parametrize(
    ("this", "args", "expected"),
    [
        ("a,b,c", (",",), ["a", "b", "c"]),
        ("a,b,c", (",", 2.0), ["a", "b"]),
        ("abc", ("",), ["a", "b", "c"]),
        ("abc", ("", 2.0), ["a", "b"]),
        ("", (",",), [""]),
        ("", ("",), []),
        ("abc", (), ["abc"]),
        ("abc", (js.Undefined, 0.0), []),
        ("abc", (",", -1.0), ["abc"]),
        ("aaa", ("aa",), ["", "a"]),
    ],
)
def test_split_with_a_string(s, this, args, expected):
    assert s.items(s.string("split", this, *args)) == expected


def test_search(s):
    rx = s.regexp("b", "g")
    rx.set("lastIndex", 3.0)
    assert s.string("search", "abc", rx) == 1.0
    assert rx.get("lastIndex") == 3.0
    assert s.string("search", "abc", "z") == -1.0


@pytest.mark.parametrize(
    ("method", "symbol"),
    [
        ("match", "match"),
        ("matchAll", "matchAll"),
        ("replace", "replace"),
        ("replaceAll", "replace"),
        ("search", "search"),
        ("split", "split"),
    ],
)
def test_string_methods_dispatch_on_the_symbol(s, method, symbol):
    seen = []
    value = s.object()
    value.set(
        s("Symbol").get(symbol),
        s.function(lambda *args: seen.append(args[0]) or "done"),
    )
    assert s.string(method, "subject", value) == "done"
    assert seen == ["subject"]


def test_split_uses_the_species(s):
    made = []

    def species(pattern, flags):
        made.append(flags)
        return s.regexp(pattern, flags)

    rx = s.regexp(",")
    ctor = s("Proxy").construct(
        s("RegExp"),
        s.object(construct=s.function(lambda t, a, n: species(*s.items(a)))),
    )
    holder = s.object()
    holder.set(s("Symbol.species"), ctor)
    rx.set("constructor", holder)
    assert s.items(s.symbol(rx, "split", "a,b")) == ["a", "b"]
    assert made == ["y"]


def test_compile(s):
    rx = s.regexp("a", "g")
    rx.set("lastIndex", 1.0)
    assert rx.get("compile").call(rx, "b", "i") == rx
    assert (rx.get("source"), rx.get("flags"), rx.get("lastIndex")) == ("b", "i", 0)
    assert rx.get("compile").call(rx, s.regexp("c", "m")).get("source") == "c"
    assert rx.get("flags") == "m"
    with pytest.raises(js.ThrownError, match="TypeError"):
        rx.get("compile").call(rx, rx, "g")
    with pytest.raises(js.ThrownError, match="SyntaxError"):
        rx.get("compile").call(rx, "(")


def test_a_replacer_that_throws(s):
    def boom(*args):
        raise js.RangeError("boom")

    with pytest.raises(js.ThrownError, match="boom"):
        s.string("replace", "aaa", s.regexp("a", "g"), s.function(boom))


def test_a_catastrophic_pattern_is_stopped():
    s = Script(steps=100_000)
    rx = s.regexp("(a+)+b")
    with pytest.raises(js.Terminated):
        rx.get("exec").call(rx, "a" * 40)


@pytest.mark.parametrize("method", ["match", "replace"])
def test_an_endless_exec_is_stopped(method):
    s = Script(steps=20_000)
    fake = s.object(flags="g")
    fake.set("exec", s.function(lambda string: s.object(length=0.0)))
    with pytest.raises(js.Terminated):
        s("RegExp.prototype").get(s("Symbol").get(method)).call(fake, "a", "b")


def test_a_long_split_is_stopped():
    s = Script(steps=20_000)
    with pytest.raises(js.Terminated):
        s.string("split", "a" * 100_000, s.regexp(","))


def test_many_string_replacements_are_stopped():
    s = Script(steps=100)
    with pytest.raises(js.Terminated):
        s.string("replaceAll", "a" * 1_000_000, "a", "b")


def test_interrupt_during_replace(s):
    def replacer(*args):
        s.agent.interrupt()
        return ""

    with pytest.raises(js.Terminated):
        s.string("replace", "aaaa", s.regexp("a", "g"), s.function(replacer))


def test_a_huge_replacement_is_a_range_error(s):
    with pytest.raises(js.ThrownError, match="Invalid string length"):
        s.string("replace", "a" * 30_000, "a" * 30_000, "$&" * 20_000)


def test_a_split_into_too_many_parts_is_refused():
    split = Script().string_prototype().get("split")
    with pytest.raises(js.ThrownError, match="RangeError"):
        split.call("a" * ((1 << 20) + 1), "")
