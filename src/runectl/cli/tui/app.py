"""`runectl tui`: the interactive Textual app (D13 amendment).

Layout: a top bar with environment readiness, a run list on the left, and a
run header plus tabs (Timeline / Thinking / Flags / Raw) on the right. Every
run is a subprocess (`runner_proc.run_streaming`); this module owns none of
the agent loop, only the display of its event stream and the composing of the
commands that start or act on one. Nothing here builds the arena image behind
the user's back (D17); readiness is reported, not repaired.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.theme import Theme
from textual.timer import Timer
from textual.widgets import (
    DataTable,
    Footer,
    Input,
    ListItem,
    ListView,
    RichLog,
    Static,
    TabbedContent,
    TabPane,
)
from textual.worker import get_current_worker

from runectl import __version__
from runectl.cli.flag_cmd import pending_candidates
from runectl.cli.tui import data as tui_data
from runectl.cli.tui.actions import approve_flag, rebuild_index, replay_check, writeup
from runectl.cli.tui.arena_screen import ArenaScreen
from runectl.cli.tui.bench_screen import BenchScreen
from runectl.cli.tui.commands import RunectlCommands
from runectl.cli.tui.config_screen import ConfigScreen
from runectl.cli.tui.help import HelpScreen
from runectl.cli.tui.keys_screen import KeysScreen
from runectl.cli.tui.launcher import LauncherScreen
from runectl.cli.tui.models_screen import ModelsScreen
from runectl.cli.tui.proc import run_foreground
from runectl.cli.tui.runner_proc import RunHandle, run_streaming
from runectl.cli.tui.splash import SplashScreen
from runectl.cli.tui.timeline import render_event
from runectl.config import CONTAINER_NAME_PREFIX
from runectl.trace.events import (
    CostUpdated,
    Event,
    EventPayload,
    FlagCandidate,
    FlagDecision,
    LlmThinking,
    RunFinished,
    RunStarted,
)
from runectl.trace.store import Store

# Braille frames occupy one cell, so a spinning row never changes width.
_SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧"
_SPINNER_INTERVAL_S = 0.12
_HIGHLIGHT_DEBOUNCE_S = 0.15
_AGE_REFRESH_S = 30.0
_NAME_WIDTH = 22
_MODEL_WIDTH = 20

# (label, key) pairs: DataTable.add_columns() unpacks each tuple into (label, key).
_COLUMNS: tuple[tuple[str, str], ...] = (
    (" ", "status"),
    ("challenge", "name"),
    ("category", "category"),
    ("model", "model"),
    ("cost", "cost"),
    ("age", "age"),
)

# Table width needed per column set (cells plus padding and the scrollbar).
# Category goes first when the pane is narrow: the name implies it, while the
# same challenge appears under several models.
_FULL = ("status", "name", "category", "model", "cost", "age")
_NO_CATEGORY = ("status", "name", "model", "cost", "age")
_MINIMAL = ("status", "name", "cost", "age")
_FULL_MIN_WIDTH = 76
_NO_CATEGORY_MIN_WIDTH = 65

# "Rune ore": a dark-fantasy night palette for the TUI, distinct from the
# Idalia Labs brand's strict black/white (that rule governs marketing
# surfaces, not an interactive tool's own UI).
_RUNEORE_THEME = Theme(
    name="runeore",
    primary="#8B6FF5",  # rune-ore violet: borders, headers
    secondary="#4FA8E8",  # arcane blue: tool calls
    accent="#B79CFF",  # ore highlight
    foreground="#DDE3F5",  # moonlight
    background="#0A0B14",  # night sky
    surface="#12142A",  # panes
    panel="#1B1E3D",  # raised chrome
    success="#6EE7A8",  # solved / flag accepted
    warning="#E8C16B",  # moon amber: budget, stalls
    error="#F0637C",  # failures, rejected flags
    dark=True,
)

_HEADER_EMPTY = "no run selected"
_FALLBACK_LINE_WIDTH = 60
_SCROLLBAR_RESERVE = 2
_THINKING_EMPTY = "the model's reasoning appears here once a run is selected"
_TRACE_EMPTY = "recorded events appear here once a run is selected"
_FLAGS_HINT = "enter approves the highlighted flag (runs `runectl flag approve`)"
_GLYPHS = {"solved": "✓", "candidate": "?", "exhausted": "✗", "error": "!", "interrupted": "◌"}


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _outcome_color(outcome: str, theme: Theme) -> str:
    return {
        "solved": f"bold {theme.success}",
        "candidate": f"bold {theme.warning}",
        "error": f"bold {theme.error}",
        "running": theme.primary or "",
    }.get(outcome, "dim")


@dataclass
class RunHeader:
    """Everything known about one run, from its manifest and its events.

    No single event carries all of these. The list rows and the header line
    read the same record, so they cannot disagree.
    """

    run_id: str
    challenge_name: str = "-"
    category: str = "-"
    model: str = "-"
    thinking: str = "off"
    outcome: str = "running"
    cost_usd: float = 0.0
    steps: int = 0
    flag: str | None = None
    started_at: float = 0.0

    def render(self, theme: Theme) -> Text:
        line1 = Text(self.challenge_name, style="bold")
        line1.append(f" [{self.category}]", style="dim")
        line1.append(f"  {self.outcome}", style=_outcome_color(self.outcome, theme))
        if self.flag:
            line1.append("  flag: ", style="dim")
            line1.append(self.flag, style=f"bold {theme.success}")
        thinking = f" · thinking={self.thinking}" if self.thinking != "off" else ""
        line2 = Text(
            f"{self.model}{thinking} · {self.steps} steps · ${self.cost_usd:.4f} · {self.run_id}",
            style="dim",
        )
        return Text("\n").join([line1, line2])


@dataclass
class LiveRun:
    """One in-flight `runectl run` subprocess this session started."""

    argv: list[str]
    task: asyncio.Task[RunHandle]
    events: list[Event] = field(default_factory=list)
    run_id: str | None = None
    process: asyncio.subprocess.Process | None = None
    key: str = ""  # row key: the slot id until the real run id is known
    failed: bool = False
    stderr: list[str] = field(default_factory=list)


class RunTable(DataTable[Text | str]):
    """The run list; reports its width so the app can drop columns that do not fit."""

    def on_resize(self, event: events.Resize) -> None:
        self.app._table_resized(event.size.width)  # type: ignore[attr-defined]


class FilterInput(Input):
    BINDINGS = [Binding("escape", "app.clear_filter", "Clear filter", show=False)]


class RunectlTUI(App[None]):
    TITLE = "runectl"
    COMMANDS = App.COMMANDS | {RunectlCommands}
    BINDINGS = [
        Binding("n", "new_run", "New run"),
        Binding("slash", "filter", "Filter"),
        Binding("k", "keys", "Keys"),
        Binding("a", "arena", "Arena"),
        Binding("y", "copy_flag", "Copy flag"),
        Binding("question_mark", "help", "Help"),
        Binding("q", "quit", "Quit"),
        Binding("r", "refresh_runs", "Refresh", show=False),
        Binding("c", "config", "Config", show=False),
        Binding("m", "models", "Models", show=False),
        Binding("b", "bench", "Bench", show=False),
        Binding("x", "attach", "Attach", show=False),
        Binding("X", "kill_run", "Kill", show=False),
        Binding("i", "rebuild_index", "Reindex", show=False),
        Binding("R", "replay_check", "Replay-check", show=False),
        Binding("w", "writeup", "Writeup", show=False),
        Binding("1", "show_tab('tab-timeline')", "Timeline", show=False),
        Binding("2", "show_tab('tab-thinking')", "Thinking", show=False),
        Binding("3", "show_tab('tab-flags')", "Flags", show=False),
        Binding("4", "show_tab('tab-trace')", "Raw", show=False),
    ]

    CSS = """
    #topbar {
        dock: top;
        height: 1;
        padding: 0 1;
        background: $panel;
    }
    #run-list-pane {
        width: 50%;
        min-width: 48;
        max-width: 78;
        border-right: heavy $primary;
    }
    #run-filter {
        display: none;
        height: 1;
        border: none;
        padding: 0 1;
        background: $panel;
    }
    #run-filter:focus {
        border: none;
    }
    #run-table {
        height: 1fr;
    }
    #detail-pane {
        width: 1fr;
    }
    #run-header {
        height: auto;
        min-height: 2;
        padding: 0 1;
        background: $panel;
        color: $accent;
    }
    #flags-hint {
        color: $text-muted;
        padding: 0 1;
    }
    #timeline-log, #thinking-log, #trace-log {
        height: 1fr;
    }
    """

    def __init__(
        self,
        *,
        replay_run_id: str | None = None,
        playback_delay_s: float = 0.6,
        splash: bool = True,
    ) -> None:
        """`replay_run_id` is the demo hook: on mount, animate through that
        run's recorded `trace.jsonl` at a readable pace. It reads the trace
        directly rather than going through `runectl replay`, which re-executes
        the loop and would call the judge's re-derivation sandbox."""
        super().__init__()
        self._store = Store()
        # Keyed by a synthetic slot id until the real run id is known; after the
        # rekey both keys map to the same LiveRun.
        self._live_runs: dict[str, LiveRun] = {}
        self._selected_run_id: str | None = None
        self._next_slot = 0
        self._replay_run_id = replay_run_id
        self._playback_delay_s = playback_delay_s
        # Off for tests and `scripts/capture_demo.py`, so a decorative screen
        # cannot change what either of them sees.
        self._splash = splash and replay_run_id is None
        self._spinner_frame = 0
        self._last_line_width = 0
        self._playing_back = False
        self._headers: dict[str, RunHeader] = {}
        self._disk_ids: list[str] = []
        self._filter = ""
        self._readiness: tui_data.Readiness | None = None
        self._highlight_timer: Timer | None = None
        # Row key the cursor was last moved to by code; its RowHighlighted echo
        # must not be mistaken for the user browsing.
        self._cursor_target: str | None = None
        self._table_width = 0
        self._active_columns: tuple[str, ...] = _FULL

    # -- layout ----------------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Static(id="topbar")
        with Horizontal():
            with Vertical(id="run-list-pane"):
                yield FilterInput(placeholder="filter: name, category, model, outcome", id="run-filter")
                yield RunTable(id="run-table", cursor_type="row")
            with Vertical(id="detail-pane"):
                yield Static(_HEADER_EMPTY, id="run-header")
                with TabbedContent(id="detail-tabs"):
                    with TabPane("Timeline", id="tab-timeline"):
                        # min_width=0: the default (78) makes a narrow pane scroll
                        # horizontally instead of wrapping to its own width.
                        yield RichLog(id="timeline-log", wrap=True, markup=False, min_width=0)
                    with TabPane("Thinking", id="tab-thinking"):
                        yield RichLog(id="thinking-log", wrap=True, markup=False, min_width=0)
                    with TabPane("Flags", id="tab-flags"):
                        yield Static(_FLAGS_HINT, id="flags-hint")
                        yield ListView(id="flag-list")
                    with TabPane("Raw", id="tab-trace"):
                        yield RichLog(id="trace-log", wrap=True, markup=False, min_width=0)
        yield Footer()

    def on_mount(self) -> None:
        self.register_theme(_RUNEORE_THEME)
        self.theme = "runeore"

        table = self.query_one("#run-table", DataTable)
        table.focus()
        self.query_one("#thinking-log", RichLog).write(_THINKING_EMPTY)
        self.query_one("#trace-log", RichLog).write(_TRACE_EMPTY)
        self._write_flags_empty("select a run to see its pending flags")
        self._paint_topbar()
        self.action_refresh_runs()
        self._render_empty_timeline()

        self.set_interval(_SPINNER_INTERVAL_S, self._tick_spinner)
        self.set_interval(_AGE_REFRESH_S, self._refresh_ages)

        if self._splash:
            self.push_screen(SplashScreen())
        if self._replay_run_id is not None:
            self.run_worker(self._playback_run(self._replay_run_id), exclusive=True)

    # -- readiness ---------------------------------------------------------------

    def _refresh_readiness(self) -> None:
        if self._replay_run_id is not None:
            return
        self.run_worker(self._load_readiness, thread=True, exclusive=True, group="readiness")

    def _load_readiness(self) -> None:
        result = tui_data.readiness()
        if get_current_worker().is_cancelled:
            return
        try:
            self.call_from_thread(self._apply_readiness, result)
        except RuntimeError:  # app already shut down
            return

    def _apply_readiness(self, result: tui_data.Readiness) -> None:
        self._readiness = result
        self._paint_topbar()
        self._render_empty_timeline()

    def _paint_topbar(self) -> None:
        theme = self.current_theme
        ok, bad = theme.success or "", theme.error or ""
        bar = Text()
        bar.append(f"⑂ runectl {__version__}", style=f"bold {theme.primary}")
        r = self._readiness
        if r is None:
            if self._replay_run_id is None:
                bar.append("   checking…", style="dim")
            self.query_one("#topbar", Static).update(bar)
            return
        bar.append("   ")
        bar.append("docker ✓" if r.docker_ok else "docker ✗", style=ok if r.docker_ok else bad)
        bar.append("   ")
        if not r.docker_ok:
            bar.append("arena ?", style="dim")
        elif not r.arena_present:
            bar.append("arena ✗", style=bad)
        elif r.arena_stale:
            bar.append("arena stale", style=theme.warning or "")
        else:
            bar.append("arena ✓", style=ok)
        bar.append("   keys", style="dim")
        for provider, present in r.keys.items():
            bar.append(f" {provider}", style=ok if present else "dim")
        self.query_one("#topbar", Static).update(bar)

    def _checklist(self) -> list[Text]:
        theme = self.current_theme
        ok, bad, warn = theme.success or "", theme.error or "", theme.warning or ""
        r = self._readiness
        if r is None:
            return [Text("  checking Docker, the arena image and API keys…", style="dim")]
        lines: list[Text] = []

        def item(mark: str, color: str, label: str, detail: str) -> None:
            line = Text("  ")
            line.append(mark, style=color)
            line.append(f" {label:<12} ")
            line.append(detail)
            lines.append(line)

        if r.docker_ok:
            item("✓", ok, "Docker", "reachable")
        else:
            item("✗", bad, "Docker", "not reachable. Start Docker Desktop or OrbStack, then press r")
            if r.docker_error:
                lines.append(Text("    " + _clip(" ".join(r.docker_error.split()), 160), style="dim"))
        if not r.docker_ok:
            item("·", "dim", "Arena image", "checked once Docker is reachable")
        elif not r.arena_present:
            item("✗", bad, "Arena image", f"{r.arena_tag} is not built. Press a")
        elif r.arena_stale:
            item("!", warn, "Arena image", f"{r.arena_tag} is older than the Dockerfile. Press a")
        else:
            item("✓", ok, "Arena image", f"{r.arena_tag}  (a to manage)")
        present = [p for p, has in r.keys.items() if has]
        if present:
            item("✓", ok, "API key", f"{', '.join(present)}    (k to add or change)")
        else:
            item("✗", bad, "API key", "none set. Press k")
        lines.append(Text(""))
        lines.append(Text("  n  start a run"))
        return lines

    def _render_empty_timeline(self) -> None:
        if self._selected_run_id is not None or self._replay_run_id is not None:
            return
        log = self.query_one("#timeline-log", RichLog)
        log.clear()
        for line in self._checklist():
            log.write(line)

    # -- simple actions ----------------------------------------------------------

    def action_help(self) -> None:
        self.push_screen(HelpScreen())

    def action_keys(self) -> None:
        self.push_screen(KeysScreen())

    def action_arena(self) -> None:
        self.push_screen(ArenaScreen())

    def action_config(self) -> None:
        self.push_screen(ConfigScreen())

    def action_models(self) -> None:
        self.push_screen(ModelsScreen())

    def action_bench(self) -> None:
        self.push_screen(BenchScreen())

    def action_new_run(self) -> None:
        def _on_dismiss(argv: list[str] | None) -> None:
            if argv is not None:
                self._launch(argv)

        self.push_screen(LauncherScreen(), _on_dismiss)

    def action_show_tab(self, tab_id: str) -> None:
        self.query_one("#detail-tabs", TabbedContent).active = tab_id
        target = "#flag-list" if tab_id == "tab-flags" else "#run-table"
        self.query_one(target).focus()

    def action_copy_flag(self) -> None:
        header = self._headers.get(self._selected_run_id or "")
        if header is None:
            self.notify("select a run first", severity="warning")
            return
        if header.flag:
            self.copy_to_clipboard(header.flag)
            self.notify(f"copied flag {header.flag}")
        elif header.run_id.startswith("__slot_"):
            self.notify("run has no id yet", severity="warning")
        else:
            self.copy_to_clipboard(header.run_id)
            self.notify(f"no flag for this run; copied run id {header.run_id}")

    def action_attach(self) -> None:
        run_id = self._selected_run_id
        if run_id is None:
            self.notify("select a run first", severity="warning")
            return
        with self.suspend():
            run_foreground(["docker", "exec", "-it", f"{CONTAINER_NAME_PREFIX}{run_id}", "bash"])

    def action_rebuild_index(self) -> None:
        self.run_worker(self._rebuild_index(), exclusive=False)

    async def _rebuild_index(self) -> None:
        self.notify("rebuilding the derived index…")
        exit_code, output = await rebuild_index()
        self.notify(
            output.strip()[:200] or "index rebuilt",
            severity="information" if exit_code == 0 else "error",
        )

    def action_replay_check(self) -> None:
        run_id = self._selected_run_id
        if run_id is None:
            self.notify("select a run first", severity="warning")
            return
        self.run_worker(self._replay_check(run_id), exclusive=False)

    async def _replay_check(self, run_id: str) -> None:
        self.notify(f"replaying {run_id} from its cassette, no spend…")
        exit_code, output = await replay_check(run_id)
        self.notify(
            output.strip()[:200] or ("replay matched" if exit_code == 0 else "replay differed"),
            severity="information" if exit_code == 0 else "error",
        )

    def action_writeup(self) -> None:
        run_id = self._selected_run_id
        if run_id is None:
            self.notify("select a run first", severity="warning")
            return
        self.run_worker(self._writeup(run_id), exclusive=False)

    async def _writeup(self, run_id: str) -> None:
        exit_code, output = await writeup(run_id)
        self.notify(
            f"saved {output.strip()}" if exit_code == 0 else output.strip()[:200],
            severity="information" if exit_code == 0 else "error",
        )

    def action_kill_run(self) -> None:
        run_id = self._selected_run_id
        live = self._live_runs.get(run_id) if run_id else None
        if live is None or live.process is None or live.task.done():
            self.notify(
                "no live run selected; only runs started from this session can be killed",
                severity="warning",
            )
            return
        live.process.terminate()
        self.notify(f"sent SIGTERM to {run_id}")

    # -- filter ------------------------------------------------------------------

    def action_filter(self) -> None:
        box = self.query_one("#run-filter", FilterInput)
        box.display = True
        box.focus()

    def action_clear_filter(self) -> None:
        box = self.query_one("#run-filter", FilterInput)
        box.value = ""
        box.display = False
        self._filter = ""
        self._rebuild_table()
        self.query_one("#run-table", DataTable).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "run-filter" and event.value != self._filter:
            self._filter = event.value
            self._rebuild_table()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "run-filter":
            return
        if not event.value.strip():
            self.action_clear_filter()
            return
        self.query_one("#run-table", DataTable).focus()

    def _matches(self, header: RunHeader) -> bool:
        terms = self._filter.lower().split()
        if not terms:
            return True
        haystack = f"{header.challenge_name} {header.category} {header.model} {header.outcome}".lower()
        return all(term in haystack for term in terms)

    # -- run list ----------------------------------------------------------------

    def _live_by_key(self) -> dict[str, LiveRun]:
        return {live.key: live for live in self._live_runs.values()}

    def action_refresh_runs(self) -> None:
        live = self._live_by_key()
        running = {k for k, v in live.items() if not v.task.done()}
        summaries = tui_data.list_runs_fresh(self._store, live=running)
        self._disk_ids = [s.run_id for s in summaries]
        for s in summaries:
            if s.run_id in running and s.run_id in self._headers:
                continue  # the event stream is fresher than the manifest
            outcome = s.display_outcome or s.outcome or "running"
            owned = live.get(s.run_id)
            if owned is not None and owned.task.done() and s.outcome is None:
                outcome = "interrupted"
            self._headers[s.run_id] = RunHeader(
                run_id=s.run_id,
                challenge_name=s.challenge_name,
                category=s.category,
                model=s.model,
                thinking=s.thinking_level,
                outcome=outcome,
                cost_usd=s.cost_usd,
                steps=s.steps_used,
                flag=s.flag,
                started_at=s.started_at,
            )
        self._rebuild_table()
        self._refresh_readiness()

    def _row_keys(self) -> list[str]:
        on_disk = set(self._disk_ids)
        live_keys = list(reversed(list(self._live_by_key())))
        live_only = [k for k in live_keys if k not in on_disk and k in self._headers]
        return [k for k in live_only + self._disk_ids if k in self._headers]

    def _cursor_key(self) -> str | None:
        table = self.query_one("#run-table", DataTable)
        if table.row_count == 0:
            return None
        try:
            return str(table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value)
        except Exception:
            return None

    def _status_cell(self, outcome: str) -> Text:
        theme = self.current_theme
        if outcome == "running":
            return Text(_SPINNER_FRAMES[self._spinner_frame], style=theme.primary or "")
        glyph = _GLYPHS.get(outcome, "·")
        color = {
            "solved": theme.success,
            "candidate": theme.warning,
            "error": theme.error,
        }.get(outcome)
        return Text(glyph, style=color or "dim")

    def _columns_for(self, width: int) -> tuple[str, ...]:
        if width <= 0 or width >= _FULL_MIN_WIDTH:
            return _FULL
        return _NO_CATEGORY if width >= _NO_CATEGORY_MIN_WIDTH else _MINIMAL

    def _table_resized(self, width: int) -> None:
        if width == self._table_width:
            return
        self._table_width = width
        if self._columns_for(width) != self._active_columns:
            self._rebuild_table()

    def _cells(self, header: RunHeader) -> dict[str, Text | str]:
        age = tui_data.format_age(time.time() - header.started_at) if header.started_at else "-"
        return {
            "status": self._status_cell(header.outcome),
            "name": _clip(header.challenge_name, _NAME_WIDTH),
            "category": header.category,
            "model": _clip(header.model, _MODEL_WIDTH),
            "cost": f"${header.cost_usd:.4f}",
            "age": age,
        }

    def _rebuild_table(self) -> None:
        table = self.query_one("#run-table", DataTable)
        previous = self._cursor_key()
        keys = [k for k in self._row_keys() if self._matches(self._headers[k])]
        columns = self._columns_for(self._table_width)
        if columns != self._active_columns or not table.columns:
            table.clear(columns=True)
            table.add_columns(*[c for c in _COLUMNS if c[1] in columns])
            self._active_columns = columns
        else:
            table.clear()
        for key in keys:
            cells = self._cells(self._headers[key])
            table.add_row(*[cells[c] for c in columns], key=key)
        if not keys:
            return
        target = next((k for k in (self._selected_run_id, previous) if k in keys), keys[0])
        self._cursor_target = target
        table.move_cursor(row=keys.index(target), animate=False)

    def _sync_row(self, run_id: str) -> None:
        header = self._headers.get(run_id)
        table = self.query_one("#run-table", DataTable)
        if header is None or run_id not in table.rows:
            return
        cells = self._cells(header)
        for column in self._active_columns:
            widen = column in {"name", "model", "category"}
            table.update_cell(run_id, column, cells[column], update_width=widen)

    def _tick_spinner(self) -> None:
        running = [k for k, h in self._headers.items() if h.outcome == "running"]
        if not running:
            return
        self._spinner_frame = (self._spinner_frame + 1) % len(_SPINNER_FRAMES)
        table = self.query_one("#run-table", DataTable)
        cell = self._status_cell("running")
        for key in running:
            if key in table.rows:
                table.update_cell(key, "status", cell)

    def _refresh_ages(self) -> None:
        table = self.query_one("#run-table", DataTable)
        now = time.time()
        for key, header in self._headers.items():
            if header.started_at and key in table.rows:
                table.update_cell(key, "age", tui_data.format_age(now - header.started_at))

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        key = str(event.row_key.value)
        if self._cursor_target is not None:
            if key == self._cursor_target:
                return
            self._cursor_target = None
        if self._highlight_timer is not None:
            self._highlight_timer.stop()
            self._highlight_timer = None
        if key == self._selected_run_id:
            return
        self._highlight_timer = self.set_timer(_HIGHLIGHT_DEBOUNCE_S, lambda: self._select_run(key))

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self._select_run(str(event.row_key.value))

    # -- run header and flags ----------------------------------------------------

    def _paint_header(self) -> None:
        header = self._headers.get(self._selected_run_id or "")
        widget = self.query_one("#run-header", Static)
        widget.update(header.render(self.current_theme) if header is not None else _HEADER_EMPTY)

    def _set_flag_badge(self, pending: int) -> None:
        self.query_one("#detail-tabs", TabbedContent).get_tab("tab-flags").update(
            f"Flags ({pending})" if pending else "Flags"
        )

    def _write_flags_empty(self, message: str) -> None:
        flag_list = self.query_one("#flag-list", ListView)
        flag_list.clear()
        # No name, so on_list_view_selected treats this row as inert.
        flag_list.append(ListItem(Static(message)))
        self._set_flag_badge(0)

    def _refresh_flag_list(self, run_id: str) -> None:
        live = self._live_runs.get(run_id)
        if live is not None:
            candidates = pending_candidates(live.events)
        else:
            candidates = tui_data.read_pending(self._store, run_id)
        if not candidates:
            self._write_flags_empty("no pending flags for this run")
            return
        flag_list = self.query_one("#flag-list", ListView)
        flag_list.clear()
        for candidate in candidates:
            flag_list.append(
                ListItem(Static(f"{candidate.flag}  ({candidate.how_found})"), name=candidate.flag)
            )
        self._set_flag_badge(len(candidates))

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        if event.list_view.id != "flag-list" or self._selected_run_id is None:
            return
        flag = event.item.name
        if not flag:
            return
        self.run_worker(self._approve(self._selected_run_id, flag), exclusive=False)

    async def _approve(self, run_id: str, flag: str) -> None:
        exit_code, output = await approve_flag(run_id, flag)
        if exit_code == 0:
            self.notify(output or "approved")
        else:
            self.notify(output or f"exit {exit_code}", severity="error")
        self._refresh_flag_list(run_id)
        self.action_refresh_runs()

    # -- live runs ---------------------------------------------------------------

    def _launch(self, argv: list[str]) -> None:
        slot_id = f"__slot_{self._next_slot}"
        self._next_slot += 1
        live = LiveRun(argv=argv, task=asyncio.ensure_future(self._drive(slot_id, argv)), key=slot_id)
        self._live_runs[slot_id] = live
        self._headers[slot_id] = RunHeader(
            run_id=slot_id, challenge_name="starting…", started_at=time.time()
        )
        self._selected_run_id = slot_id
        self._rebuild_table()
        self._clear_logs()
        self._paint_header()
        self.query_one("#detail-tabs", TabbedContent).active = "tab-timeline"
        self.query_one("#run-table", DataTable).focus()

    async def _drive(self, slot_id: str, argv: list[str]) -> RunHandle:
        live = self._live_runs[slot_id]

        def on_event(event: Event) -> None:
            live.events.append(event)
            if live.run_id is None:
                live.run_id = event.run_id
                self._live_runs[event.run_id] = live
                self._rekey(live, event.run_id)
            payload = event.payload()
            if live.key == self._selected_run_id:
                self._write_event(event)
            self._apply_event_state(event.run_id, payload)
            if isinstance(payload, (RunStarted, RunFinished)):
                self._rebuild_table()
            if isinstance(payload, RunFinished):
                self._notify_finished(live, payload)

        def on_start(process: asyncio.subprocess.Process) -> None:
            live.process = process

        handle = await run_streaming(argv, on_event, on_start=on_start)
        self._on_exit(live, handle)
        return handle

    def _rekey(self, live: LiveRun, new_key: str) -> None:
        old_key = live.key
        header = self._headers.pop(old_key, None) or RunHeader(run_id=new_key, started_at=time.time())
        header.run_id = new_key
        self._headers[new_key] = header
        live.key = new_key
        if self._selected_run_id == old_key:
            self._selected_run_id = new_key
        self._rebuild_table()

    def _on_exit(self, live: LiveRun, handle: RunHandle) -> None:
        header = self._headers.get(live.key)
        if header is None or any(e.type == "run.finished" for e in live.events):
            return
        if not live.events:
            live.failed = True
            live.stderr = [ln for ln in handle.stderr_tail if ln.strip()] or [
                f"runectl exited with code {handle.exit_code} and printed nothing"
            ]
            header.challenge_name = "failed to start"
            header.outcome = "error"
            self.notify(
                _clip(live.stderr[-1], 200), severity="error", timeout=15, title="run failed to start"
            )
        else:
            header.outcome = "interrupted"
            self.notify(
                f"run ended without a result (exit {handle.exit_code})", severity="warning", timeout=10
            )
        self._rebuild_table()
        if live.key == self._selected_run_id:
            self._select_run(live.key)

    def _notify_finished(self, live: LiveRun, payload: RunFinished) -> None:
        if payload.outcome == "solved":
            self.notify(f"solved: {payload.flag}", title="run finished")
        elif payload.outcome == "candidate" or (
            payload.outcome != "error" and pending_candidates(live.events)
        ):
            self.notify("flag held for approval, press 3", severity="warning", timeout=10)
        else:
            self.notify(
                f"{payload.outcome} after {payload.steps_used} steps, ${payload.cost_usd:.4f}",
                severity="error",
                title="run finished",
            )

    # -- event state and rendering -------------------------------------------------

    def _apply_event_state(self, run_id: str, payload: EventPayload) -> None:
        header = self._headers.setdefault(run_id, RunHeader(run_id=run_id))
        if isinstance(payload, RunStarted):
            header.challenge_name = payload.challenge_name
            header.category = payload.category
            header.model = payload.model
            header.thinking = payload.thinking_level
        elif isinstance(payload, CostUpdated):
            header.cost_usd = payload.cumulative_cost_usd
            if payload.step is not None:
                header.steps = payload.step
        elif isinstance(payload, FlagDecision):
            if payload.decision == "finalized":
                header.flag = payload.flag
        elif isinstance(payload, RunFinished):
            header.outcome = payload.outcome
            header.cost_usd = payload.cost_usd
            header.steps = payload.steps_used
            if payload.flag:
                header.flag = payload.flag
        self._sync_row(run_id)
        if run_id == self._selected_run_id:
            self._paint_header()

    def _line_width(self) -> int:
        """The timeline pane's own width, less room for its scrollbar."""
        try:
            width = self.query_one("#timeline-log", RichLog).scrollable_content_region.width
        except NoMatches:
            return _FALLBACK_LINE_WIDTH
        return max(20, width - _SCROLLBAR_RESERVE) if width > 0 else _FALLBACK_LINE_WIDTH

    def on_resize(self) -> None:
        """Re-render the selected run at the new width.

        Textual fires Resize on the initial layout too, which would reload the
        trace underneath `_playback_run`; and a resize that leaves the wrapping
        width unchanged has nothing to redo.
        """
        width = self._line_width()
        if width == self._last_line_width or self._playing_back:
            return
        self._last_line_width = width
        if self._selected_run_id is not None:
            self._select_run(self._selected_run_id)
        else:
            self._render_empty_timeline()

    def _write_event(self, event: Event) -> None:
        """The one path an event takes to the panes: live, browsed, or replayed."""
        payload = event.payload()
        timeline = self.query_one("#timeline-log", RichLog)
        for line in render_event(payload, self.current_theme, self._line_width()):
            timeline.write(line)
        if isinstance(payload, LlmThinking):
            self.query_one("#thinking-log", RichLog).write(f"[step {payload.step}] {payload.text}")
        self.query_one("#trace-log", RichLog).write(event.model_dump_json())
        if isinstance(payload, (FlagCandidate, FlagDecision)):
            self._refresh_flag_list(event.run_id)

    def _clear_logs(self) -> None:
        for log_id in ("#timeline-log", "#thinking-log", "#trace-log"):
            self.query_one(log_id, RichLog).clear()

    def _select_run(self, run_id: str) -> None:
        """Load a run's whole trace at once (`_playback_run` is the paced demo)."""
        if self._highlight_timer is not None:
            self._highlight_timer.stop()
            self._highlight_timer = None
        self._selected_run_id = run_id
        self._clear_logs()

        live = self._live_runs.get(run_id)
        events = live.events if live is not None else tui_data.read_events(self._store, run_id)
        for event in events:
            self._write_event(event)
            self._apply_event_state(event.run_id, event.payload())
        if live is not None and live.failed:
            timeline = self.query_one("#timeline-log", RichLog)
            for line in live.stderr:
                timeline.write(Text(line, style=self.current_theme.error or ""))
        self._refresh_flag_list(run_id)
        self._sync_row(run_id)
        self._paint_header()

    async def _playback_run(self, run_id: str) -> None:
        """The demo: step through a finished run's recorded trace, one event per
        `_playback_delay_s`. Touches no sandbox and no provider."""
        self._selected_run_id = run_id
        self._clear_logs()

        events = tui_data.read_events(self._store, run_id)
        manifest = tui_data.read_manifest(self._store, run_id)
        table = self.query_one("#run-table", DataTable)
        if run_id in table.rows:
            self._cursor_target = run_id
            table.move_cursor(row=table.get_row_index(run_id))
        # Holds off `on_resize`'s re-render, which would reload the trace and
        # print the run twice.
        self._playing_back = True
        try:
            for event in events:
                self._write_event(event)
                self._apply_event_state(event.run_id, event.payload())
                await asyncio.sleep(self._playback_delay_s)
        finally:
            self._playing_back = False
        if manifest is not None:
            self.notify(
                f"playback complete: {manifest.outcome} — {manifest.flag or 'no flag'}",
                timeout=10,
            )
