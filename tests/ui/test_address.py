"""What typed text becomes: ``ui.dump._target``, used by every front end."""

from __future__ import annotations

import pytest

from fastenough.ui.dump import _target


@pytest.fixture(autouse=True)
def empty_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


@pytest.mark.parametrize(
    "source",
    [
        "https://example.com/",
        "HTTP://example.com",
        "http:foo",
        "file:///nowhere",
        "about:blank",
        "data:text/html,<p>a b</p>",
        "mailto:someone@example.com",  # not opened, but not a host either
        "javascript:void(0)",
    ],
)
def test_a_scheme_is_used_as_written(source):
    assert _target(source) == source


@pytest.mark.parametrize(
    "source",
    [
        "example.com",
        "example.com/",
        "example.com/a?b",
        "example.com?q=1",
        "example.com#top",
        "example.com:8443/x",
        "www.example.co.uk",
        "example.com.",
        "bücher.de",
        "пример.рф",
        "xn--bcher-kva.de",
        "a_b.example.com",
    ],
)
def test_a_host_gets_https(source):
    assert _target(source) == f"https://{source}"


@pytest.mark.parametrize(
    "source",
    [
        "localhost",
        "localhost:8000",
        "localhost/a",
        "LocalHost:80",
        "app.localhost:3000",
        "127.0.0.1",
        "127.0.0.1:8000/x",
        "192.168.1.1",
        "[::1]",
        "[::1]:8080",
        "[2001:db8::1]/a",
    ],
)
def test_localhost_and_ip_addresses_get_http(source):
    assert _target(source) == f"http://{source}"


@pytest.mark.parametrize(
    "source",
    [
        "example",
        "two words",
        "what is example.com",
        "example.com/a b",
        "1.5",
        "1.2.3",
        "999.1.1.1",
        "example..com",
        "-a.com",
        "a-.com",
        "example.com:99999",
        "[::g]",
        "user@example.com",
        "devbox:8000",
        "devbox:8000/x",
        "/nowhere/at/all",
        "./example.com",
        "../example.com",
        "~/example.com",
        "~nobody-at-all/x.com",
    ],
)
def test_anything_else_is_an_error(source):
    with pytest.raises(ValueError, match="type a URL or a file path"):
        _target(source)


def test_an_existing_file_wins_over_a_host_name(empty_directory):
    for name in ("example.com", "localhost", "with space.html"):
        (empty_directory / name).write_text("x")
        assert _target(name) == (empty_directory / name).as_uri()
        assert _target(f"./{name}") == (empty_directory / name).as_uri()
    assert _target("~/example.com") == (empty_directory / "example.com").as_uri()
    assert _target(str(empty_directory)) == empty_directory.as_uri()


@pytest.mark.parametrize("name", ["page.htm", "index.HTML", "notes.txt", "a.b.png"])
def test_a_missing_file_name_is_a_missing_file(name):
    # A file ending that is no top-level domain: a typo of a file, not a host.
    with pytest.raises(ValueError, match=f"no such file: {name}"):
        _target(name)


@pytest.mark.parametrize(
    ("source", "url"),
    [
        ("readme.md", "https://readme.md"),  # .md, .py, .sh, .zip are domains
        ("example.py", "https://example.py"),
        ("site.html/x", "https://site.html/x"),  # with a path it is an address
        ("files.example.com", "https://files.example.com"),
    ],
)
def test_domain_endings_and_paths_stay_addresses(source, url):
    assert _target(source) == url
