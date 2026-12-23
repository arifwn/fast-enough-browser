"""Tests of script preparation and parser-blocking scripts (ADR 0033)."""

import pytest

from fastenough import dom
from fastenough.utils.progress import ProgressCancelled

URL = "https://example.test/dir/page.html"


def test_without_a_host_scripts_are_not_run_and_the_tree_is_the_same():
    html = (
        "<noscript><p>x</noscript><script>a</script><script src=b></script>"
        "<p>y<script type=module>m</script>"
    )
    parser = dom.Parser()
    parser.feed(html)
    parser.close()
    assert parser.document.outer_html == dom.parse(html).outer_html
    assert parser.blocking_script is None


def test_scripting_needs_opting_in_and_cannot_be_off_with_a_host(script_host):
    with pytest.raises(ValueError, match="scripting"):
        dom.Parser(host=script_host(), scripting=False)


def test_noscript_is_raw_text_only_with_scripting():
    html = "<head><noscript><p>a</noscript></head><body><noscript><b>&amp;</noscript>"
    off = dom.parse(html)
    assert off.query_selector("noscript p") is None
    assert off.query_selector("noscript b") is not None

    parser = dom.Parser(scripting=True)
    parser.feed(html)
    parser.close()
    head_noscript, body_noscript = parser.document.query_selector_all("noscript")
    assert head_noscript.text_content == "<p>a"
    assert body_noscript.text_content == "<b>&amp;"
    # Serialization writes it literally, as the standard says.
    assert head_noscript.outer_html == "<noscript><p>a</noscript>"
    assert body_noscript.inner_html == "<b>&amp;"
    body_noscript.inner_html = "<i>x</i>"
    assert body_noscript.text_content == "<i>x</i>"


def test_the_request_says_what_the_script_is(run_scripted):
    html = (
        "<base href='sub/'>"
        "<script>a</script>"
        "<script type=module>m</script>"
        "<script type=importmap>{}</script>"
        "<script type=speculationrules>{}</script>"
        "<script src='  b.js ' defer async charset=koi8-r></script>"
        "<script src=c.js defer></script>"
        "<script src=d.js></script>"
        "<script type=module src=e.mjs async></script>"
        "<script type=module src=f.mjs nomodule></script>"
        "<script type=' Text/JavaScript '>g</script>"
        "<script language=javascript1.5>h</script>"
    )
    files = {
        f"https://example.test/dir/sub/{name}": name
        for name in ("b.js", "c.js", "d.js", "e.mjs", "f.mjs")
    }
    _, host = run_scripted(html, files=files, url=URL)
    seen = [(s.type, s.mode, s.url, s.external) for s in host.fetched]
    base = "https://example.test/dir/sub/"
    assert seen == [
        ("module", "defer", None, False),
        ("classic", "async", base + "b.js", True),
        ("classic", "defer", base + "c.js", True),
        ("classic", "blocking", base + "d.js", True),
        ("module", "async", base + "e.mjs", True),
        ("module", "defer", base + "f.mjs", True),
    ]
    b = host.fetched[1]
    assert (b.has_async, b.has_defer, b.nomodule, b.charset) == (
        True,
        True,
        False,
        "KOI8-R",
    )
    assert host.fetched[0].charset == "UTF-8"
    assert host.fetched[-1].nomodule
    assert all(s.parser_inserted for s in host.fetched)
    assert host.ran.count("a") == 1
    assert "g" in host.ran
    assert "h" in host.ran


@pytest.mark.parametrize(
    "tag",
    [
        "<script></script>",
        "<script type=text/plain>x</script>",
        "<script type=foo/bar>x</script>",
        "<script language=vbscript>x</script>",
        "<script nomodule>x</script>",
        "<script for=window event=onclick>x</script>",
        "<script for=document event=onload>x</script>",
        "<template><script>x</script></template>",
        "<script>x",
        "<svg><script>x</script></svg>",
    ],
)
def test_elements_that_are_not_run(run_scripted, tag):
    _, host = run_scripted(tag)
    assert host.ran == []
    assert host.fetched == []


def test_an_event_handler_for_window_runs(run_scripted):
    _, host = run_scripted("<script for=' WINDOW ' event='onload()'>x</script>")
    assert host.ran == ["x"]


@pytest.mark.parametrize(
    "tag",
    [
        "<script src=''></script>",
        "<script src='http://[bad'></script>",
        "<script type=importmap src=x></script>",
    ],
)
def test_a_bad_src_fires_error(script_host, tag):
    host = script_host()
    parser = dom.Parser(host=host, url=URL)
    host.parser = parser
    errors = []
    parser.document.add_event_listener("error", errors.append, capture=True)
    parser.feed(tag + "<p>")
    parser.close()
    assert [event.target.local_name for event in errors] == ["script"]
    assert host.fetched == []


def test_a_failed_load_fires_error_and_an_ok_one_load(run_scripted):
    events = []

    def record(event):
        events.append((event.type, event.target.get_attribute("src")))

    parser, host = run_scripted("")
    host2 = type(host)(files={"ok.js": "ok"})
    parser = dom.Parser(host=host2)
    host2.parser = parser
    parser.document.add_event_listener("load", record, capture=True)
    parser.document.add_event_listener("error", record, capture=True)
    parser.feed("<script src=ok.js></script><script src=no.js></script>")
    parser.close()
    assert events == [("load", "ok.js"), ("error", "no.js")]
    assert host2.ran == ["ok"]


