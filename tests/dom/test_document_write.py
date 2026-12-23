"""``document.write`` and document readiness (ADR 0033).

The cases are ported from html5lib-tests ``tree-construction/scripted/`` and
from web-platform-tests ``html/webappapis/dynamic-markup-insertion/
document-write/`` and ``html/syntax/parsing/``. Each script is a Python
callable that stands in for the JavaScript of the cited file; its name is the
text of the ``<script>`` element. Not ported, because they need more than
``document.write``: 047 (``window.open``, and a write after load),
``document.write-01.xhtml`` (XML), ``document.write-02``,
``nested-document-write-2``, ``iframe_*`` and ``contentType`` (``document.open``
on other frames), ``write-active-document`` and ``mutation-observer`` (frames),
``module*`` (module import graphs), ``during-readystatechange`` (``document.open``),
``html5lib_write*`` and ``html5lib_url`` (frames and ``document.open``).
"""

import importlib.util
import random
from pathlib import Path

import pytest

from fastenough import dom
from fastenough.utils.progress import ProgressCancelled


@pytest.fixture
def errors():
    reported = []
    previous = dom.set_exception_reporter(lambda error, context: reported.append(error))
    yield reported
    dom.set_exception_reporter(previous)


@pytest.fixture
def run(run_scripted, errors):
    """``run(html, scripts, files)``; no script may raise."""

    def run(html, scripts, files=None, **options):
        parser, _ = run_scripted(html, scripts, files, **options)
        assert errors == []
        return parser.document

    return run


def writes(*strings):
    """A script that writes each string with its own ``document.write``."""

    def script(document):
        for string in strings:
            document.write(string)

    return script


def chars(string):
    return writes(*string)


def body_nodes(document):
    body = document.query_selector("body")
    return [n for n in body.child_nodes if getattr(n, "local_name", "") != "script"]


def element(node):
    return node.local_name, node.text_content


# html5lib-tests, tree-construction/scripted/: the exact trees

_SUITE_PATH = Path(__file__).resolve().parent / "conformance" / "suite.py"
_spec = importlib.util.spec_from_file_location("_write_suite", _SUITE_PATH)
suite = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(suite)

SCRIPTED = {c.id: c for c in suite.discover_cases() if c.file.startswith("scripted/")}


def set_id(document):
    document.query_selector("#A").set_attribute("id", "B")


def set_size(document):
    document.query_selector_all("font")[2].set_attribute("size", "5")


# The JavaScript of each script, by its text, as a Python callable.
JAVASCRIPT = {
    'document.getElementById("A").id = "B"': set_id,
    'document.getElementsByTagName("font")[2].setAttribute("size", "5");': set_size,
    'document.write("2")': writes("2"),
    (
        'document.write("<script>document.write(\'2\')</scr"+ "ipt>'
        '<script>document.write(\'3\')</scr" + "ipt>")'
    ): writes(
        "<script>document.write('2')</script><script>document.write('3')</script>"
    ),
    "document.write('2')": writes("2"),
    "document.write('3')": writes("3"),
}


def test_every_scripted_case_is_ported():
    assert len(SCRIPTED) == 4


@pytest.mark.parametrize("size", [1, 7, 1 << 20])
@pytest.mark.parametrize("case_id", sorted(SCRIPTED))
def test_html5lib_scripted(run, case_id, size):
    case = SCRIPTED[case_id]
    chunks = [case.data[i : i + size] for i in range(0, len(case.data), size)]
    document = run(case.data, JAVASCRIPT, chunks=chunks)
    assert suite.dump_tree(document) == case.expected


# web-platform-tests, document-write/


