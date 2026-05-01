"""Medusa TUI application root."""
from __future__ import annotations

import asyncio

from textual.app import App
from textual.binding import Binding

from medusa.config import MedusaConfig, load_config
from medusa.tui.runner import RunRequest, SelectionGate, WorkerThread
from medusa.tui.screens.auth import AuthScreen
from medusa.tui.screens.cleanup import CleanupScreen
from medusa.tui.screens.config_view import ConfigViewScreen
from medusa.tui.screens.dashboard import DashboardScreen
from medusa.tui.screens.home import HomeScreen
from medusa.tui.screens.past_runs import PastRunsScreen
from medusa.tui.screens.review import ReviewScreen
from medusa.tui.screens.run_config import RunConfigScreen


CSS = """
Screen { align: center top; }

#home-root, #run-config-root, #auth-root, #past-root,
#config-root, #dash-root, #review-root, #cleanup-root {
    width: 100%;
    height: 100%;
    padding: 1 2;
}

#home-banner { padding: 1 0; }
#home-menu Button { width: 60; margin: 0 0 1 0; }

#dash-root Horizontal { height: auto; }
#dash-root Static { padding: 0 1; }
#activity-log { height: 1fr; border: solid $accent; }

#review-table { height: 1fr; }
#review-status { padding: 0 0 1 0; }
#review-help   { padding: 1 0 0 0; }

#run-detail { border: solid $accent; padding: 1; height: 1fr; }

.cfg-row { height: 3; align: left middle; }
.cfg-row .cfg-label { width: 26; padding: 1 0 0 0; color: $text-muted; }
.cfg-row Input, .cfg-row Select { width: 50; }
.cfg-row Checkbox { width: 50; }
#cfg-status { padding: 0 0 1 0; }

#cleanup-table { height: 1fr; }
#cleanup-status { padding: 0 0 1 0; }
#cleanup-help { padding: 1 0 0 0; }
#cleanup-buttons {
    height: 3;
    align: left middle;
    margin: 1 0;
}
#cleanup-buttons Button { margin: 0 1 0 0; }

_ConfirmTrashModal { align: center middle; }
#confirm-modal {
    width: 70;
    height: auto;
    padding: 1 2;
    border: thick $error 80%;
    background: $surface;
}
#confirm-title  { padding: 0 0 1 0; }
#confirm-body   { padding: 0 0 1 0; }
#confirm-buttons {
    height: 3;
    align: center middle;
    margin: 1 0 0 0;
}
#confirm-buttons Button { margin: 0 1; }
"""


class MedusaApp(App):
    CSS = CSS
    TITLE = "Medusa"
    SUB_TITLE = "Gmail unsubscribe agent"

    BINDINGS = [
        Binding("ctrl+c", "quit", "Quit"),
    ]

    def __init__(self, config: MedusaConfig | None = None):
        super().__init__()
        self.medusa_config = config or load_config()
        self._queue: asyncio.Queue | None = None
        self._gate: SelectionGate | None = None
        self._worker: WorkerThread | None = None

    def on_mount(self) -> None:
        self.install_screen(RunConfigScreen(), name="run_config")
        self.install_screen(AuthScreen(), name="auth")
        self.install_screen(PastRunsScreen(), name="past_runs")
        self.install_screen(ConfigViewScreen(), name="config_view")
        # Cleanup is constructed fresh per push so the session lifecycle is
        # tied to a single visit (start on mount, stop on leave).
        self.push_screen(HomeScreen())

    # ----- run lifecycle -----

    def start_run(self, request: RunRequest) -> None:
        loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue()
        self._gate = SelectionGate(loop=loop, queue=self._queue)
        self._worker = WorkerThread(
            config=self.medusa_config,
            request=request,
            loop=loop,
            queue=self._queue,
            gate=self._gate,
        )
        # Pop the run-config screen and push the dashboard.
        self.pop_screen()
        self.push_screen(DashboardScreen(self._queue))
        self._worker.start()

    def show_review(self, validation, queue) -> None:
        if not self._gate:
            return
        cap = self.medusa_config.caps.max_writes_per_run
        screen = ReviewScreen(validation, queue, write_cap=cap)
        self.push_screen(screen)

    def submit_selection(self, ids: list[str]) -> None:
        if not self._gate:
            return
        self._gate.submit_selection(ids)
        # Return to dashboard so the user can watch commit progress.
        self.pop_screen()

    def action_pop_to_home(self) -> None:
        # Pop until HomeScreen is on top. Textual keeps a default placeholder
        # screen at stack index 0, so HomeScreen lives at index 1 -- popping
        # down to len > 1 would leave only the empty placeholder visible
        # (a black page).
        while not isinstance(self.screen, HomeScreen) and len(self.screen_stack) > 1:
            self.pop_screen()


def run() -> None:
    MedusaApp().run()
