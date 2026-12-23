"""Tests of ``dom.Parser``: the input may be cut anywhere (ADR 0033)."""

import importlib.util
import random
from pathlib import Path

import pytest

from fastenough import dom
from fastenough.dom.html import Tokenizer

HERE = Path(__file__).resolve().parent


def _load(name):
    path = HERE / "conformance" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_streaming_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


suite = _load("suite")
# Every document case. Fragments are not parsed in chunks, and the cases whose
# scripts have to run are in test_document_write.py.
CASES = [
    case
    for case in suite.discover_cases()
    if case.fragment_context is None and not case.file.startswith("scripted/")
]

# Pieces that have to be read over a chunk boundary.
BOUNDARY_INPUTS = [
    "<!DOCTYPE html PUBLIC 'x' 'y'><p>",
    "<!doctype html system 'about:legacy-compat'>",
    "<!-- a -- b ---!><!-x><!DOCTYP><![CDATA[x]]>",
    "<svg><![CDATA[a]]]></svg>",
    "&amp;&amp &ampx &notin; &notit; &#x41; &#65 &#; &xyz; &CounterClockwiseContourIntegral;",
    "<a href='?a&amp=1&ampb&amp;c&not=2'>",
    "a\r\nb\rc\r\r\n\r<pre>\r\n\r\nx</pre><textarea>\r\ny</textarea>",
    "<script>a<!--<script></script>--></script><style></x></style><title>&lt;</title>",
    "<table><tr><td>x</table>text<table> a <b></table>",
    "<p attr = 'v' ATTR=w =x/ / >x</p ><br/>< a></ b></>",
    "<plaintext></plaintext>",
    "<div",
    "<!--",
    "&am",
    "<!DOCTYPE",
    "x</",
]


def large_page():
    """A page of many constructs, about 150 KB."""
    parts = ["<!DOCTYPE html><html><head><meta charset=utf-8><title>T &amp;</title>"]
    for index in range(300):
        parts.append(
            f"<!-- entry {index} --><div id=e{index} class='a b'><h2>H&nbsp;{index}</h2>"
            f"<p>x <b>y <i>z</b> w</i> &copy; &lt;<p>q<table><tr><td>k</td></tr>text"
            "</table><script>if (a < b && c) { d = '</scr' + 'ipt>'; }</script>"
            "<svg viewBox='0 0 1 1'><![CDATA[c<d]]><foreignObject><math><mi>m"
            "</mi></math></foreignObject></svg><ul><li>1<li>2</ul>\r\n<select>"
            "<option>o<optgroup></select><template><tr></template></div>"
        )
    return "".join(parts)