def test_the_parser_stops_at_a_blocking_script(script_host):
    host = script_host(hold=True)
    parser = dom.Parser(host=host)
    host.parser = parser
    parser.feed("<p>a</p><script src=x.js></script><p>b</p>")
    document = parser.document
    assert parser.blocking_script is host.fetched[0]
    assert len(document.query_selector_all("p")) == 1
    # More input waits behind the script.
    parser.feed("<p>c</p>")
    parser.close()
    assert len(document.query_selector_all("p")) == 1
    assert document.ready_state == "loading"
    seen = []
    host.scripts["X"] = lambda doc: seen.append(len(doc.query_selector_all("p")))
    host.fetched[0].ready("X")
    assert seen == [1]
    assert parser.blocking_script is None
    assert [p.text_content for p in document.query_selector_all("p")] == list("abc")
    with pytest.raises(dom.InvalidStateError):
        host.fetched[0].ready("X")


def test_a_script_loaded_at_once_does_not_stop_the_parser(run_scripted):
    parser, host = run_scripted("<script src=x></script><p>", files={"x": "X"})
    assert host.ran == ["X"]
    assert parser.blocking_script is None


def test_deferred_scripts_run_in_order_after_parsing(script_host):
    host = script_host(hold=True)
    parser = dom.Parser(host=host)
    host.parser = parser
    order = []
    for name in ("A", "B"):
        host.scripts[name] = lambda doc, name=name: order.append(
            (name, doc.query_selector("p") is not None)
        )
    parser.feed("<script src=a defer></script><script src=b defer></script><p>")
    parser.close()
    a, b = host.fetched
    b.ready("B")
    assert order == []
    a.ready("A")
    assert order == [("A", True), ("B", True)]


def test_an_async_script_runs_when_it_is_ready(script_host):
    host = script_host(hold=True)
    parser = dom.Parser(host=host)
    host.parser = parser
    order = []
    host.scripts["A"] = lambda doc: order.append(doc.query_selector("p") is not None)
    parser.feed("<script src=a async></script>")
    host.fetched[0].ready("A")
    assert order == [False]
    parser.feed("<p>")
    parser.close()


def test_the_mode_does_not_depend_on_where_the_chunks_end(script_host):
    html = (
        "<script src=a></script><p>x</p><script>b</script>"
        "<script src=c defer></script><p>y"
    )
    files = {"a": "A", "c": "C"}
    results = []
    for size in (1, 3, len(html)):
        host = script_host(files=files)
        parser = dom.Parser(host=host)
        host.parser = parser
        for start in range(0, len(html), size):
            parser.feed(html[start : start + size])
        parser.close()
        results.append((host.ran, parser.document.outer_html))
    assert results[0] == results[1] == results[2]
    assert results[0][0] == ["A", "b", "C"]


def test_scripts_may_change_the_tree(run_scripted):
    def move(document):
        script = document.query_selector("script")
        document.query_selector("div").remove()
        script.remove()

    parser, _ = run_scripted("<div>a<script>x</script>b</div>c", {"x": move})
    assert parser.document.outer_html == "<html><head></head><body>c</body></html>"


def test_script_errors_are_reported_and_parsing_goes_on(run_scripted):
    reported = []
    previous = dom.set_exception_reporter(lambda error, context: reported.append(error))
    try:

        def boom(document):
            raise RuntimeError("boom")

        parser, _ = run_scripted("<script>x</script><p>", {"x": boom})
    finally:
        dom.set_exception_reporter(previous)
    assert [str(error) for error in reported] == ["boom"]
    assert parser.document.query_selector("p") is not None


def test_a_late_meta_does_not_restart_once_a_script_ran(script_host):
    host = script_host()
    parser = dom.Parser(host=host)
    host.parser = parser
    parser.feed_bytes(b"<script>x</script><p>" + b" " * 1100)
    parser.feed_bytes(b"<meta charset=koi8-r>\xc1")
    parser.close()
    assert host.ran == ["x"]
    assert parser.document.character_set == "windows-1252"


@pytest.mark.parametrize("error", [ProgressCancelled, RuntimeError])
def test_cancelling_at_every_report_leaves_the_parser_stopped(
    make_events, every_report, script_host, error
):
    html = "<p>a</p><script>x</script><script src=b></script><p>b"

    def run(events):
        host = script_host(files={"b": "B"})
        parser = dom.Parser(host=host, progress=events)
        host.parser = parser
        parser.feed(html)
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


def test_an_error_in_fetch_fails_the_script():
    reported, events = [], []

    class Host:
        def fetch(self, script):
            raise OSError("offline")

        def execute(self, script):
            raise AssertionError("not run")

    previous = dom.set_exception_reporter(lambda error, context: reported.append(error))
    try:
        parser = dom.Parser(host=Host())
        parser.document.add_event_listener("error", events.append, capture=True)
        parser.feed("<script src=a></script><p>")
        parser.close()
    finally:
        dom.set_exception_reporter(previous)
    assert [str(error) for error in reported] == ["offline"]
    assert len(events) == 1
    assert parser.document.query_selector("p") is not None
