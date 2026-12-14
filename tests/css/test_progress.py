"""Tests of the progress reports of ``css``."""

import pytest

from fastenough import css, dom
from fastenough.utils.progress import ProgressCancelled
from fastenough.utils.resource import Resource

SHEETS = {
    "https://x/a.css": "@import 'b.css'; @layer l { a { c: d } @media screen "
    "{ b { x: y; & i { x: z } } } }",
    "https://x/b.css": "p { color: red }",
}
HTML = (
    "<style>@import 'a.css'; @import 'missing.css'; q { color: blue }</style>"
    "<link rel=stylesheet href=a.css><link rel=stylesheet href=missing.css>"
    "<link rel=stylesheet href=wrong.css><link rel=stylesheet href=fails.css>"
)


def load(url):
    if url.endswith("wrong.css"):
        return 42
    if url.endswith("fails.css"):
        raise OSError("no network")
    return SHEETS.get(url)


def dump(sheets):
    return [
        (
            sheet.url,
            sheet.disabled,
            str(sheet.load_error),
            [rule.selector_text for rule in sheet.style_rules()],
        )
        for sheet in sheets
    ]


def collect(progress=None):
    return css.document_stylesheets(
        dom.parse(HTML), url="https://x/", loader=load, progress=progress
    )


def test_works_parents_and_errors(make_events, every_report):
    events = make_events()
    sheets = collect(events)
    assert dump(sheets) == dump(collect())
    events.finish()
    ids = {e.id: (e.work, e.resource) for e in events.events}
    starts = [
        (e.work, e.resource, ids.get(e.parent))
        for e in events.events
        if e.phase == "start"
    ]
    style = ("parse-stylesheet", None)
    a = ("parse-stylesheet", "https://x/a.css")
    assert starts == [
        (*style, None),
        ("fetch", "https://x/a.css", style),
        (*a, style),
        ("fetch", "https://x/b.css", a),
        ("parse-stylesheet", "https://x/b.css", a),
        ("fetch", "https://x/missing.css", style),
        # a.css and b.css come out of the load cache, and are parsed again.
        (*a, None),
        ("parse-stylesheet", "https://x/b.css", a),
        ("fetch", "https://x/wrong.css", None),
        ("fetch", "https://x/fails.css", None),
    ]
    errors = {
        e.resource: e.error for e in events.events if e.phase == "end" and e.error
    }
    assert errors["https://x/missing.css"] is sheets[2].load_error
    assert errors["https://x/wrong.css"] is sheets[3].load_error
    assert errors["https://x/fails.css"] is sheets[4].load_error
    assert isinstance(sheets[3].load_error, TypeError)


def test_rules_are_counted_at_every_depth(make_events, every_report):
    events = make_events()
    text = "@layer a { @media screen { " + "p { x: y } " * 30 + "} }"
    css.parse_stylesheet(text, progress=events)
    steps = [e for e in events.finish() if e.phase == "step"]
    # The syntax parser comes first and says it is still working.
    assert [e.done for e in steps[:10]] == [0] * 10
    assert steps[-1].done == 32
    assert steps[-1].total is None


def test_a_resource_result_is_accepted(make_events):
    events = make_events()
    sheet = css.parse_stylesheet(
        "@import 'r.css';",
        loader=lambda url: Resource(b"p{}", "text/css"),
        progress=events,
    )
    assert sheet.rules[0].stylesheet is not None
    assert not any(e.error for e in events.finish())


def test_a_bug_ends_the_open_work(make_events, monkeypatch):
    from fastenough.css import stylesheet

    def broken(*args, **kwargs):
        raise RuntimeError("bug")

    events = make_events()
    monkeypatch.setattr(stylesheet, "_ends_import_section", broken)
    with pytest.raises(RuntimeError) as caught:
        css.parse_stylesheet(
            "@import 'a.css';", loader=lambda url: "@x;", progress=events
        )
    ends = [e for e in events.finish() if e.work == "parse-stylesheet" and e.error]
    assert [e.error for e in ends] == [caught.value] * 2


@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_cancel_at_every_report(make_events, every_report, error):
    expected = dump(collect())
    all_events = make_events()
    collect(all_events)
    for n in range(1, len(all_events.events) + 1):
        events = make_events(n, error)
        with pytest.raises(error) as caught:
            collect(events)
        assert caught.value is events.raised
        assert len(events.events) == n
    assert dump(collect()) == expected


@pytest.mark.parametrize("error", [ProgressCancelled, KeyboardInterrupt])
def test_a_loader_that_cancels(make_events, error):
    def cancel(url):
        raise error

    events = make_events()
    with pytest.raises(error):
        css.parse_stylesheet("@import 'a.css';", loader=cancel, progress=events)
    assert [(e.phase, e.work) for e in events.events] == [
        ("start", "parse-stylesheet"),
        ("start", "fetch"),
    ]
