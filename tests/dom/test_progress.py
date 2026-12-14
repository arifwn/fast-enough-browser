"""Tests of the progress reports of ``dom.parse`` and ``dom.parse_bytes``."""

import pytest

from fastenough import dom
from fastenough.utils.progress import ProgressCancelled

HTML = "<!DOCTYPE html><title>t</title><table><b>x<tr><td>y</table><svg><![CDATA[z]]>"
# The declaration is past the 1024 bytes the prescan reads, so it is found by
# the parser, which starts again.
LATE_META = b"<p>x" + b" " * 1100 + b"</p><meta charset=koi8-r><p>\xc1</p>"


def test_parse_reports_characters(make_events, every_report):
    events = make_events()
    document = dom.parse(HTML, progress=events)
    assert document.outer_html == dom.parse(HTML).outer_html
    assert events.finish()[0].total == len(HTML)
    assert events.summary() == [
        ("start", "parse-document", None),
        ("end", "parse-document", None),
    ]
    steps = [e for e in events.events if e.phase == "step"]
    assert len(steps) > 3
    assert steps[-1].done == len(HTML)


def test_parse_bytes_reports_the_second_parse(make_events, every_report):
    events = make_events()
    document = dom.parse_bytes(LATE_META, progress=events)
    assert document.outer_html == dom.parse_bytes(LATE_META).outer_html
    assert document.character_set == "KOI8-R"
    events.finish()
    ends = [e for e in events.events if e.phase == "end"]
    assert [(e.work, e.error, e.total) for e in ends] == [
        ("parse-document", None, len(LATE_META))
    ] * 2
    assert ends[0].id != ends[1].id


@pytest.mark.parametrize("error", [ProgressCancelled, RuntimeError])
def test_cancel_at_every_report(make_events, every_report, error):
    expected = dom.parse_bytes(LATE_META).outer_html
    all_events = make_events()
    dom.parse_bytes(LATE_META, progress=all_events)
    cancelled_in_second = False
    for n in range(1, len(all_events.events) + 1):
        events = make_events(n, error)
        with pytest.raises(error) as caught:
            dom.parse_bytes(LATE_META, progress=events)
        assert caught.value is events.raised
        assert len(events.events) == n
        cancelled_in_second |= sum(e.phase == "start" for e in events.events) == 2
        assert dom.parse_bytes(LATE_META).outer_html == expected
    assert cancelled_in_second
