"""Copy, cut and paste in the Wayland window.

The keys work on what has them: the address, the find bar or the page. A field
is read by a job on its engine's thread, after what was typed before the key,
and the same job clears or fills it, so that no later key comes between: a cut
never takes what was typed after it. A copy's answer comes back to
:meth:`Copying.answer` with the :class:`Want` that asked.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from .._text import clean_text, one_line
from ._clipboard import MAX_CLIPBOARD

if TYPE_CHECKING:
    from .browser import WaylandBrowser

__all__ = ["Copying", "Want"]


@dataclass(frozen=True)
class Want:
    """A copy or cut under way: the tag its field comes back with."""

    action: str  # "copy", "cut", or "address" (the selection, else the address)
    serial: int = 0  # of the key
    clears: bool = False  # the field may be cleared once it is read
    selected: str = ""  # the selected text, read with the field
    url: str = ""  # what "address" copies without a selection


class Copying:
    """The clipboard shortcuts of ``browser``."""

    def __init__(self, browser: WaylandBrowser) -> None:
        self.browser = browser

    def key(self, name: str, control: bool, alt: bool, shift: bool) -> bool:
        """Whether the key was a clipboard shortcut, which is then done."""
        browser = self.browser
        letter = name.lower()
        if alt:
            return False
        if control and shift and letter == "c":
            # From anywhere, an open list too.
            if browser.popup is not None:
                self.copy(browser.url)
            else:
                self._take("address")
        elif browser.popup is not None:
            return False
        elif control and not shift and letter in ("c", "x"):
            self._take("copy" if letter == "c" else "cut")
        elif (control and not shift and letter == "v") or (
            shift and not control and name in ("Insert", "KP_Insert")
        ):
            self._paste()
        else:
            return False
        return True

    def take(self, action: str) -> None:
        """``copy`` or ``cut`` the focused field's or the page's selection."""
        self._take(action)

    def paste(self) -> None:
        """Paste into what has the keys."""
        self._paste()

    def copy(
        self, text: str, message: str = "Copied", serial: int | None = None
    ) -> bool:
        """Put ``text`` on the clipboard and say ``message``; whether all of it
        is there. ``serial`` is that of the input that asked, or the latest."""
        browser = self.browser
        display = browser.display
        if serial is None:
            serial = display.seat.input_serial
        text = clean_text(text)
        if not text:
            browser.say("Nothing to copy")
            return False
        if serial is None or not display.clipboard.set_text(text, serial):
            browser.say("There is no clipboard")
            return False
        if len(text.encode("utf-8", "replace")) > MAX_CLIPBOARD:
            browser.say(f"Copied the first {MAX_CLIPBOARD // 1024} KiB")
            return False
        browser.say(message)
        return True

    def _job(self, target: str, job: Callable[[Any, Any], None]) -> None:
        """Run ``job(worker, page)`` on the thread of ``target``'s engine."""
        if target == "page":
            worker = self.browser.tab.worker
            worker.post(worker.run_job, lambda: job(worker, worker.navigator.page))
        else:
            worker = self.browser.controls_worker
            worker.post(worker.run_job, lambda: job(worker, worker.page))

    def _take(self, action: str) -> None:
        browser = self.browser
        target = browser.focus
        serial = browser.display.seat.input_serial
        clears = (
            action == "cut"
            and serial is not None
            and browser.display.clipboard.available
        )
        if clears and target != "page":
            # The next letter is typed into the emptied field, not over it.
            browser._select("address" if target == "address" else "query", False)
        want = Want(action, serial or 0, clears, url=browser.url)
        tab = browser.tab
        answer = "on_page_reaction" if target == "page" else "on_controls_reaction"

        def take(worker: Any, page: Any) -> None:
            reaction = None if page is None else page.update_elements([])
            selected = ""
            if reaction is not None and reaction["selection"]:
                selected = page.selected_text()
            worker.deliver(answer, reaction, replace(want, selected=selected))
            focus = None if reaction is None else reaction["focus"]
            # A selection is cut alone, else the whole field.
            part = bool(selected) and focus is not None and focus["value"] is not None
            if want.clears and (_fits(selected) if part else _can_cut(focus)):
                # An "edit" makes an emptied find bar search again.
                field = "address" if target == "address" else "query"
                tag = None if target == "page" else ("edit", tab, field)
                method = "delete_selection" if part else "clear_field"
                worker.input(method, (), {}, tag)

        self._job(target, take)

    def _paste(self) -> None:
        browser = self.browser
        target, url, tab = browser.focus, browser.url, browser.tab

        def pasted(text: str | None, cut: bool) -> None:
            # Dropped when the keys or the page went elsewhere meanwhile.
            if browser.closing or browser.focus != target or browser.tab is not tab:
                return
            if target == "page" and browser.url != url:
                return
            text = clean_text(text or "")
            if not text:
                return
            if target == "page":
                self._paste_into_page(text, cut)
                return
            # The address may have been wrapped over lines; a query may not.
            text = text.replace("\n", "") if target == "address" else one_line(text)
            if text:
                browser._field_key("", text, False)
                if cut:
                    browser.say(f"Pasted {len(text)} characters")

        browser.display.clipboard.request_text(pasted)

    def _paste_into_page(self, text: str, cut: bool) -> None:
        def paste(worker: Any, page: Any) -> None:
            focus = None if page is None else page.update_elements([])["focus"]
            # Only a field takes it: a space would press a button.
            if focus is None or focus["value"] is None:
                return
            line = text if focus["tag"] == "textarea" else one_line(text)
            if line:
                worker.input("text", (line,), {}, None)
                if cut:
                    worker.deliver("on_message", f"Pasted {len(line)} characters")

        self._job("page", paste)

    def answer(self, reaction: dict[str, Any] | None, want: Want) -> None:
        """The focused field or link, to be copied."""
        focus = None if reaction is None else reaction["focus"]
        field = focus is not None and focus["value"] is not None
        if want.selected and (want.action != "cut" or field):
            # A no-break space is copied as a space, as in Chrome.
            self.copy(want.selected.replace("\xa0", " "), serial=want.serial)
        elif want.action == "address":
            self.copy(want.url, serial=want.serial)
        elif want.action == "copy" and focus is not None and focus["link"]:
            self.copy(focus["link"], "Copied link address", want.serial)
        elif focus is None or focus["value"] is None or focus["type"] == "password":
            self.browser.say("Nothing to copy")
        else:
            self.copy(focus["value"], serial=want.serial)


def _can_cut(focus: dict[str, Any] | None) -> bool:
    """Whether all of the focused field's value will be on the clipboard."""
    if focus is None or focus["value"] is None or focus["type"] == "password":
        return False
    return _fits(focus["value"])


def _fits(text: str) -> bool:
    """Whether all of ``text`` will be on the clipboard."""
    text = clean_text(text)
    return bool(text) and len(text.encode("utf-8", "replace")) <= MAX_CLIPBOARD