def _bench_pages():
    path = HERE.parent.parent / "tools" / "bench_parse.py"
    spec = importlib.util.spec_from_file_location("_streaming_bench", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def cut(text, sizes):
    position = 0
    while position < len(text):
        size = next(sizes)
        yield text[position : position + size]
        position += size


def ones():
    while True:
        yield 1


def random_sizes(seed):
    generator = random.Random(seed)
    while True:
        yield generator.choice((1, 2, 3, 5, 8, 13, 40, 200))


def whole():
    while True:
        yield 1 << 30


def streamed(chunks, **kwargs):
    parser = dom.Parser(**kwargs)
    feed = None
    for chunk in chunks:
        feed = parser.feed_bytes if isinstance(chunk, bytes) else parser.feed
        feed(chunk)
    parser.close()
    return parser.document


def dump(document):
    return suite.dump_tree(document)


@pytest.mark.slow
@pytest.mark.parametrize("sizes", ["one", "random", "whole"])
def test_conformance_cases_in_chunks(sizes):
    makers = {
        "one": lambda seed: ones(),
        "random": random_sizes,
        "whole": lambda seed: whole(),
    }
    expected_failures = {
        line.split("#", 1)[0].strip()
        for line in (HERE / "conformance" / "expected_failures.txt")
        .read_text()
        .splitlines()
    }
    different, failures = [], set()
    for number, case in enumerate(CASES):
        scripting = case.scripting == "on"
        chunks = cut(case.data, makers[sizes](number))
        document = streamed(chunks, scripting=scripting)
        actual = dump(document)
        if scripting:
            whole_document = streamed([case.data], scripting=True)
        else:
            whole_document = dom.parse(case.data)
        if actual != dump(whole_document) or document.mode != whole_document.mode:
            different.append(case.id)
        if actual != case.expected:
            failures.add(case.id)
    assert different == []
    assert failures == expected_failures & {case.id for case in CASES}


@pytest.mark.parametrize("text", BOUNDARY_INPUTS)
def test_every_split_point(text):
    expected = dom.parse(text).outer_html
    for split in range(len(text) + 1):
        assert streamed([text[:split], "", text[split:]]).outer_html == expected, split
    assert streamed(cut(text, ones())).outer_html == expected


@pytest.mark.parametrize("text", BOUNDARY_INPUTS)
def test_tokens_and_errors_do_not_depend_on_the_chunks(text):
    text += "\x01"
    expected_errors: list[str] = []
    expected = _coalesce(Tokenizer(text, expected_errors.append))
    errors: list[str] = []
    tokenizer = Tokenizer._open(errors.append)
    tokens = []
    for char in text:
        tokenizer._append(char)
        tokens.extend(tokenizer)
    tokenizer._finish()
    tokens.extend(tokenizer)
    assert _coalesce(tokens) == expected
    assert errors == expected_errors


def _coalesce(tokens):
    result = []
    for token in tokens:
        name = type(token).__name__
        if name == "Character" and result and result[-1][0] == name:
            result[-1] = (name, result[-1][1] + token.data)
        elif name == "Character":
            result.append((name, token.data))
        else:
            result.append((name, repr(token)))
    return result


@pytest.mark.slow
@pytest.mark.parametrize("seed", [1, 2])
def test_large_pages_in_chunks(seed):
    bench = _bench_pages()
    for text in (
        large_page(),
        bench.synthetic_page(200_000),
        bench.content_page(200_000),
    ):
        expected = dom.parse(text).outer_html
        for sizes in (ones(), random_sizes(seed), whole()):
            assert streamed(cut(text, sizes)).outer_html == expected


@pytest.mark.parametrize(
    "data",
    [
        b"\xef\xbb\xbf<p>\xc3\xa9",
        "<p>\u00e9".encode("utf-16"),
        b"<meta charset=koi8-r><p>\xc1",
        b"<p>x" + b" " * 1100 + b"</p><meta charset=koi8-r><p>\xc1</p>",
        b'<meta charset=iso-2022-jp><p>\x1b$B$"\x1b(B',
        b"<p>\x93q\x94",
        b"",
        b"<",
    ],
)
def test_bytes_in_chunks(data):
    expected = dom.parse_bytes(data)
    for sizes in (ones(), random_sizes(3), whole()):
        document = streamed([b"", *cut(data, sizes)])
        assert document.outer_html == expected.outer_html
        assert document.character_set == expected.character_set


def test_the_document_is_kept_when_the_encoding_changes():
    parser = dom.Parser()
    document = parser.document
    parser.feed_bytes(b"<p>x" + b" " * 1100)
    assert document.query_selector("p") is not None
    parser.feed_bytes(b"</p><meta charset=koi8-r><p>\xc1</p>")
    parser.close()
    assert parser.document is document
    assert document.character_set == "KOI8-R"
    assert document.query_selector_all("p")[-1].text_content == "\u0430"


def test_the_prescan_waits_for_its_bytes():
    parser = dom.Parser()
    parser.feed_bytes(b"<p>hello</p>")
    assert parser.document.child_nodes == []
    parser.close()
    assert parser.document.query_selector("p").text_content == "hello"


def test_a_certain_encoding_starts_at_once():
    parser = dom.Parser(transport_encoding="utf-8")
    parser.feed_bytes(b"<p>hello</p>")
    assert parser.document.query_selector("p").text_content == "hello"


def test_the_document_grows_with_the_input():
    parser = dom.Parser()
    parser.feed("<!DOCTYPE html><p>one <b>tw")
    assert parser.document.query_selector("p").text_content == "one tw"
    parser.feed("o</b> three")
    assert parser.document.query_selector("p").text_content == "one two three"
    parser.close()


def test_misuse():
    parser = dom.Parser()
    parser.feed("a")
    with pytest.raises(TypeError):
        parser.feed_bytes(b"b")
    with pytest.raises(TypeError):
        parser.feed(b"b")
    parser.close()
    parser.close()
    with pytest.raises(dom.InvalidStateError):
        parser.feed("c")
    with pytest.raises(ValueError, match="nope"):
        dom.Parser(default_encoding="nope")


@pytest.mark.parametrize("error", [RuntimeError, KeyboardInterrupt])
def test_a_stopped_parser_stays_stopped(make_events, every_report, error):
    all_events = make_events()
    _feed_all(all_events)
    for n in range(1, len(all_events.events) + 1):
        events = make_events(n, error)
        parser = dom.Parser(progress=events)
        with pytest.raises(error) as caught:
            _feed(parser)
        assert caught.value is events.raised
        assert len(events.events) == n
        with pytest.raises(dom.InvalidStateError):
            parser.close()


def _feed(parser):
    for chunk in (b"<p>x" + b" " * 1100, b"</p><meta charset=koi8-r>", b"<p>y</p>"):
        parser.feed_bytes(chunk)
    parser.close()


def _feed_all(events):
    _feed(dom.Parser(progress=events))
    events.finish()


def test_progress_counts_the_characters(make_events, every_report):
    events = make_events()
    parser = dom.Parser(progress=events)
    for chunk in cut("<p>abc</p>" * 30, iter([7] * 100)):
        parser.feed(chunk)
    parser.close()
    events.finish()
    assert events.summary() == [
        ("start", "parse-document", None),
        ("end", "parse-document", None),
    ]
    done = [e.done for e in events.events if e.phase == "step"]
    assert done == sorted(done)
    assert done[-1] == 300
