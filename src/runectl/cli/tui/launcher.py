"""The new-run launcher modal.

Composes the exact `runectl run` argv and shows it before launching (D4: the
CLI is the API). Confirming dismisses the modal with that argv; the caller
(`app.py`) spawns it.
"""

from __future__ import annotations

import shlex
from pathlib import Path

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    Collapsible,
    Input,
    Label,
    Select,
    Static,
    Switch,
    TextArea,
)

from runectl.categories.loader import available_categories
from runectl.cli.tui.models import launcher_default_model, launcher_model_options
from runectl.config import DEFAULT_MAX_COST_USD
from runectl.errors import UsageError
from runectl.flags.judge import APPROVAL_POLICIES
from runectl.providers.keys import list_keys
from runectl.providers.registry import MODEL_REGISTRY, THINKING_LEVELS, ProviderName
from runectl.user_config import default_approval, default_max_cost, default_thinking

_PREVIEW_DESCRIPTION_CHARS = 40

_APPROVAL_HELP = (
    "gated: finalizes a candidate that passes the checks and re-derivation, holds the rest. "
    "strict: holds every candidate. auto: finalizes unless --flag-format fails."
)


def _short(text: str) -> str:
    flat = " ".join(text.split())
    if len(flat) <= _PREVIEW_DESCRIPTION_CHARS:
        return flat
    return flat[:_PREVIEW_DESCRIPTION_CHARS] + "…"


def _resolve(raw: str) -> Path:
    path = Path(raw).expanduser()
    return path if path.is_absolute() else Path.cwd() / path


def expand_files(raw: str) -> tuple[list[str], list[str]]:
    """Returns (absolute file paths, error messages) for the Files field."""
    try:
        parts = shlex.split(raw)
    except ValueError as exc:
        return [], [f"files: {exc}"]
    files: list[str] = []
    errors: list[str] = []
    for part in parts:
        path = _resolve(part)
        if path.is_dir():
            files += sorted(
                str(p)
                for p in path.iterdir()
                if p.is_file() and not p.name.startswith(".")
            )
        elif path.is_file():
            files.append(str(path))
        else:
            errors.append(f"no such file or directory: {path}")
    return files, errors


def _default_thinking_for(model_id: object) -> str:
    info = MODEL_REGISTRY.get(str(model_id))
    provider: ProviderName = info.provider if info else "anthropic"
    try:
        return default_thinking(provider)
    except UsageError:
        return "off"


