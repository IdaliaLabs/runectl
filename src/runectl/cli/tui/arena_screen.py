"""Arena sandbox image (`a`).

Status is a pure in-process read via `arena_build.inspect()`. Building or
loading the image happens only from an explicit button press (D17), by
suspending the TUI and running the real `runectl arena ensure` in the
foreground so its output goes straight to the terminal.
"""

from __future__ import annotations

import sys

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.markup import escape
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Static

from runectl.cli.tui.proc import run_foreground
from runectl.errors import SandboxError
from runectl.sandbox import arena_build


class ArenaScreen(ModalScreen[None]):
    DEFAULT_CSS = """
    ArenaScreen {
        align: center middle;
    }
    #arena-box {
        width: 84;
        border: round $primary;
        background: $surface;
        padding: 1 2;
        max-width: 95%;
        max-height: 95%;
        height: auto;
    }
    ArenaScreen .title { text-style: bold; }
    ArenaScreen .hint { color: $text-muted; }
    ArenaScreen Horizontal { height: auto; }
    ArenaScreen .action Button { width: 22; }
    ArenaScreen .action Static { padding-left: 2; width: 1fr; color: $text-muted; }
    #arena-status { margin: 1 0; }
    #arena-ref-label { margin-top: 1; }
    #arena-footer { margin-top: 1; }
    #arena-footer Button { margin-right: 1; width: auto; min-width: 10; }
    """

    BINDINGS = [("escape", "dismiss", "Close")]

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="arena-box"):
            yield Static("Arena sandbox", classes="title")
            yield Static(id="arena-status")
            with Horizontal(classes="action"):
                yield Button("Build", id="build", variant="primary", compact=True)
                yield Static("Builds locally. Slow; output appears in the terminal.")
            with Horizontal(classes="action"):
                yield Button("Load from file", id="from-file", compact=True)
                yield Static("Loads a docker save tarball from the path below.")
            with Horizontal(classes="action"):
                yield Button("Pull from registry", id="from-registry", compact=True)
                yield Static("Pulls the image reference below and tags it.")
            yield Label("Path or registry reference", id="arena-ref-label")
            yield Input(placeholder="path or registry reference", id="arena-ref", compact=True)
            yield Static("", id="arena-message")
            with Horizontal(id="arena-footer"):
                yield Button("Refresh", id="refresh", compact=True)
                yield Button("Close", id="close", compact=True)

    def on_mount(self) -> None:
        self._refresh_status()

    def _refresh_status(self) -> None:
        status_widget = self.query_one("#arena-status", Static)
        try:
            status = arena_build.inspect()
        except SandboxError as exc:
            status_widget.update(
                f"[$error]{escape(str(exc).strip())}[/]\n"
                "Start Docker Desktop or OrbStack, then reopen this screen."
            )
            return
        if not status.present:
            status_widget.update(f"[$warning]{escape(status.tag)} is not built yet.[/]")
            return
        short_id = (status.image_id or "").removeprefix("sha256:")[:12]
        lines = [f"[b]{escape(status.tag)}[/b]  {short_id}"]
        if status.stale:
            lines.append("[$warning]Stale: rebuild to pick up the current Dockerfile.[/]")
        if status.architecture_mismatch:
            lines.append(
                f"[$error]Built for {escape(str(status.architecture))}, "
                f"expected {escape(status.expected_architecture)}.[/]"
            )
        status_widget.update("\n".join(lines))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "close":
            self.dismiss(None)
        elif button_id == "refresh":
            self._refresh_status()
        elif button_id == "build":
            self._run_ensure(["--build", "--force"])
        elif button_id == "from-file":
            self._run_from_input(["--from-file"])
        elif button_id == "from-registry":
            self._run_from_input(["--from-registry"])

    def _run_from_input(self, flag: list[str]) -> None:
        value = self.query_one("#arena-ref", Input).value.strip()
        if not value:
            self.query_one("#arena-message", Static).update("Enter a path or reference first.")
            return
        self._run_ensure([*flag, value])

    def _run_ensure(self, extra_argv: list[str]) -> None:
        message = self.query_one("#arena-message", Static)
        message.update("Running; see the terminal.")
        with self.app.suspend():
            exit_code = run_foreground(
                [sys.executable, "-m", "runectl", "arena", "ensure", *extra_argv]
            )
        message.update("Done." if exit_code == 0 else f"Exit {exit_code}.")
        self._refresh_status()
