"""Provider API keys (`k`).

Presence is a pure in-process read. Setting, removing and checking a key shell
out to the real `runectl keys set|rm|check` (see `proc.py`); the key goes to
`keys set` on stdin, never argv.
"""

from __future__ import annotations

import re
from typing import get_args

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.markup import escape
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static

from runectl.cli.tui.proc import run_once
from runectl.providers.keys import list_keys
from runectl.providers.registry import ProviderName

_PROVIDERS = get_args(ProviderName)
_CHECK_LINE = re.compile(r"^(\w+): (valid|rejected|unreachable)(?: \((.*)\))?$")
_CHECK_STYLE = {"valid": "$success", "rejected": "$error", "unreachable": "$warning"}


class KeysScreen(ModalScreen[None]):
    DEFAULT_CSS = """
    KeysScreen {
        align: center middle;
    }
    #keys-box {
        width: 76;
        border: round $primary;
        background: $surface;
        padding: 1 2;
        max-width: 95%;
        max-height: 95%;
        height: auto;
    }
    KeysScreen .title { text-style: bold; }
    KeysScreen .hint { color: $text-muted; }
    KeysScreen .provider-block { height: auto; margin-top: 1; }
    KeysScreen Horizontal { height: auto; }
    KeysScreen Input { width: 1fr; }
    KeysScreen Button { margin-left: 1; width: auto; min-width: 10; }
    #keys-footer { margin-top: 1; }
    """

    BINDINGS = [("escape", "dismiss", "Close")]

    def __init__(self) -> None:
        super().__init__()
        self._checks: dict[str, str] = {}

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="keys-box"):
            yield Static("API keys", classes="title")
            yield Static(
                "Stored in the OS keyring, or a 0600 file if none is available. "
                "ANTHROPIC_API_KEY, OPENAI_API_KEY and GOOGLE_API_KEY/GEMINI_API_KEY "
                "take precedence.",
                classes="hint",
            )
            for provider in _PROVIDERS:
                with Vertical(classes="provider-block"):
                    yield Static(id=f"status-{provider}")
                    with Horizontal():
                        yield Input(
                            placeholder=f"{provider} key",
                            password=True,
                            compact=True,
                            id=f"input-{provider}",
                        )
                        yield Button("Set", id=f"set-{provider}", variant="primary", compact=True)
                        yield Button("Remove", id=f"rm-{provider}", compact=True)
            yield Static("", id="keys-message")
            with Horizontal(id="keys-footer"):
                yield Button("Check all", id="check-all", compact=True)
                yield Button("Close", id="close", compact=True)

    def on_mount(self) -> None:
        present = list_keys()
        self._refresh_status()
        target = next((p for p in _PROVIDERS if not present.get(p)), _PROVIDERS[0])
        self.query_one(f"#input-{target}", Input).focus()

    def _refresh_status(self) -> None:
        present = list_keys()
        for provider in _PROVIDERS:
            state = "[$success]set[/]" if present.get(provider) else "[dim]not set[/]"
            check = self._checks.get(provider)
            suffix = f"  {check}" if check and present.get(provider) else ""
            self.query_one(f"#status-{provider}", Static).update(f"[b]{provider}[/b]  {state}{suffix}")

    def _show(self, text: str) -> None:
        self.query_one("#keys-message", Static).update(escape(text))

    def _record_checks(self, output: str) -> None:
        for line in output.splitlines():
            match = _CHECK_LINE.match(line.strip())
            if not match:
                continue
            provider, kind, reason = match.groups()
            label = f"{kind}: {reason}" if reason else kind
            self._checks[provider] = f"[{_CHECK_STYLE[kind]}]{escape(label)}[/]"

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id or ""
        if button_id == "close":
            self.dismiss(None)
        elif button_id == "check-all":
            self.run_worker(self._check(None), exclusive=False)
        for provider in _PROVIDERS:
            if button_id == f"set-{provider}":
                self._start_set(provider)
            elif button_id == f"rm-{provider}":
                self.run_worker(self._rm(provider), exclusive=False)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        input_id = event.input.id or ""
        for provider in _PROVIDERS:
            if input_id == f"input-{provider}":
                self._start_set(provider)

    def _start_set(self, provider: str) -> None:
        value = self.query_one(f"#input-{provider}", Input).value.strip()
        if not value:
            self._show("Enter a key first.")
            return
        self.run_worker(self._set(provider, value), exclusive=False)

    async def _set(self, provider: str, value: str) -> None:
        exit_code, output = await run_once(["keys", "set", provider], input_text=value)
        self._show(output or ("Stored." if exit_code == 0 else "Failed."))
        if exit_code != 0:
            return
        self.query_one(f"#input-{provider}", Input).value = ""
        self._checks.pop(provider, None)
        self._refresh_status()
        await self._check(provider)

    async def _check(self, provider: str | None) -> None:
        self._show("Checking…")
        argv = ["keys", "check", *([provider] if provider else [])]
        exit_code, output = await run_once(argv)
        self._record_checks(output)
        parsed = any(_CHECK_LINE.match(line.strip()) for line in output.splitlines())
        self._show("" if parsed else (output or f"check failed (exit {exit_code})"))
        self._refresh_status()

    async def _rm(self, provider: str) -> None:
        exit_code, output = await run_once(["keys", "rm", provider])
        self._show(output or ("Removed." if exit_code == 0 else "Failed."))
        self._checks.pop(provider, None)
        self._refresh_status()