@pytest.mark.parametrize(
    ("script", "identifier"),
    [
        (writes("PASS"), None),  # 001.html
        (writes("<i>Filler Text"), None),  # 002.html
        (writes("<", "i>Filler Text"), None),  # 003.html
        (writes("<i", ">Filler Text"), None),  # 004.html
        (writes("<i>", "Filler Text"), None),  # 005.html
        (writes("<i id='test'>Filler Text"), "test"),  # 006.html
        (writes("<i ", "id='test'>Filler Text"), "test"),  # 007.html
        (writes("<i i", "d='test'>Filler Text"), "test"),  # 008.html
        (writes("<i id", "='test'>Filler Text"), "test"),  # 009.html
        (writes("<i id=", "'test'>Filler Text"), "test"),  # 010.html
        (writes("<i id='", "test'>Filler Text"), "test"),  # 011.html
        (writes("<i id='te", "st'>Filler Text"), "test"),  # 012.html
        (writes("<i id='test", "'>Filler Text"), "test"),  # 013.html
        (writes("<i id='test'", ">Filler Text"), "test"),  # 014.html
    ],
    ids=[f"{n:03}" for n in range(1, 15)],
)
def test_001_to_014(run, script, identifier):
    document = run("<!DOCTYPE html><script>s</script>", {"s": script})
    body = document.query_selector("body")
    i = body.query_selector("i")
    if i is None:  # 001.html
        assert body.text_content == "PASS"
        return
    assert body.child_nodes[0] is i
    assert element(i) == ("i", "Filler Text")
    assert i.get_attribute("id") == identifier


def test_015(run):
    document = run(
        "<script>s</script>", {"s": writes("<i id='test'", "class='a'>Filler Text")}
    )
    i = document.query_selector("body").child_nodes[0]
    assert (i.get_attribute("id"), i.get_attribute("class")) == ("test", "a")


@pytest.mark.parametrize(
    "script",
    [
        writes("<i>Filler Text", "</i><b>Filler Text"),  # 016.html
        chars("<i id=test>Filler Text</i><b>Filler Text"),  # 017.html
    ],
    ids=["016", "017"],
)
def test_016_017(run, script):
    document = run("<script>s</script>", {"s": script})
    body = document.query_selector("body")
    assert [element(n) for n in body.child_nodes] == [
        ("i", "Filler Text"),
        ("b", "Filler Text"),
    ]


def test_018(run):
    script = chars("<!--comment--><i>Filler Text</i>")

    def both(document):
        document.write("<body>")
        script(document)

    document = run("<script>s</script>", {"s": both})
    comment, i = document.query_selector("body").child_nodes
    assert comment.data == "comment"
    assert element(i) == ("i", "Filler Text")


@pytest.mark.parametrize(
    ("write", "rest", "expected"),
    [
        ("<i", "\n>Filler Text</i>", ("i", None)),  # 019.html
        ("<body><sp", "an>Filler Text</span>", ("span", None)),  # 021.html
        ("<body><span>", "Filler Text</span>", ("span", None)),  # 022.html
        ("<body><span ", "id=a>Filler Text</span>", ("span", "a")),  # 023.html
        ("<body><span i", "d=a>Filler Text</span>", ("span", "a")),  # 024.html
        ("<body><span id", "=a>Filler Text</span>", ("span", "a")),  # 025.html
        ("<body><span id=", "a>Filler Text</span>", ("span", "a")),  # 026.html
        ("<body><span id=a", ">Filler Text</span>", ("span", "a")),  # 027.html
    ],
    ids=["019", "021", "022", "023", "024", "025", "026", "027"],
)
def test_the_input_after_the_script_continues_the_written(run, write, rest, expected):
    name, identifier = expected
    document = run(f"<script>s</script>{rest}", {"s": writes(write)})
    node = document.query_selector(name)
    assert node.text_content == "Filler Text"
    assert node.get_attribute("id") == identifier
    assert body_nodes(document)[0] is node


def test_020(run):
    document = run("<script>s</script>!--comment-->", {"s": writes("<body><")})
    assert document.query_selector("body").child_nodes[0].data == "comment"


@pytest.mark.parametrize(
    ("write", "rest"),
    [
        ("<body><span id=a>Filler Text<", "/span><b>Filler Text</b></span>"),  # 028
        ("<body><span id=a>Filler Text</", "span><b>Filler Text</b></span>"),  # 029
        ("<body><span id=a>Filler Text</sp", "an><b>Filler Text</b></span>"),  # 030
        ("<body><span id=a>Filler Text</span", "><b>Filler Text</b></span>"),  # 031
    ],
    ids=["028", "029", "030", "031"],
)
def test_028_to_031(run, write, rest):
    document = run(f"<script>s</script>{rest}", {"s": writes(write)})
    span, b = body_nodes(document)
    assert element(span) == ("span", "Filler Text")
    assert span.get_attribute("id") == "a"
    assert element(b) == ("b", "Filler Text")


