"""The rules of the context menu's items (``ui/_context.py``, ADR 0048)."""

from __future__ import annotations

import pytest

from fastenough.driver import Navigator
from fastenough.net import Session
from fastenough.ui._context import act, entries


class Saved:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def start(self, url, *, referrer=None, filename=None):
        self.calls.append((url, referrer, filename))


class Page:
    def __init__(self, url: str) -> None:
        self.url = url

    def context_url(self, which):
        return self.url


def _found(kind, url, **extra):
    scheme = url.partition(":")[0].lower()
    target = {"url": url, "scheme": scheme, "text": "", "download": None} | extra
    return {
        "link": target if kind == "link" else None,
        "image": target if kind == "image" else None,
        "field": None,
        "on_selection": False,
    }


@pytest.fixture
def navigator():
    navigator = Navigator(Session(), lambda *args: None)
    yield navigator
    navigator.close()


def enabled(found, navigator, opener):
    return {
        e.label for e in entries(found, navigator, opener) if e.action and e.enabled
    }


@pytest.mark.parametrize("kind", ["link", "image"])
def test_a_web_page_may_not_reach_a_local_file(navigator, kind):
    found = _found(kind, "file:///etc/passwd")
    web, saved = "http://h/page", Saved()
    assert enabled(found, navigator, web) == set()
    for verb in ("open", "save", "copy"):
        done, value = act(f"{verb}-{kind}", found, None, navigator, web, saved)
        assert done == "say"
        assert "local file" in value
    assert saved.calls == []
    # A local page may.
    local = "file:///tmp/page.html"
    assert len(enabled(found, navigator, local)) == 3
    done, request = act(f"open-{kind}", found, None, navigator, local, saved)
    assert done == "open"
    assert request["url"] == "file:///etc/passwd"
    assert request["referrer"] == local
    act(f"save-{kind}", found, None, navigator, local, saved)
    assert saved.calls == [("file:///etc/passwd", local, None)]


@pytest.mark.parametrize("url", ["javascript:alert(1)", "mailto:a@b.c", "weird:x"])
def test_an_address_a_web_page_cannot_go_to_can_be_copied(navigator, url):
    found, web = _found("link", url), "http://h/"
    assert enabled(found, navigator, web) == {"Copy link address"}
    assert act("copy-link", found, None, navigator, web, Saved()) == ("copy", url)


def test_a_url_that_was_cut_is_asked_of_the_page(navigator):
    data = "data:image/png;base64," + "A" * 70_000
    found = _found("image", data)
    found["image"]["url"] = None  # too long to be sent
    saved = Saved()
    page = Page(data)
    assert act("copy-image", found, page, navigator, "http://h/", saved) == (
        "copy",
        data,
    )
    act("save-image", found, page, navigator, "http://h/", saved)
    assert saved.calls == [(data, "http://h/", "download.png")]
    # An engine that answers with something else is judged by what it says.
    lied = Page("file:///etc/passwd")
    done, _ = act("save-image", found, lied, navigator, "http://h/", saved)
    assert done == "say"
    assert len(saved.calls) == 1


def test_a_download_link_keeps_its_name(navigator):
    found = _found("link", "http://h/x", download="n.txt")
    saved = Saved()
    act("save-link", found, None, navigator, "http://h/#top", saved)
    assert saved.calls == [("http://h/x", "http://h/", "n.txt")]
