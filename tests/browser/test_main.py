import types

import pytest

from fastenough import browser, ui


@pytest.fixture
def fake_shell(monkeypatch):
    """Replace shell selection with a shell that records what it was asked to do."""
    shell = types.SimpleNamespace(selected=None, opened=[])
    shell.run = lambda url: shell.opened.append(url) or 0

    def select(name=None):
        shell.selected = name
        return shell

    monkeypatch.setattr(ui, "select_shell", select)
    return shell


def test_runs_the_platform_shell(fake_shell):
    assert browser.main([]) == 0
    assert fake_shell.selected is None
    assert fake_shell.opened == [None]


def test_opens_the_given_url(fake_shell):
    browser.main(["https://example.com"])

    assert fake_shell.opened == ["https://example.com"]


def test_shell_option(fake_shell):
    browser.main(["--shell", "terminal"])

    assert fake_shell.selected == "terminal"


def test_rejects_unknown_shell(capsys):
    with pytest.raises(SystemExit) as exc:
        browser.main(["--shell", "qt"])

    assert exc.value.code == 2
    assert "invalid choice: 'qt'" in capsys.readouterr().err


def test_reports_unavailable_shell(monkeypatch, capsys):
    def select(name=None):
        raise ui.ShellUnavailableError("no shell can run here (tried: terminal)")

    monkeypatch.setattr(ui, "select_shell", select)

    with pytest.raises(SystemExit) as exc:
        browser.main([])

    assert exc.value.code == 2
    assert "error: no shell can run here (tried: terminal)" in capsys.readouterr().err


def test_unimplemented_shell_says_so(monkeypatch, capsys):
    monkeypatch.setattr(ui.load_shell("terminal"), "available", lambda: True)

    assert browser.main(["--shell", "terminal"]) == 1
    assert "terminal shell is not implemented yet" in capsys.readouterr().err