def test_032_a_long_tag_name(run):
    name = "a" * 100_000
    document = run(
        "<script>s</script>",
        {"s": writes(f"<body><{name}>Filler Text</{name}>")},
    )
    assert body_nodes(document)[0].text_content == "Filler Text"


def test_033_writeln(run):
    def script(document):
        document.writeln("<i")
        for char in " b='a'>Filler":
            document.write(char + "\n")
        document.writeln("</i")
        document.writeln(">")

    document = run("<script>s</script>", {"s": script})
    i = body_nodes(document)[0]
    assert i.get_attribute("b") == "\na\n"
    assert i.text_content == "\nF\ni\nl\nl\ne\nr\n"


@pytest.mark.parametrize(
    ("write", "rest"),
    [
        ("<svg><![CDATA[Filler Text]]></svg>", ""),  # 034.html
        ("<svg><!", "[CDATA[Filler Text]]></svg>"),  # 035.html
        ("<svg><![CDATA[Filler Text]", "]></svg>"),  # 036.html
    ],
    ids=["034", "035", "036"],
)
def test_034_to_036_cdata(run, write, rest):
    document = run(f"<script>s</script>{rest}", {"s": chars(write)})
    svg = document.query_selector("svg")
    assert svg.text_content == "Filler Text"


@pytest.mark.parametrize(
    ("write", "rest"),
    [
        ("<body><!DOCTYPE html>", ""),  # 037.html
        ("<body><", "!DOCTYPE html>"),  # 038.html
        ("<body><!", "DOCTYPE html>"),  # 039.html
    ],
    ids=["037", "038", "039"],
)
def test_037_to_039_a_late_doctype_adds_nothing(run, write, rest):
    document = run(
        f"<!DOCTYPE html><script>s</script>{rest}<script>t</script>",
        {"s": chars(write)},
    )
    (second,) = document.query_selector("body").child_nodes
    assert (second.local_name, second.text_content) == ("script", "t")


@pytest.mark.parametrize(
    "script",
    [writes("<body><span>&notin;abc"), chars("<body><span>&notin;abc")],
    ids=["040", "041"],
)
def test_040_041(run, script):
    document = run("<script>s</script>", {"s": script})
    assert body_nodes(document)[0].text_content == "\u2209abc"


@pytest.mark.parametrize(
    ("write", "rest", "expected"),
    [
        ("<body><span>&not", "in;abc</span>", "\u2209abc"),  # 042.html
        ("<body><span>&", "notabc</span>", "\u00acabc"),  # 043.html
    ],
    ids=["042", "043"],
)
def test_042_043(run, write, rest, expected):
    document = run(f"<script>s</script>{rest}", {"s": writes(write)})
    assert body_nodes(document)[0].text_content == expected


@pytest.mark.parametrize(
    ("script", "rest"),
    [
        (writes("<body><textarea><span>Filler</span></textarea>"), ""),  # 044
        (chars("<body><textarea><span>Filler</span></textarea>"), ""),  # 045
        (chars("<body><textarea>"), "<span>Filler</span></textarea>"),  # 046
    ],
    ids=["044", "045", "046"],
)
def test_044_to_046_textarea(run, script, rest):
    document = run(f"<script>s</script>{rest}", {"s": script})
    textarea = body_nodes(document)[0]
    assert element(textarea) == ("textarea", "<span>Filler</span>")


def test_049_plaintext_and_a_table(run):
    document = run(
        "<!DOCTYPE html><body><script>s</script>",
        {"s": chars("<table><tr><td>Text</tr><plaintext><tr><td>Filler ")},
    )
    _, plaintext, table = document.query_selector("body").child_nodes[:3]
    assert element(plaintext) == ("plaintext", "<tr><td>Filler ")
    assert element(table) == ("table", "Text")


def test_050_plaintext_is_extended_by_each_write(run):
    seen = []

    def script(document):
        document.write("<plaintext>")
        plaintext = document.query_selector("plaintext")
        for index, char in enumerate("Filler "):
            document.write(char)
            seen.append(plaintext.text_content == "Filler "[: index + 1])

    document = run("<body><script>s</script>Text", {"s": script})
    assert all(seen)
    assert document.query_selector("plaintext").text_content == "Filler Text"


