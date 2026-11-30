import logging
import sys
import types

import pytest

from fastenough import ui

BUILTIN_SHELLS = ["android", "gnome", "macos", "terminal", "windows"]


@pytest.fixture
def install(monkeypatch):
    """Replace the installed shells with fakes.

    ``install({"gnome": "no display", "terminal": None}, failing={"gnome"})``
    maps each shell to its probe result. Shells in ``failing`` raise
    ``ShellStartupError`` from ``run``. Returns the list of ``(shell, url)``
    runs.
    """
    runs = []

    def install_shells(probes, failing=()):
        modules = {}
        for name, reason in probes.items():
            module = types.ModuleType(f"fake_shell_{name}")
            module.probe = lambda reason=reason: reason
            module.run = lambda url, name=name: _run(name, url)
            monkeypatch.setitem(sys.modules, module.__name__, module)
            modules[name] = module.__name__
        monkeypatch.setattr(ui, "installed_shells", lambda: modules)

        def _run(name, url):
            if name in failing:
                raise ui.ShellStartupError("cannot connect to display")
            runs.append((name, url))
            return 0

        return runs

    return install_shells


def test_builtin_shells_are_registered():
    assert list(ui.installed_shells()) == BUILTIN_SHELLS


@pytest.mark.parametrize("name", BUILTIN_SHELLS)
def test_every_shell_implements_the_interface(name):
    shell = ui.load_shell(name)

    assert shell.probe() is None or isinstance(shell.probe(), str)
    assert callable(shell.run)


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("linux", ("gnome", "terminal")),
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


def test_load_unknown_shell_raises():
    with pytest.raises(ValueError, match="unknown shell 'qt'"):
        ui.load_shell("qt")


def test_probe_reports_missing_and_broken_shells(monkeypatch):
    monkeypatch.setattr(
        ui, "installed_shells", lambda: {"kde": "fastenough_kde_missing"}
    )

    assert ui.probe("gnome") == "not installed"
    assert ui.probe("kde").startswith("cannot be imported: ")


def test_probe_shells_lists_defaults_first(install):
    install({"terminal": None, "gnome": "no display", "kde": None})

    assert ui.probe_shells("linux") == [
        ("gnome", "no display"),
        ("terminal", None),
        ("kde", None),
    ]


def test_launch_prefers_the_platform_shell(install):
    runs = install({"gnome": None, "terminal": None})

    assert ui.launch("https://example.com", platform="linux") == 0
    assert runs == [("gnome", "https://example.com")]


def test_launch_skips_shells_that_cannot_run(install):
    runs = install({"gnome": "no display", "terminal": None})  # e.g. over SSH

    ui.launch(platform="linux")

    assert runs == [("terminal", None)]


def test_launch_falls_back_when_a_shell_fails_to_start(install, caplog):
    runs = install({"gnome": None, "terminal": None}, failing={"gnome"})

    with caplog.at_level(logging.WARNING, logger="fastenough.ui"):
        ui.launch(platform="linux")

    assert runs == [("terminal", None)]
    assert "the gnome shell failed to start: cannot connect to display" in caplog.text


def test_launch_raises_when_nothing_can_run(install):
    install({"macos": "PyObjC is not installed", "terminal": "not a terminal"})

    with pytest.raises(ui.ShellUnavailableError) as exc:
        ui.launch(platform="darwin")

    assert str(exc.value) == (
        "no shell can run here "
        "(macos: PyObjC is not installed; terminal: not a terminal)"
    )


def test_launch_named_shell(install):
    runs = install({"gnome": None, "terminal": None})

    ui.launch(name="terminal", platform="linux")

    assert runs == [("terminal", None)]


def test_launch_named_shell_does_not_fall_back(install):
    runs = install({"gnome": None, "terminal": None}, failing={"gnome"})

    with pytest.raises(
        ui.ShellUnavailableError,
        match=r"the gnome shell cannot run here \(failed to start: cannot connect",
    ):
        ui.launch(name="gnome", platform="linux")
    assert runs == []


@pytest.fixture
def display(monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")


def fake_gi(missing):
    def require_version(namespace, version):
        if (namespace, version) in missing:
            raise ValueError(f"Namespace {namespace} not available")

    return types.SimpleNamespace(require_version=require_version)


def test_gnome_needs_a_display(monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

    assert ui.load_shell("gnome").probe().startswith("no display")


@pytest.mark.usefixtures("display")
def test_gnome_needs_pygobject(monkeypatch):
    monkeypatch.setitem(sys.modules, "gi", None)  # makes `import gi` fail

    assert "pip install fastenough[gnome]" in ui.load_shell("gnome").probe()


@pytest.mark.usefixtures("display")
def test_gnome_needs_gtk4(monkeypatch):
    monkeypatch.setitem(sys.modules, "gi", fake_gi(missing={("Gtk", "4.0")}))

    assert ui.load_shell("gnome").probe().startswith("GTK 4 is not installed")


@pytest.mark.usefixtures("display")
def test_gnome_runs_with_gtk4(monkeypatch):
    monkeypatch.setitem(sys.modules, "gi", fake_gi(missing=()))

    assert ui.load_shell("gnome").probe() is None


def test_macos_needs_pyobjc(monkeypatch):
    monkeypatch.setattr("sys.platform", "darwin")
    monkeypatch.setitem(sys.modules, "AppKit", None)

    assert "pip install fastenough[macos]" in ui.load_shell("macos").probe()


def test_terminal_needs_a_tty(monkeypatch):
    monkeypatch.setattr("sys.stdin", types.SimpleNamespace(isatty=lambda: False))

    assert ui.load_shell("terminal").probe() is not None
