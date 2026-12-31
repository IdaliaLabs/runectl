"""Capability benchmark (`b`).

Runs the real `runectl bench run` in the foreground with the TUI suspended;
the bench report is a scrolling terminal stream with nothing structured to parse.
"""

from __future__ import annotations

import sys

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, Static

from runectl.cli.tui.models import model_options, preferred_model
from runectl.cli.tui.proc import run_foreground


class BenchScreen(ModalScreen[None]):
    DEFAULT_CSS = """
    BenchScreen {
        align: center middle;
    }
    #bench-box {
        width: 84;
        border: round $primary;
        background: $surface;
        padding: 1 2;
        max-width: 95%;
        max-height: 95%;
        height: auto;
    }
    BenchScreen .title { text-style: bold; }
    BenchScreen .hint { color: $text-muted; }
    BenchScreen Horizontal { height: auto; }
    BenchScreen Label { width: 24; }
    BenchScreen Input, BenchScreen Select { width: 1fr; }
    #bench-hint { margin: 1 0; }
    #bench-footer { margin-top: 1; }
    #bench-footer Button { margin-right: 1; width: auto; min-width: 10; }
    """

    BINDINGS = [("escape", "dismiss", "Close")]

    def compose(self) -> ComposeResult:
        options = model_options()
        preferred = preferred_model(options)

        with VerticalScroll(id="bench-box"):
            yield Static("Bench suite", classes="title")
            yield Static(
                "Output goes to the terminal; the TUI resumes afterwards.",
                classes="hint",
                id="bench-hint",
            )
            with Horizontal():
                yield Label("Suite path")
                yield Input(value="bench/practice", id="suite", compact=True)
            with Horizontal():
                yield Label("Model")
                yield Select(options, value=preferred, id="model", allow_blank=False, compact=True)
            with Horizontal():
                yield Label("Max total cost (USD)")
                yield Input(
                    value="0", placeholder="0 disables the limit", id="max-total-cost", compact=True
                )
            with Horizontal(id="bench-footer"):
                yield Button("Run", id="run", variant="primary", compact=True)
                yield Button("Close", id="close", compact=True)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "close":
            self.dismiss(None)
        elif event.button.id == "run":
            self._run()

    def _run(self) -> None:
        suite = self.query_one("#suite", Input).value.strip() or "bench/practice"
        model = self.query_one("#model", Select).value
        max_total_cost = self.query_one("#max-total-cost", Input).value.strip() or "0"
        if not model:
            return
        argv = [
            sys.executable, "-m", "runectl", "bench", "run",
            "--suite", suite, "--model", str(model), "--max-total-cost", max_total_cost,
        ]
        with self.app.suspend():
            run_foreground(argv)
        self.dismiss(None)