def test_051_newlines(run):
    document = run(
        "<body><script>s</script>B<div id=after></div>",
        {"s": writes("\r\n" * 16 + "A")},
    )
    after = document.query_selector("#after")
    assert after.previous_sibling.data == "\n" * 16 + "AB"


# web-platform-tests, document-write/script_*.html


def test_script_001_to_004_nested_inline(run):
    order = []

    def writes_and_logs(number, text="", log_after=None):
        def script(document):
            order.append(number)
            if text:
                document.write(text)
            if log_after:
                order.append(log_after)

        return script

    # script_002.html
    run(
        "<script>a</script><script>c</script>",
        {
            "a": writes_and_logs(0, "<script>b</script>", 2),
            "b": writes_and_logs(1),
            "c": writes_and_logs(3),
        },
    )
    assert order == [0, 1, 2, 3]
    # script_003.html and script_004.html
    order.clear()
    run(
        "<script>a</script><script>end</script>",
        {
            "a": writes_and_logs(1, "<script>b</script>", 5),
            "b": writes_and_logs(2, "<script>c</script>", 4),
            "c": writes_and_logs(3),
            "end": writes_and_logs(6),
        },
    )
    assert order == [1, 2, 3, 4, 5, 6]


def test_script_005_006_written_external_scripts_block(run):
    order = []

    def log(*numbers, text=None, after=()):
        def script(document):
            order.extend(numbers)
            if text:
                document.write(text)
            order.extend(after)

        return script

    # script_005.html: the external script runs after the writing one ends.
    run(
        "<script>a</script><script>d</script>",
        {
            "a": log(1, text="<script src=005.js></script>", after=(2,)),
            "j": log(3),
            "d": log(4),
        },
        {"005.js": "j"},
    )
    assert order == [1, 2, 3, 4]
    # script_006.html
    order.clear()
    run(
        "<script>a</script><script>e</script>",
        {
            "a": log(
                1,
                text="<script src=006.js></script><script>i</script>",
                after=(2,),
            ),
            "j": log(3),
            "i": log(4),
            "e": log(5),
        },
        {"006.js": "j"},
    )
    assert order == [1, 2, 3, 4, 5]


@pytest.mark.parametrize("nested", [False, True], ids=["007", "008"])
def test_script_007_008_writes_from_external_scripts(run, nested):
    order = []

    def log(number, text=None):
        def script(document):
            order.append(number)
            if text:
                document.write(text)

        return script

    written = "<script src=008-1.js></script>" if nested else "<script>i</script>"
    run(
        "<script>a</script><script src=007.js></script><script>e</script>",
        {"a": log(1), "j": log(2, written), "i": log(3), "k": log(3), "e": log(4)},
        {"007.js": "j", "008-1.js": "k"},
    )
    assert order == [1, 2, 3, 4]


def test_script_009_four_deep(run):
    order = []

    def nest(number, text="", last=None):
        def script(document):
            order.append(number)
            if text:
                document.write(text)
            if last:
                order.append(last)

        return script

    run(
        "<script>a</script><script>e</script>",
        {
            "a": nest(1, "<script>b</script>", 7),
            "b": nest(2, "<script>c</script>", 6),
            "c": nest(3, "<script>d</script>", 5),
            "d": nest(4),
            "e": nest(8),
        },
    )
    assert order == [1, 2, 3, 4, 5, 6, 7, 8]


