import pytest

from fastenough import browser, ui


@pytest.fixture
def fake_launch(monkeypatch):
    """Replace ``ui.launch`` with one that records what it was asked to do."""
    calls = []
    monkeypatch.setattr(
        ui, "launch", lambda url=None, name=None: calls.append((url, name)) or 0
    )
    return calls


def test_runs_the_platform_shell(fake_launch):
    assert browser.main([]) == 0
    assert fake_launch == [(None, None)]


def test_opens_the_given_url(fake_launch):
    browser.main(["https://example.com"])

    assert fake_launch == [("https://example.com", None)]


def test_shell_option(fake_launch):
    browser.main(["--shell", "terminal"])

    assert fake_launch == [(None, "terminal")]


def test_rejects_unknown_shell(capsys):
    with pytest.raises(SystemExit) as exc:
        browser.main(["--shell", "qt"])

    assert exc.value.code == 2
    assert "invalid choice: 'qt'" in capsys.readouterr().err


def test_reports_unavailable_shell(monkeypatch, capsys):
    def launch(url=None, name=None):
        raise ui.ShellUnavailableError("no shell can run here (terminal: no tty)")

    monkeypatch.setattr(ui, "launch", launch)

    with pytest.raises(SystemExit) as exc:
        browser.main([])

    assert exc.value.code == 2
    assert "error: no shell can run here (terminal: no tty)" in capsys.readouterr().err


def test_list_shells(monkeypatch, capsys, fake_launch):
    monkeypatch.setattr(
        ui,
        "probe_shells",
        lambda: [("gnome", "PyGObject is not installed"), ("terminal", None)],
    )

    assert browser.main(["--list-shells"]) == 0
    assert capsys.readouterr().out == (
        "gnome     PyGObject is not installed\nterminal  ok\n"
    )
    assert fake_launch == []


def test_unimplemented_shell_says_so(monkeypatch, capsys):
    monkeypatch.setattr(ui.load_shell("terminal"), "probe", lambda: None)

    assert browser.main(["--shell", "terminal"]) == 1
    assert "terminal shell is not implemented yet" in capsys.readouterr().err


def test_list_shells_runs_for_real(capsys):
    # Real probes: no toolkit is needed to list shells.
    assert browser.main(["--list-shells"]) == 0
    names = [line.split()[0] for line in capsys.readouterr().out.splitlines()]
    assert sorted(names) == sorted(ui.installed_shells())
