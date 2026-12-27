"""The window's menu: what its items are.

An item is a plain dict the list in the controls shows: ``label``, ``hint``,
``selected`` (where the highlight starts), ``disabled`` and what choosing it
does: ``do`` (run and close), ``submenu`` (open that list) or ``back``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .._downloads import RUNNING, state_text
from .._saving import CHOICES

__all__ = ["ZOOMS", "items", "zoom_step"]

ZOOMS = (0.5, 0.67, 0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0)


_MORE, _BACK = "\u203a", "\u2039"  # single angle quotation marks
_CHOSEN = "\u2713"


def zoom_step(zoom: float, step: int) -> float:
    """The zoom level ``step`` places above or below ``zoom``."""
    at = min(range(len(ZOOMS)), key=lambda i: abs(ZOOMS[i] - zoom))
    return ZOOMS[max(0, min(at + step, len(ZOOMS) - 1))]


def _item(label: str, hint: str = "", **action: Any) -> dict[str, Any]:
    disabled = action.pop("disabled", False)
    return {
        "label": label,
        "hint": hint,
        "selected": False,
        "disabled": disabled,
        "group": None,
        "do": None,
        "submenu": None,
        "back": False,
        **action,
    }


def items(browser: Any, name: str) -> list[dict[str, Any]]:
    """The items of list ``name``: ``"main"``, ``"zoom"``, ``"scheme"``,
    ``"fonts"``, ``"animations"``, ``"save"`` (from the main menu),
    ``"save-now"`` (from Ctrl+S), ``"downloads"`` or ``"download:ID"``.
    ``browser`` is the :class:`WaylandBrowser`."""
    if name.startswith("download"):
        return _download_items(browser, name)
    tab = browser.tab
    zoom = f"{round(tab.zoom * 100)}%"
    if name == "main":
        url = tab.url
        return [
            _item("New tab", "Ctrl+T", do=browser.new_tab),
            _item("Close tab", "Ctrl+W", do=browser.close_tab),
            _item(
                "Reload",
                "Ctrl+R",
                do=lambda: browser.command("reload"),
                disabled=not url,
            ),
            _item("Find in page", "Ctrl+F", do=browser.open_find, disabled=not url),
            _item(
                "Copy address",
                do=lambda: browser.copy_text(tab.url),
                disabled=not url,
            ),
            _item("Zoom", f"{zoom}  {_MORE}", submenu="zoom"),
            _item(
                "Color scheme",
                f"{browser.color_scheme.title()}  {_MORE}",
                submenu="scheme",
            ),
            _item("Fonts", f"{_FONTS[browser.fonts]}  {_MORE}", submenu="fonts"),
            _item(
                "Animations",
                f"{'Pause' if browser.paused else 'Play'}  {_MORE}",
                submenu="animations",
            ),
            _item("Help", do=browser.open_help),
            _item("Save page as", f"Ctrl+S  {_MORE}", submenu="save", disabled=not url),
            _item("Downloads", f"Ctrl+J  {_MORE}", submenu="downloads"),
            _item("Quit", "Ctrl+Q", do=browser.request_quit),
        ]
    found: list[dict[str, Any]]
    if name == "zoom":
        found = [
            _item(f"{_BACK} Zoom", zoom, back=True),
            _item("Zoom in", "Ctrl++", do=_zoom(browser, 1)),
            _item("Zoom out", "Ctrl+-", do=_zoom(browser, -1)),
            _item("Actual size", "Ctrl+0", do=_zoom(browser, 0)),
        ]
        for item in found[1:]:
            item["stay"] = True
    elif name in ("save", "save-now"):
        back = name == "save"
        title = f"{_BACK} Save page as" if back else "Save page as"
        found = [_item(title, back=back, disabled=not back)]
        for value, label in CHOICES.items():
            found.append(
                _item(
                    label,
                    _CHOSEN if value == browser.save_choice else "",
                    do=_setter(browser.save_page, value),
                )
            )
    elif name == "scheme":
        found = [_item(f"{_BACK} Color scheme", back=True)]
        for value in ("light", "dark"):
            found.append(
                _item(
                    value.title(),
                    _CHOSEN if value == browser.color_scheme else "",
                    do=_setter(browser.set_color_scheme, value),
                )
            )
    elif name == "animations":
        found = [_item(f"{_BACK} Animations", back=True)]
        for value in ("play", "pause"):
            found.append(
                _item(
                    value.title(),
                    _CHOSEN if (value == "pause") == browser.paused else "",
                    do=_setter(browser.set_animations, value),
                )
            )
    else:
        found = [_item(f"{_BACK} Fonts", back=True)]
        for value, label in _FONTS.items():
            found.append(
                _item(
                    label,
                    _CHOSEN if value == browser.fonts else "",
                    do=_setter(browser.set_fonts, value),
                )
            )
        if tab.fonts is not None and tab.fonts != browser.fonts:
            found.append(_item("Reload to apply", do=lambda: browser.command("reload")))
    return found


def _download_items(browser: Any, name: str) -> list[dict[str, Any]]:
    """The downloads, the newest first, or what can be done with one."""
    downloads = browser.downloads.list()
    if name == "downloads":
        found = [_item("Downloads", disabled=True)]
        for download in reversed(downloads):
            number = download["id"]
            found.append(
                _item(
                    download["name"],
                    state_text(download),
                    submenu=f"download:{number}",
                )
            )
        if not downloads:
            found.append(_item("Nothing downloaded yet", disabled=True))
        return found
    number = int(name.partition(":")[2])
    chosen = next((d for d in downloads if d["id"] == number), None)
    if chosen is None:
        return [_item(f"{_BACK} Downloads", back=True)]
    state = chosen["state"]
    path = chosen["path"]

    def act(command: Callable[[int], bool]) -> Callable[[], None]:
        def run() -> None:
            command(number)
            browser.show_downloads()
            browser.open_menu("downloads")

        return run

    saved = chosen["page"]  # a saved page is never asked for again

    def pause() -> None:
        if state == "paused":
            browser.downloads.resume(number)
        elif not browser.downloads.pause(number):
            browser.say("A form's answer cannot be paused")
        browser.show_downloads()
        browser.open_menu("downloads")

    return [
        _item(f"{_BACK} {chosen['name']}", state_text(chosen), back=True),
        _item(
            "Cancel",
            do=act(browser.downloads.cancel),
            disabled=state not in (*RUNNING, "paused", "failed"),
        ),
        _item(
            "Resume" if state == "paused" else "Pause",
            do=pause,
            disabled=saved or state not in (*RUNNING, "paused"),
        ),
        _item(
            "Retry",
            do=act(browser.downloads.retry),
            disabled=saved or state not in ("failed", "cancelled"),
        ),
        _item(
            "Remove from list",
            do=act(browser.downloads.remove),
            disabled=state in RUNNING,
        ),
        _item(
            "Copy path",
            do=lambda: browser.copy_text(path),
            disabled=path is None
            or state in ("cancelled", "paused")
            or chosen["deleted"],
        ),
    ]


_FONTS = {"system": "Installed", "bitmap": "Built-in bitmap"}


def _setter(function: Callable[[str], None], value: str) -> Callable[[], None]:
    return lambda: function(value)


def _zoom(browser: Any, step: int) -> Callable[[], None]:
    return lambda: browser.zoom(step)
