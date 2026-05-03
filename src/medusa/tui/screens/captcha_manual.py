"""Modal shown when CapSolver exhausts retries and needs the user to solve manually."""
from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Label

from medusa.browser.captcha import CaptchaInfo


class CaptchaManualScreen(ModalScreen[bool]):
    """Blocks the TUI and instructs the user to solve the CAPTCHA in their browser.

    Dismissed with True  when the user clicks 'Done'.
    Dismissed with False when the user cancels.
    """

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    DEFAULT_CSS = """
    CaptchaManualScreen {
        align: center middle;
    }
    #captcha-modal {
        width: 74;
        height: auto;
        padding: 1 2;
        border: thick $warning 80%;
        background: $surface;
    }
    #captcha-title {
        padding: 0 0 1 0;
        color: $warning;
        text-style: bold;
    }
    #captcha-body  { padding: 0 0 1 0; }
    #captcha-url   { padding: 0 0 1 0; color: $text-muted; }
    #captcha-hint  { padding: 0 0 1 0; color: $text-muted; text-style: italic; }
    #captcha-btns  { height: 3; align: center middle; margin: 1 0 0 0; }
    #captcha-btns Button { margin: 0 1; }
    """

    def __init__(self, info: CaptchaInfo, attempts: int):
        super().__init__()
        self.info = info
        self.attempts = attempts

    def compose(self) -> ComposeResult:
        yield Vertical(
            Label(
                f"⚠  CAPTCHA — manual solving required",
                id="captcha-title",
            ),
            Label(
                f"CapSolver failed [b]{self.attempts}[/b] time(s) to solve "
                f"[b]{self.info.label}[/b] automatically.\n\n"
                "Open the URL below in your browser, solve the CAPTCHA, "
                "then click [b]Done[/b] to resume.",
                id="captcha-body",
                markup=True,
            ),
            Label(self.info.page_url, id="captcha-url"),
            Label(
                "Tip: once solved, any cookies or session tokens your browser\n"
                "acquires will be picked up on the next navigation.",
                id="captcha-hint",
            ),
            Vertical(
                Button("Done — I solved it", id="btn-done",   variant="success"),
                Button("Cancel",             id="btn-cancel", variant="error"),
                id="captcha-btns",
            ),
            id="captcha-modal",
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "btn-done")

    def action_cancel(self) -> None:
        self.dismiss(False)
