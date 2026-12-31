"""Model registry table (`m`): `runectl models list` as rows. Pure in-process read."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, Static

from runectl.providers.keys import list_keys
from runectl.providers.registry import MODEL_REGISTRY

_COLUMNS = ("id", "provider", "context", "thinking", "$in/1M", "$out/1M", "key", "note")


class ModelsScreen(ModalScreen[None]):
    DEFAULT_CSS = """
    ModelsScreen {
        align: center middle;
    }
    #models-box {
        width: 95%;
        height: 90%;
        border: round $primary;
        background: $surface;
        padding: 1 2;
        max-width: 95%;
        max-height: 95%;
    }
    ModelsScreen .title { text-style: bold; }
    ModelsScreen .hint { color: $text-muted; }
    #models-table { height: 1fr; margin-top: 1; }
    """

    BINDINGS = [("escape", "dismiss", "Close")]

    def compose(self) -> ComposeResult:
        usable = sum(1 for m in MODEL_REGISTRY.values() if not m.retired_reason)
        with Vertical(id="models-box"):
            yield Static(
                f"Models: {usable} usable of {len(MODEL_REGISTRY)}", classes="title", id="models-title"
            )
            yield Static("Cheapest first within each provider. Escape closes.", classes="hint")
            yield DataTable(id="models-table", cursor_type="row")

    def on_mount(self) -> None:
        table = self.query_one("#models-table", DataTable)
        table.add_columns(*_COLUMNS)
        present = list_keys()
        for model in sorted(
            MODEL_REGISTRY.values(), key=lambda m: (m.provider, m.price_in + m.price_out)
        ):
            thinking = f"yes (max {model.max_thinking_level})" if model.supports_thinking else "no"
            key = "yes" if present.get(model.provider) else "no"
            note = f"retired: {model.retired_reason}" if model.retired_reason else ""
            table.add_row(
                model.id, model.provider, str(model.context_window), thinking,
                f"{model.price_in:.2f}", f"{model.price_out:.2f}", key, note,
            )