def test_script_010_to_012_tokenizer_order_around_external_scripts(run):
    order, metas = [], []

    def log(number, text=None):
        def script(document):
            order.append(number)
            if text:
                document.write(text)
            metas.append(len(document.query_selector_all("meta")))

        return script

    # script_010.html
    run(
        "<script>a</script><script>e</script>",
        {
            "a": log(1, "<script src=010.js></script><meta><script src=x></script>"),
            "j": log(3),
            "k": log(4),
            "e": log(5),
        },
        {"010.js": "j", "x": "k"},
    )
    assert (order, metas) == ([1, 3, 4, 5], [0, 0, 1, 1])
    # script_011.html
    order.clear()
    metas.clear()
    run(
        "<script>a</script><script>e</script>",
        {
            "a": log(1, "<script src=011.js></script><meta>"),
            "j": log(3, "<script src=011-1.js></script><meta>"),
            "k": log(4, "<meta>"),
            "e": log(5),
        },
        {"011.js": "j", "011-1.js": "k"},
    )
    assert (order, metas) == ([1, 3, 4, 5], [0, 0, 1, 3])
    # script_012.html
    order.clear()
    metas.clear()
    run(
        "<script>a</script><script>e</script>",
        {
            "a": log(1, "<script>i</script><meta>"),
            "i": log(2, "<script src=012.js></script><meta>"),
            "j": log(5),
            "e": log(6),
        },
        {"012.js": "j"},
    )
    assert (order, metas) == ([1, 2, 5, 6], [0, 0, 0, 2])


def test_script_013_a_written_script_opens_cdata(run):
    document = run(
        "<body><script>s</script>",
        {
            "s": chars("<script src=013.js></script></svg>]]><path></svg>"),
            "j": writes("<svg><![CDATA["),
        },
        {"013.js": "j"},
    )
    svg = document.query_selector("svg")
    assert svg.child_nodes[0].data == "</svg>"
    assert svg.child_nodes[1].local_name == "path"


def test_nested_document_write_1(run):
    document = run(
        "<body>x<br><script>a</script>",
        {
            "a": writes("<script>b</script>e", "d"),
            "b": writes("<script src=nested.js></script>r", "k"),
            "j": writes("w", "o"),
        },
        {"nested.js": "j"},
    )
    text = [
        n.data
        for n in document.query_selector("body").child_nodes
        if isinstance(n, dom.Text)
    ]
    assert "".join(text) == "xworked"


# web-platform-tests, syntax/parsing/


def test_the_end():
    """the-end.html: DOMContentLoaded, then load (the host's)."""
    log = []
    parser = dom.Parser(host=type("H", (), {"fetch": None, "execute": None})())
    document = parser.document
    document.add_event_listener("DOMContentLoaded", log.append)
    document.add_event_listener("readystatechange", log.append)
    parser.feed("<p>")
    parser.close()
    dcl = log[-1]
    assert (dcl.type, dcl.bubbles, dcl.cancelable, dcl.target, dcl.is_trusted) == (
        "DOMContentLoaded",
        True,
        False,
        document,
        True,
    )
    parser.finish_loading()
    assert [e.type for e in log] == [
        "readystatechange",
        "DOMContentLoaded",
        "readystatechange",
    ]


def test_dom_content_loaded_defer(script_host):
    """DOMContentLoaded-defer.html: not fired before a defer script runs."""
    seen = []
    host = script_host(files={"d.js": "d"})
    parser = dom.Parser(host=host)
    host.parser = parser
    state = {"dcl": False}
    parser.document.add_event_listener(
        "DOMContentLoaded", lambda event: state.update(dcl=True)
    )
    host.scripts["d"] = lambda doc: seen.append((state["dcl"], doc.ready_state))
    parser.feed("<script defer src=d.js></script>")
    parser.close()
    assert seen == [(False, "interactive")]
    assert state["dcl"]


# Readiness


def test_the_order_of_readiness_and_deferred_scripts(script_host):
    log = []
    host = script_host(files={"a": "A", "b": "B", "c": "C"})
    parser = dom.Parser(host=host)
    host.parser = parser
    document = parser.document

    def on(event):
        log.append(f"{event.type} {document.ready_state}")

    document.add_event_listener("readystatechange", on)
    document.add_event_listener("DOMContentLoaded", on)
    host.scripts["A"] = lambda doc: log.append("A " + doc.ready_state)
    host.scripts["B"] = lambda doc: log.append("B " + doc.ready_state)
    assert document.ready_state == "loading"
    parser.feed("<script src=a defer></script><script src=b defer></script><p>")
    assert log == []
    parser.close()
    assert log == [
        "readystatechange interactive",
        "A interactive",
        "B interactive",
        "DOMContentLoaded interactive",
    ]
    parser.finish_loading()
    parser.finish_loading()
    assert log[-1] == "readystatechange complete"
    assert len(log) == 5


