import pytest

from fastenough import ui


@pytest.fixture
def availability(monkeypatch):
    """Set which shells report themselves available: availability({"linux": True})."""

    def set_available(flags):
        for name in ui.SHELLS:
            monkeypatch.setattr(
                ui.load_shell(name), "available", lambda n=name: flags.get(n, False)
            )

    return set_available


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("linux", ("linux", "terminal")),
        ("darwin", ("macos", "terminal")),
        ("win32", ("windows", "terminal")),
        ("cygwin", ("windows", "terminal")),
        ("android", ("android",)),
        ("freebsd14", ("terminal",)),
        ("emscripten", ("terminal",)),
    ],
)
def test_default_shells(platform, expected):
    assert ui.default_shells(platform) == expected


@pytest.mark.parametrize("name", sorted(ui.SHELLS))
def test_every_shell_implements_the_interface(name):
    shell = ui.load_shell(name)

    assert isinstance(shell.available(), bool)
    assert callable(shell.run)


def test_load_unknown_shell_raises():
    with pytest.raises(ValueError, match="unknown shell 'qt'"):
        ui.load_shell("qt")


def test_select_prefers_the_platform_shell(availability):
    availability({"linux": True, "terminal": True})

    assert ui.select_shell(platform="linux") is ui.load_shell("linux")


def test_select_falls_back_to_terminal(availability):
    availability({"terminal": True})  # e.g. an SSH session with no display

    assert ui.select_shell(platform="linux") is ui.load_shell("terminal")


def test_select_raises_when_nothing_is_available(availability):
    availability({})

    with pytest.raises(ui.ShellUnavailableError, match=r"tried: macos, terminal"):
        ui.select_shell(platform="darwin")


def test_select_named_shell(availability):
    availability({"linux": True, "terminal": True})

    assert ui.select_shell("terminal", platform="linux") is ui.load_shell("terminal")


def test_select_named_shell_does_not_fall_back(availability):
    availability({"terminal": True})

    with pytest.raises(
        ui.ShellUnavailableError, match="the windows shell cannot run here"
    ):
        ui.select_shell("windows", platform="linux")


def test_linux_shell_needs_a_display(monkeypatch):
    shell = ui.load_shell("linux")
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert not shell.available()

    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert shell.available()