class LauncherScreen(ModalScreen[list[str] | None]):
    """Returns the composed argv (everything after `runectl`) or None on cancel."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("ctrl+r", "launch", "Launch", priority=True),
    ]

    DEFAULT_CSS = """
    LauncherScreen {
        align: center middle;
    }
    #launcher-box {
        width: 92;
        max-width: 95%;
        height: auto;
        max-height: 95%;
        border: round $primary;
        padding: 0 2;
        background: $surface;
    }
    #launcher-box .row {
        height: auto;
        width: 100%;
    }
    #launcher-box .field {
        height: auto;
        width: 1fr;
    }
    #launcher-box .field.left {
        margin-right: 2;
    }
    #launcher-box .note {
        color: $text-muted;
        height: auto;
    }
    #launcher-box #description {
        height: 5;
    }
    #launcher-box Collapsible {
        padding: 0;
        border: none;
    }
    #launcher-box Collapsible > Contents {
        padding: 0 0 0 2;
    }
    #launcher-title {
        text-style: bold;
    }
    #launcher-error {
        color: $error;
        height: auto;
    }
    #launcher-preview {
        color: $text-muted;
        height: auto;
        margin-top: 1;
    }
    #launcher-buttons {
        height: auto;
    }
    #launcher-hint {
        color: $text-muted;
        height: auto;
    }
    """

    def __init__(self) -> None:
        super().__init__()
        self._attempted = False
        self._auto_thinking = "off"
        self._thinking_touched = False

    def compose(self) -> ComposeResult:
        options = launcher_model_options()
        selected = launcher_default_model(options)
        self._auto_thinking = _default_thinking_for(selected) if selected else "off"
        try:
            approval = default_approval() or "gated"
            configured_cost = default_max_cost()
        except UsageError:
            approval, configured_cost = "gated", None
        max_cost = DEFAULT_MAX_COST_USD if configured_cost is None else configured_cost

        with VerticalScroll(id="launcher-box"):
            yield Static("New run", id="launcher-title")
            with Horizontal(classes="row"):
                with Vertical(classes="field left"):
                    yield Label("Name")
                    yield Input(placeholder="quick-math", id="name")
                with Vertical(classes="field"):
                    yield Label("Category")
                    yield Select(
                        [(c, c) for c in available_categories()],
                        id="category",
                        allow_blank=True,
                        prompt="select",
                    )
            yield Label("Description")
            yield TextArea(id="description", soft_wrap=True)
            yield Label("Files")
            yield Input(
                placeholder="paths separated by spaces; a directory attaches the files in it",
                id="files",
            )
            yield Static("", id="files-count", classes="note")
            yield Label("Flag format")
            yield Input(placeholder=r"regex, full match: flag\{[a-z0-9_]+\}", id="flag_format")
            yield Label("Model")
            yield Select(options, value=selected or Select.NULL, id="model", allow_blank=False)
            with Collapsible(title="Advanced", collapsed=True):
                with Horizontal(classes="row"):
                    with Vertical(classes="field left"):
                        yield Label("Thinking")
                        yield Select(
                            [(level, level) for level in THINKING_LEVELS],
                            value=self._auto_thinking,
                            id="thinking",
                            allow_blank=False,
                        )
                    with Vertical(classes="field"):
                        yield Label("Approval")
                        yield Select(
                            [(a, a) for a in APPROVAL_POLICIES],
                            value=approval,
                            id="approval",
                            allow_blank=False,
                        )
                yield Static(_APPROVAL_HELP, classes="note")
                with Horizontal(classes="row"):
                    with Vertical(classes="field left"):
                        yield Label("Max cost USD")
                        yield Input(value=f"{max_cost:g}", id="max_cost")
                    with Vertical(classes="field"):
                        yield Label("Max steps")
                        yield Input(placeholder="category default", id="max_steps")
                yield Static("0 disables the cost ceiling.", classes="note")
                with Horizontal(classes="row"):
                    yield Switch(value=True, id="record")
                    yield Label(" Record cassette (required for `runectl replay --check`)")
                yield Label("Challenge TOML")
                yield Input(placeholder="path to chal.toml or its directory", id="challenge")
                yield Static(
                    "When set, name, category, description, files and flag format are ignored.",
                    classes="note",
                )
            yield Static("", id="launcher-error")
            yield Static("", id="launcher-preview")
            with Horizontal(id="launcher-buttons"):
                yield Button("Launch", id="launch", variant="primary")
                yield Button("Cancel", id="cancel")
            yield Static("ctrl+r launch · enter in a field launch · esc cancel", id="launcher-hint")

    def on_mount(self) -> None:
        self.query_one("#name", Input).focus()
        self._refresh()

    def on_input_changed(self, event: Input.Changed) -> None:
        self._refresh()

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        self._refresh()

    def on_switch_changed(self, event: Switch.Changed) -> None:
        self._refresh()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "model" and not self._thinking_touched:
            new_default = _default_thinking_for(event.value)
            self._auto_thinking = new_default
            self.query_one("#thinking", Select).value = new_default
        elif event.select.id == "thinking" and str(event.value) != self._auto_thinking:
            self._thinking_touched = True
        self._refresh()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.action_launch()

    def _text(self, selector: str) -> str:
        return self.query_one(selector, Input).value.strip()

    def _collect(self, *, preview: bool) -> tuple[list[str], list[str]]:
        """Returns (argv, errors). `preview` shortens the description."""
        errors: list[str] = []
        argv = ["run"]

        model = self.query_one("#model", Select).value
        if model is Select.NULL or not model:
            errors.append("a model is required")
        else:
            argv += ["--model", str(model)]
            info = MODEL_REGISTRY.get(str(model))
            try:
                has_key = bool(info and list_keys().get(info.provider))
            except Exception:
                has_key = False
            if info and not has_key:
                errors.append(f"no API key for {info.provider}. Close this form and press k")
        argv += ["--output", "jsonl"]

        challenge = self._text("#challenge")
        if challenge:
            toml = _resolve(challenge)
            if toml.is_dir():
                toml = toml / "chal.toml"
            if toml.is_file():
                argv += ["--challenge", str(toml)]
            else:
                errors.append(f"no such challenge file: {toml}")
        else:
            name = self._text("#name")
            category = self.query_one("#category", Select).value
            has_category = category is not Select.NULL and bool(category)
            if self._attempted and (not name or not has_category):
                errors.append("name and category are required")
            if name:
                argv += ["--name", name]
            if has_category:
                argv += ["--category", str(category)]
            description = self.query_one("#description", TextArea).text.strip()
            if description:
                argv += ["--description", _short(description) if preview else description]
            files, file_errors = expand_files(self._text("#files"))
            errors += file_errors
            for f in files:
                argv += ["--file", f]
            flag_format = self._text("#flag_format")
            if flag_format:
                argv += ["--flag-format", flag_format]

        thinking = self.query_one("#thinking", Select).value
        if thinking is not Select.NULL and thinking:
            argv += ["--thinking", str(thinking)]
        approval = self.query_one("#approval", Select).value
        if approval is not Select.NULL and approval:
            argv += ["--approval", str(approval)]

        max_cost = self._text("#max_cost")
        if max_cost:
            try:
                if float(max_cost) < 0:
                    raise ValueError
                argv += ["--max-cost", max_cost]
            except ValueError:
                errors.append("max cost must be a non-negative number")
        max_steps = self._text("#max_steps")
        if max_steps:
            if max_steps.isdecimal() and int(max_steps) > 0:
                argv += ["--max-steps", max_steps]
            else:
                errors.append("max steps must be a positive integer")
        if self.query_one("#record", Switch).value:
            argv.append("--record")
        return argv, errors

    def _refresh(self) -> None:
        argv, errors = self._collect(preview=True)
        self.query_one("#launcher-error", Static).update("\n".join(errors))
        self.query_one("#launcher-preview", Static).update("runectl " + shlex.join(argv))
        files, _ = expand_files(self._text("#files"))
        count = len(files)
        counter = self.query_one("#files-count", Static)
        counter.display = bool(count)
        counter.update(f"{count} file{'s' if count != 1 else ''}")

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_launch(self) -> None:
        self._attempted = True
        argv, errors = self._collect(preview=False)
        self._refresh()
        if errors:
            return
        self.dismiss(argv)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(None)
        else:
            self.action_launch()