def test_without_a_host_the_parser_finishes_the_load():
    parser = dom.Parser()
    log = []
    for name in ("readystatechange", "DOMContentLoaded"):
        parser.document.add_event_listener(name, lambda e: log.append(e.type))
    parser.feed("x")
    parser.close()
    assert log == ["readystatechange", "DOMContentLoaded", "readystatechange"]
    assert parser.document.ready_state == "complete"


def test_finish_loading_waits_for_async_scripts(script_host):
    host = script_host(hold=True)
    parser = dom.Parser(host=host)
    host.parser = parser
    with pytest.raises(dom.InvalidStateError):
        parser.finish_loading()
    parser.feed("<script src=a async></script>")
    parser.close()
    assert parser.document.ready_state == "interactive"
    with pytest.raises(dom.InvalidStateError):
        parser.finish_loading()
    host.fetched[0].ready("A")
    parser.finish_loading()
    assert parser.document.ready_state == "complete"


def test_documents_made_otherwise_are_complete():
    assert dom.Document().ready_state == "complete"
    assert dom.parse("x").ready_state == "complete"
    assert dom.parse_bytes(b"x").ready_state == "complete"


# Where document.write has no insertion point


def test_write_without_a_parser_is_not_supported():
    for document in (dom.Document(), dom.parse("x")):
        with pytest.raises(dom.NotSupportedError, match=r"document\.open"):
            document.write("x")


def test_write_between_chunks_is_not_supported():
    parser = dom.Parser()
    parser.feed("a")
    with pytest.raises(dom.NotSupportedError):
        parser.document.write("b")
    parser.close()


@pytest.mark.parametrize(
    "tag",
    [
        "<script src=a async></script>",
        "<script src=a defer></script>",
        "<script type=module>m</script>",
    ],
)
def test_writes_from_scripts_run_later_are_ignored(script_host, errors, tag):
    host = script_host(files={"a": "A"}, hold=True)
    parser = dom.Parser(host=host)
    host.parser = parser
    host.scripts["A"] = host.scripts["m"] = writes("gone")
    parser.feed("<p>" + tag)
    parser.close()
    for script in host.fetched:
        script.ready()
    assert host.ran
    assert errors == []
    assert "gone" not in parser.document.outer_html


def test_write_from_a_blocking_script_loaded_late(script_host, errors):
    host = script_host(hold=True)
    parser = dom.Parser(host=host)
    host.parser = parser
    host.scripts["A"] = writes("<b>written</b>")
    parser.feed("<p>a<script src=a></script>")
    parser.feed("after")
    parser.close()
    host.fetched[0].ready("A")
    assert errors == []
    assert parser.document.query_selector("p").inner_html == (
        'a<script src="a"></script><b>written</b>after'
    )


def test_a_written_blocking_script_holds_back_the_rest_of_the_write(script_host):
    host = script_host(hold=True)
    parser = dom.Parser(host=host)
    host.parser = parser
    seen = []

    def first(document):
        document.write("<script src=b></script><p id=x>")
        document.write("<p id=y>")
        seen.append(len(document.query_selector_all("p")))

    host.scripts["a"] = first
    host.scripts["B"] = writes("<i>")
    parser.feed("<script>a</script><p id=z>")
    parser.close()
    assert seen == [0]
    host.fetched[0].ready("B")
    assert [e.get_attribute("id") for e in parser.document.query_selector_all("p")] == [
        "x",
        "y",
        "z",
    ]
    assert parser.document.query_selector("i") is not None


def test_nested_writes_stop_at_chromes_depth(script_host):
    host = script_host()
    parser = dom.Parser(host=host)
    host.parser = parser
    depth = []

    def go(document):
        depth.append(len(depth) + 1)
        here = depth[-1]
        if here <= 100:
            document.write("<script>go</script>")
        if here in (1, 2, 10, 21):
            document.write(f"<u>{here}</u>")

    host.scripts["go"] = go
    parser.feed("<body><script>go</script>")
    parser.close()
    # As Chrome 158: script 22 writes nothing, and then neither do the ones
    # above it, until the outermost write has returned.
    assert len(depth) == 22
    assert [u.text_content for u in parser.document.query_selector_all("u")] == ["1"]


