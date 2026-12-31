"""Defaults from `runectl config` (`c`).

Current values are read in-process. Only changed fields are written, each via
`runectl config set`, so the CLI's validation is the only validator.
"""

from __future__ import annotations

from typing import get_args

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.markup import escape
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, Static

from runectl.cli.tui.proc import run_once
from runectl.config import DEFAULT_MAX_COST_USD
from runectl.flags.judge import APPROVAL_POLICIES
from runectl.providers.registry import MODEL_REGISTRY, THINKING_LEVELS, ProviderName
from runectl.user_config import (
    default_approval,
    default_max_cost,
    default_model,
    default_thinking,
)

_PROVIDERS = get_args(ProviderName)


def _fmt_cost(value: float | None) -> str:
    """Matches what the Input shows, so an untouched field compares equal."""
    return "" if value is None else f"{value:g}"


class ConfigScreen(ModalScreen[None]):
    DEFAULT_CSS = """
    ConfigScreen {
        align: center middle;
    }
    #config-box {
        width: 84;
        border: round $primary;
        background: $surface;
        padding: 1 2;
        max-width: 95%;
        max-height: 95%;
        height: auto;
    }
    ConfigScreen .title { text-style: bold; }
    ConfigScreen .group { text-style: bold; margin-top: 1; }
    ConfigScreen .hint { color: $text-muted; }
    ConfigScreen Horizontal { height: auto; }
    ConfigScreen Label { width: auto; padding: 0 1 0 0; }
    ConfigScreen Label.second { padding: 0 1; }
    ConfigScreen Select { width: 1fr; }
    ConfigScreen Select.narrow { width: 16; }
    ConfigScreen Input.narrow { width: 12; }
    ConfigScreen Button { margin-right: 1; width: auto; min-width: 10; }
    #config-footer { margin-top: 1; }
    """

    BINDINGS = [("escape", "dismiss", "Close")]

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="config-box"):
            yield Static("Defaults", classes="title")
            yield Static("An explicit flag on a run always overrides these.", classes="hint")
            yield Static("Run defaults", classes="group")
            with Horizontal():
                yield Label("Approval")
                yield Select(
                    [(policy, policy) for policy in APPROVAL_POLICIES],
                    value=default_approval() or Select.NULL,
                    id="run-approval",
                    allow_blank=True,
                    compact=True,
                )
                yield Label("Max cost (USD)", classes="second")
                yield Input(
                    value=_fmt_cost(default_max_cost()),
                    placeholder=f"{DEFAULT_MAX_COST_USD:g}",
                    id="run-max-cost",
                    compact=True,
                    classes="narrow",
                )
            yield Static(
                f"Max cost: 0 means no ceiling; unset means {DEFAULT_MAX_COST_USD:g}.",
                classes="hint",
            )
            for provider in _PROVIDERS:
                options = [
                    (
                        f"{m.id} · ${m.price_in:g}/${m.price_out:g}"
                        + ("  · retired" if m.retired_reason else ""),
                        m.id,
                    )
                    for m in sorted(MODEL_REGISTRY.values(), key=lambda m: m.price_in + m.price_out)
                    if m.provider == provider
                ]
                yield Static(provider, classes="group")
                with Horizontal():
                    yield Label("Model")
                    yield Select(
                        options,
                        value=default_model(provider) or Select.NULL,
                        id=f"model-{provider}",
                        allow_blank=True,
                        compact=True,
                    )
                    yield Label("Thinking", classes="second")
                    yield Select(
                        [(level, level) for level in THINKING_LEVELS],
                        value=default_thinking(provider),
                        id=f"thinking-{provider}",
                        allow_blank=False,
                        compact=True,
                        classes="narrow",
                    )
            yield Static("", id="config-message")
            with Horizontal(id="config-footer"):
                yield Button("Save", id="save", variant="primary", compact=True)
                yield Button("Close", id="close", compact=True)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "close":
            self.dismiss(None)
        elif event.button.id == "save":
            self.run_worker(self._save(), exclusive=False)

    async def _save(self) -> None:
        written = 0
        for provider in _PROVIDERS:
            model_value = self.query_one(f"#model-{provider}", Select).value
            if model_value is not Select.NULL and model_value != default_model(provider):
                await run_once(["config", "set", f"{provider}.model", str(model_value)])
                written += 1
            thinking_value = self.query_one(f"#thinking-{provider}", Select).value
            if thinking_value is not Select.NULL and thinking_value != default_thinking(provider):
                await run_once(["config", "set", f"{provider}.thinking", str(thinking_value)])
                written += 1

        approval_value = self.query_one("#run-approval", Select).value
        if approval_value is not Select.NULL and approval_value != default_approval():
            await run_once(["config", "set", "run.approval", str(approval_value)])
            written += 1
        # Compared as text so a non-numeric entry reaches the CLI and its error surfaces.
        cost_value = self.query_one("#run-max-cost", Input).value.strip()
        if cost_value and cost_value != _fmt_cost(default_max_cost()):
            exit_code, output = await run_once(["config", "set", "run.max_cost", cost_value])
            if exit_code != 0:
                self.query_one("#config-message", Static).update(
                    f"[$error]{escape(output.strip()[:200])}[/]"
                )
                return
            written += 1

        self.query_one("#config-message", Static).update(
            f"Saved {written} change(s)." if written else "Nothing changed."
        )