def test_an_unterminated_written_tag_reaches_the_following_input(run):
    document = run(
        "<p><script>s</script>b'>x",
        {"s": writes("<a title='")},
    )
    assert document.query_selector("a").get_attribute("title") == "b"


def test_write_at_every_chunk_size(run_scripted):
    html = "<p><script>s</script>p;</p>\r\n<!-- <script>t</script>"
    scripts = {"s": writes("&am"), "t": writes("never")}
    results = set()
    for size in (1, 2, 5, len(html)):
        chunks = [html[i : i + size] for i in range(0, len(html), size)]
        parser, _ = run_scripted(html, scripts, chunks=chunks)
        results.add(parser.document.outer_html)
    assert len(results) == 1
    assert "<script>s</script>&amp;</p>" in results.pop()


@pytest.mark.parametrize("size", [1, 2, 7, 1000])
def test_a_written_cr_takes_the_following_lf_whenever_it_arrives(run_scripted, size):
    html = "<pre><script>s</script>\ny</pre>"
    chunks = [html[i : i + size] for i in range(0, len(html), size)]
    parser, _ = run_scripted(html, {"s": writes("a\r")}, chunks=chunks)
    assert parser.document.query_selector("pre").inner_html == "<script>s</script>a\ny"


@pytest.mark.slow
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_written_and_following_input_parse_like_one_input(run_scripted, seed):
    """Every conformance input, cut in two: one half written by a script."""
    generator = random.Random(seed)
    prefix = "<body><script>s</script>"
    different = []
    for case in suite.discover_cases():
        data = case.data
        if case.fragment_context is not None or "<script" in data.lower():
            continue
        cut = generator.randrange(len(data) + 1)
        sizes = [generator.choice((1, 2, 5, 40)) for _ in range(len(data) + 1)]

        def script(document, head=data[:cut], sizes=sizes):
            position = 0
            for size in sizes:
                if position >= len(head):
                    break
                document.write(head[position : position + size])
                position += size

        parser, _ = run_scripted(prefix + data[cut:], {"s": script})
        whole, _ = run_scripted(prefix + data, {})
        if suite.dump_tree(parser.document) != suite.dump_tree(whole.document):
            different.append((case.id, cut))
    assert different == []


# Re-entrancy and cancellation


def test_feed_and_close_from_a_script_go_after_the_rest(script_host):
    host = script_host()
    parser = dom.Parser(host=host)
    host.parser = parser

    def script(document):
        parser.feed("<b>fed</b>")
        document.write("<i>written</i>")
        parser.close()

    host.scripts["s"] = script
    parser.feed("<body><script>s</script><p>rest</p>")
    body = parser.document.query_selector("body")
    assert [e.local_name for e in body.children] == ["script", "i", "p", "b"]
    assert parser.document.ready_state == "interactive"


def test_a_late_meta_still_restarts_before_any_script():
    class Host:
        def fetch(self, script):
            script.ready("")

        def execute(self, script):
            pass

    parser = dom.Parser(host=Host())
    parser.feed_bytes(b"<p>x" + b" " * 1100)
    parser.feed_bytes(b"</p><meta charset=koi8-r><script>s</script><p>\xc1")
    parser.close()
    assert parser.document.character_set == "KOI8-R"
    assert parser.document.query_selector_all("p")[-1].text_content == "\u0430"


@pytest.mark.parametrize("error", [ProgressCancelled, RuntimeError])
@pytest.mark.parametrize("swallow", [False, True])
def test_cancelling_inside_a_write(
    make_events, every_report, script_host, error, swallow
):
    def run(events):
        host = script_host()
        parser = dom.Parser(host=host, progress=events)
        host.parser = parser

        def script(document):
            try:
                document.write("<p>a</p><script>t</script><p>b</p>")
            except BaseException:
                if not swallow:
                    raise

        host.scripts["s"] = script
        host.scripts["t"] = writes("<p>c</p>")
        parser.feed("<body><script>s</script><p>d")
        parser.close()
        return parser

    all_events = make_events()
    run(all_events)
    all_events.finish()
    for n in range(1, len(all_events.events) + 1):
        events = make_events(n, error)
        with pytest.raises(error):
            run(events)
        assert len(events.events) == n
