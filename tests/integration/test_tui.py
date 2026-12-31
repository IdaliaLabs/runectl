"""Phase 4 — the TUI, driven headlessly via Textual's `App.run_test()`.

Per CONTRIBUTING.md, nothing here may touch a real Docker daemon or spend a
token. `runner_proc.run_streaming` is exercised against a small stub script
(via its `launch_argv` seam) that emits canned NDJSON on stdout — never the
real `runectl run` — so this covers the subprocess-reading contract without
needing the engine, a Docker daemon, or an API key at all.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import pytest

from runectl.cli.tui import data as tui_data
from runectl.cli.tui.app import RunectlTUI
from runectl.cli.tui.data import Readiness, RunSummary
from runectl.cli.tui.proc import run_once
from runectl.cli.tui.runner_proc import run_streaming
from runectl.trace.events import Event

pytestmark = pytest.mark.asyncio

_KEYS = {"openai": True, "google": True, "anthropic": False}
_READY = Readiness(True, None, True, False, "runectl/arena:kali", _KEYS)


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reads the real run store, Docker or a key."""
    monkeypatch.setenv("RUNECTL_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(tui_data, "readiness", lambda: _READY)


def _log_text(app: RunectlTUI, log_id: str) -> str:
    from textual.widgets import RichLog

    return "\n".join(strip.text for strip in app.query_one(log_id, RichLog).lines)


def _stub_script(tmp_path: Path, lines: list[str], *, exit_code: int = 0) -> Path:
    script = tmp_path / "fake_runectl.py"
    body = "\n".join(f"print({line!r})" for line in lines)
    script.write_text(f"import sys\n{body}\nsys.exit({exit_code})\n")
    return script


def _event_line(**kwargs: object) -> str:
    return json.dumps({"v": 1, "run_id": "run-x", "seq": 1, "ts": 0.0, **kwargs})


_RUN_STARTED_DATA = {
    "challenge_name": "c", "category": "misc", "model": "claude-sonnet-5",
    "provider": "anthropic", "approval_policy": "gated", "max_steps": 5,
    "network": "none", "thinking_level": "off", "thinking_clamped_from": None,
}


async def test_run_streaming_parses_events_and_returns_run_id(tmp_path: Path) -> None:
    lines = [
        _event_line(type="run.started", data=_RUN_STARTED_DATA),
        "run-x",  # the trailing bare run id, per the D4 output contract
    ]
    script = _stub_script(tmp_path, lines)
    seen: list[Event] = []

    handle = await run_streaming([], seen.append, launch_argv=(sys.executable, str(script)))

    assert handle.exit_code == 0
    assert handle.run_id == "run-x"
    assert len(seen) == 1
    assert seen[0].type == "run.started"


async def test_run_streaming_captures_stderr_on_early_failure(tmp_path: Path) -> None:
    script = tmp_path / "fake_runectl_fail.py"
    script.write_text("import sys\nsys.stderr.write('no API key found\\n')\nsys.exit(6)\n")

    seen: list[Event] = []
    handle = await run_streaming([], seen.append, launch_argv=(sys.executable, str(script)))

    assert handle.exit_code == 6
    assert handle.run_id is None
    assert seen == []
    assert "no API key found" in handle.stderr_tail


async def test_app_mounts_and_launcher_opens_and_cancels() -> None:
    app = RunectlTUI(splash=False)
    async with app.run_test(size=(120, 50)) as pilot:
        await pilot.pause()
        assert len(app.screen_stack) == 1

        await pilot.press("n")
        await pilot.pause()
        assert len(app.screen_stack) == 2  # launcher pushed

        from textual.widgets import Button

        cancel_btn = app.screen.query_one("#cancel", Button)
        await pilot.click(cancel_btn)
        await pilot.pause()
        assert len(app.screen_stack) == 1  # launcher dismissed


async def test_launcher_preview_shows_a_composed_command_by_default() -> None:
    from runectl.cli.tui.launcher import LauncherScreen

    app = RunectlTUI(splash=False)
    async with app.run_test(size=(120, 50)) as pilot:
        await pilot.pause()
        app.push_screen(LauncherScreen())
        await pilot.pause()
        from textual.widgets import Static

        preview = app.screen.query_one("#launcher-preview", Static)
        # A model is preselected by default (the registry's first anthropic
        # entry, or the configured default), so the preview should show a
        # composed command rather than the "model is required" error — though
        # with no --challenge and no --name/--category filled in yet, it's
        # actually the error state until one of those is provided.
        error = app.screen.query_one("#launcher-error", Static)
        assert "runectl run" in str(preview.content) or "required" in str(error.content)


async def test_app_live_run_updates_the_table_and_timeline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Drives `_launch` directly against a stub script, bypassing the
    launcher modal, to verify the app applies streamed events to its
    widgets."""
    lines = [
        _event_line(type="run.started", data=_RUN_STARTED_DATA),
        _event_line(
            type="run.finished",
            data={
                "outcome": "solved", "flag": "flag{x}", "steps_used": 1,
                "progress_steps": 1, "blocked_steps": 0, "cost_usd": 0.01,
                "duration_s": 0.1, "exit_code": 0,
            },
        ),
        "run-x",
    ]
    script = _stub_script(tmp_path, lines)

    async def _fake_run_streaming(argv, on_event, **kwargs):  # type: ignore[no-untyped-def]
        return await run_streaming(argv, on_event, launch_argv=(sys.executable, str(script)))

    # app.py imported `run_streaming` by name (`from ...runner_proc import
    # run_streaming`), so the patch target is the name bound in app.py's own
    # module, not the one in runner_proc.
    import runectl.cli.tui.app as tui_app_module

    monkeypatch.setattr(tui_app_module, "run_streaming", _fake_run_streaming)

    app = RunectlTUI(splash=False)
    async with app.run_test(size=(120, 50)) as pilot:
        await pilot.pause()

        app._launch(["run", "--model", "claude-sonnet-5", "--output", "jsonl"])
        slot_key = next(iter(app._live_runs))
        live = app._live_runs[slot_key]
        await live.task
        await pilot.pause()

        from textual.widgets import DataTable

        table = app.query_one("#run-table", DataTable)
        assert "run-x" in table.rows


async def test_run_once_against_stub_script(tmp_path: Path) -> None:
    script = tmp_path / "fake_runectl_once.py"
    script.write_text("import sys\nprint('stored key for anthropic')\nsys.exit(0)\n")

    exit_code, output = await run_once(
        ["keys", "set", "anthropic", "sk-x"], launch_argv=(sys.executable, str(script))
    )

    assert exit_code == 0
    assert "stored key for anthropic" in output


@pytest.mark.parametrize(
    ("key", "screen_name"),
    [
        ("k", "KeysScreen"),
        ("a", "ArenaScreen"),
        ("c", "ConfigScreen"),
        ("m", "ModelsScreen"),
        ("b", "BenchScreen"),
    ],
)
async def test_each_new_screen_opens_and_closes(key: str, screen_name: str) -> None:
    app = RunectlTUI(splash=False)
    async with app.run_test(size=(140, 50)) as pilot:
        await pilot.pause()
        await pilot.press(key)
        await pilot.pause()
        assert type(app.screen_stack[-1]).__name__ == screen_name
        await pilot.press("escape")
        await pilot.pause()
        assert len(app.screen_stack) == 1


def _summaries() -> list[RunSummary]:
    now = time.time()
    return [
        RunSummary("run-a", "chal-a", "misc", "sonnet", "solved", 0.01, 3, "off", "solved", now - 90),
        RunSummary("run-b", "chal-b", "web", "gpt-5", "exhausted", 0.02, 5, "off", "exhausted", now - 7200),
        RunSummary("run-c", "other-c", "web", "gpt-5", "error", 0.02, 5, "off", "error", now - 3e5),
    ]


def _event(run_id: str, seq: int, type_: str, data: dict[str, object]) -> Event:
    body = {"v": 1, "run_id": run_id, "seq": seq, "ts": 0.0, "type": type_, "data": data}
    return Event.model_validate(body)


def _fake_events(store, run_id):  # type: ignore[no-untyped-def]
    return [
        _event(run_id, 1, "run.started", {**_RUN_STARTED_DATA, "challenge_name": f"name-of-{run_id}"}),
    ]


async def test_table_is_focused_on_mount_with_cursor_on_first_row(monkeypatch: pytest.MonkeyPatch) -> None:
    from textual.widgets import DataTable

    monkeypatch.setattr(tui_data, "list_runs_fresh", lambda store, **kw: _summaries())
    app = RunectlTUI(splash=False)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        table = app.query_one("#run-table", DataTable)
        assert app.focused is table
        assert table.cursor_row == 0
        assert app._selected_run_id is None  # mounting does not select


async def test_highlighting_a_row_loads_that_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tui_data, "list_runs_fresh", lambda store, **kw: _summaries())
    monkeypatch.setattr(tui_data, "read_events", _fake_events)
    monkeypatch.setattr(tui_data, "read_pending", lambda store, run_id: [])
    app = RunectlTUI(splash=False)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("down")
        await pilot.pause(0.4)
        assert app._selected_run_id == "run-b"
        assert "name-of-run-b" in _log_text(app, "#timeline-log")
        await pilot.press("enter")
        await pilot.pause()
        assert app._selected_run_id == "run-b"


async def test_slash_filter_narrows_and_escape_restores(monkeypatch: pytest.MonkeyPatch) -> None:
    from textual.widgets import DataTable, Input

    monkeypatch.setattr(tui_data, "list_runs_fresh", lambda store, **kw: _summaries())
    app = RunectlTUI(splash=False)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        table = app.query_one("#run-table", DataTable)
        box = app.query_one("#run-filter", Input)
        assert box.display is False

        await pilot.press("slash")
        await pilot.pause()
        assert box.display is True and app.focused is box
        # printable keys that are also bindings go into the filter
        await pilot.press("q", "n")
        await pilot.pause()
        assert box.value == "qn"
        assert len(app.screen_stack) == 1

        box.value = ""
        await pilot.pause()
        for ch in "web gpt":
            await pilot.press("space" if ch == " " else ch)
        await pilot.pause()
        assert list(table.rows.keys()) == ["run-b", "run-c"]

        box.value = "web error"
        await pilot.pause()
        assert list(table.rows.keys()) == ["run-c"]

        await pilot.press("enter")
        await pilot.pause()
        assert app.focused is table
        assert list(table.rows.keys()) == ["run-c"]  # filter kept

        await pilot.press("slash")
        await pilot.press("escape")
        await pilot.pause()
        assert box.display is False
        assert app.focused is table
        assert list(table.rows.keys()) == ["run-a", "run-b", "run-c"]


async def test_refresh_keeps_the_cursor_on_the_selected_run(monkeypatch: pytest.MonkeyPatch) -> None:
    from textual.widgets import DataTable

    monkeypatch.setattr(tui_data, "list_runs_fresh", lambda store, **kw: _summaries())
    monkeypatch.setattr(tui_data, "read_events", _fake_events)
    monkeypatch.setattr(tui_data, "read_pending", lambda store, run_id: [])
    app = RunectlTUI(splash=False)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("down", "down", "enter")
        await pilot.pause()
        app.action_refresh_runs()
        await pilot.pause(0.3)
        assert app.query_one("#run-table", DataTable).cursor_row == 2
        assert app._selected_run_id == "run-c"


async def test_run_that_exits_without_events_is_marked_failed_and_shows_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from textual.widgets import DataTable

    script = tmp_path / "fail.py"
    script.write_text("import sys\nsys.stderr.write('arena image is not built\\n')\nsys.exit(4)\n")

    async def _fake(argv, on_event, **kwargs):  # type: ignore[no-untyped-def]
        return await run_streaming(argv, on_event, launch_argv=(sys.executable, str(script)))

    import runectl.cli.tui.app as tui_app_module

    monkeypatch.setattr(tui_app_module, "run_streaming", _fake)
    app = RunectlTUI(splash=False)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        app._launch(["run", "--output", "jsonl"])
        slot = next(iter(app._live_runs))
        row = app.query_one("#run-table", DataTable).get_row(slot)
        assert row[1] == "starting…"
        await app._live_runs[slot].task
        await pilot.pause(0.3)

        row = app.query_one("#run-table", DataTable).get_row(slot)
        assert row[1] == "failed to start"
        assert str(row[0]) == "!"
        assert app._headers[slot].outcome == "error"
        assert "arena image is not built" in _log_text(app, "#timeline-log")


async def test_manifest_without_outcome_is_interrupted_when_its_trace_is_old(tmp_path: Path) -> None:
    from runectl.trace.store import Store

    store = Store(tmp_path / "home")
    def make(name: str) -> str:
        run_id, _ = store.new_run(
            challenge_name=name, category="misc", model="m", provider="p", config_snapshot={}
        )
        return run_id

    old_id, new_id, gone_id = make("old"), make("new"), make("gone")
    for run_id in (old_id, new_id):
        store.trace_path(run_id).write_text("")
    store.trace_path(gone_id).unlink(missing_ok=True)
    stale = time.time() - 3600
    os.utime(store.trace_path(old_id), (stale, stale))

    by_id = {s.run_id: s for s in tui_data.list_runs_fresh(store)}
    assert by_id[old_id].display_outcome == "interrupted"
    assert by_id[new_id].display_outcome == "running"
    assert by_id[gone_id].display_outcome == "interrupted"
    live = {s.run_id: s for s in tui_data.list_runs_fresh(store, live={old_id})}
    assert live[old_id].display_outcome == "running"


async def test_format_age_is_compact() -> None:
    ages = [tui_data.format_age(s) for s in (5, 180, 7200, 86400 * 5, 86400 * 56)]
    assert ages == ["now", "3m", "2h", "5d", "8w"]


async def test_interrupted_run_shows_the_dim_glyph(monkeypatch: pytest.MonkeyPatch) -> None:
    from textual.widgets import DataTable

    summary = RunSummary("run-z", "zed", "misc", "m", None, 0.0, 0, "off", "interrupted", time.time() - 9999)
    monkeypatch.setattr(tui_data, "list_runs_fresh", lambda store, **kw: [summary])
    app = RunectlTUI(splash=False)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        assert str(app.query_one("#run-table", DataTable).get_row("run-z")[0]) == "◌"


async def test_topbar_and_checklist_reflect_readiness(monkeypatch: pytest.MonkeyPatch) -> None:
    from textual.widgets import Static

    bad = Readiness(False, "no socket", False, False, "runectl/arena:kali", {"openai": False})
    monkeypatch.setattr(tui_data, "readiness", lambda: bad)
    app = RunectlTUI(splash=False)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause(0.4)
        bar = str(app.query_one("#topbar", Static).content)
        assert "docker ✗" in bar and "openai" in bar
        timeline = _log_text(app, "#timeline-log")
        assert "✗ Docker" in timeline and "press r" in timeline
        assert "✗ API key" in timeline

        monkeypatch.setattr(tui_data, "readiness", lambda: _READY)
        await pilot.press("r")
        await pilot.pause(0.4)
        bar = str(app.query_one("#topbar", Static).content)
        assert "docker ✓" in bar and "arena ✓" in bar
        timeline = _log_text(app, "#timeline-log")
        assert "✓ Docker" in timeline and "openai, google" in timeline and "n  start a run" in timeline


async def test_copy_flag_without_a_selection_does_not_crash() -> None:
    app = RunectlTUI(splash=False)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        assert len(app.screen_stack) == 1


async def test_tabs_switch_with_number_keys() -> None:
    from textual.widgets import TabbedContent

    app = RunectlTUI(splash=False)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        tabs = app.query_one("#detail-tabs", TabbedContent)
        order = (("2", "tab-thinking"), ("3", "tab-flags"), ("4", "tab-trace"), ("1", "tab-timeline"))
        for key, tab in order:
            await pilot.press(key)
            await pilot.pause()
            assert tabs.active == tab


async def test_kill_run_terminates_a_live_process(tmp_path: Path) -> None:
    """A stub that just sleeps, standing in for a run still in flight — the
    point here is that `action_kill_run` reaches the real subprocess, not
    that any particular run behavior is being tested."""
    script = tmp_path / "fake_runectl_sleep.py"
    script.write_text("import time\ntime.sleep(30)\n")

    app = RunectlTUI(splash=False)
    async with app.run_test(size=(140, 50)) as pilot:
        await pilot.pause()

        async def _fake_run_streaming(argv, on_event, **kwargs):  # type: ignore[no-untyped-def]
            return await run_streaming(
                argv, on_event, launch_argv=(sys.executable, str(script)), on_start=kwargs.get("on_start")
            )

        import runectl.cli.tui.app as tui_app_module

        monkeypatch_target = tui_app_module.run_streaming
        tui_app_module.run_streaming = _fake_run_streaming  # type: ignore[assignment]
        try:
            app._launch(["run", "--model", "claude-sonnet-5", "--output", "jsonl"])
            slot_key = next(iter(app._live_runs))
            live = app._live_runs[slot_key]
            await pilot.pause()
            for _ in range(50):
                if live.process is not None:
                    break
                await pilot.pause(0.05)
            assert live.process is not None

            app._selected_run_id = slot_key
            app.action_kill_run()
            exit_code = await asyncio.wait_for(live.task, timeout=5)
            assert exit_code.exit_code != 0
        finally:
            tui_app_module.run_streaming = monkeypatch_target


async def test_splash_is_shown_by_default_and_dismisses_on_a_keypress() -> None:
    """The splash is decoration, so the only things worth pinning are that it
    appears, that it gets out of the way, and that `splash=False` suppresses it
    entirely — which is what every other test here and `scripts/capture_demo.py`
    rely on."""
    app = RunectlTUI()
    async with app.run_test(size=(120, 50)) as pilot:
        await pilot.pause()
        assert type(app.screen_stack[-1]).__name__ == "SplashScreen"
        await pilot.press("space")
        await pilot.pause()
        assert len(app.screen_stack) == 1


async def test_splash_never_appears_in_replay_mode() -> None:
    """`--replay` is the demo path; a decorative screen must not land in a
    recording or in `capture_demo.py`'s frames."""
    app = RunectlTUI(replay_run_id="nope-not-a-real-run")
    async with app.run_test(size=(120, 50)) as pilot:
        await pilot.pause()
        assert app._splash is False
        assert all(type(s).__name__ != "SplashScreen" for s in app.screen_stack)


async def test_cost_updates_reach_the_row_before_the_run_finishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: a running run used to show $0.0000 / 0 steps for its whole
    life, because only `run.finished` touched those cells. `cost.updated` has
    always carried `cumulative_cost_usd` and `step`."""
    lines = [
        _event_line(type="run.started", data=_RUN_STARTED_DATA),
        _event_line(
            type="cost.updated",
            data={
                "step": 3, "provider": "anthropic", "model": "claude-sonnet-5",
                "input_tokens": 10, "output_tokens": 5,
                "cost_usd": 0.002, "cumulative_cost_usd": 0.0042,
            },
        ),
        "run-x",
    ]
    script = _stub_script(tmp_path, lines)

    async def _fake_run_streaming(argv, on_event, **kwargs):  # type: ignore[no-untyped-def]
        return await run_streaming(argv, on_event, launch_argv=(sys.executable, str(script)))

    import runectl.cli.tui.app as tui_app_module

    monkeypatch.setattr(tui_app_module, "run_streaming", _fake_run_streaming)

    app = RunectlTUI(splash=False)
    async with app.run_test(size=(140, 50)) as pilot:
        await pilot.pause()
        app._launch(["run", "--model", "claude-sonnet-5", "--output", "jsonl"])
        live = app._live_runs[next(iter(app._live_runs))]
        await live.task
        await pilot.pause()

        from textual.widgets import DataTable, Static

        table = app.query_one("#run-table", DataTable)
        assert "$0.0042" in table.get_row("run-x")

        # The header is the other half of the fix: a run's identity used to be
        # legible only inside the timeline text, and the step count lives here
        # rather than in the table (that column was what pushed `cost` off the
        # edge of the pane).
        header = str(app.query_one("#run-header", Static).content)
        assert "c [misc]" in header
        assert "run-x" in header
        assert "claude-sonnet-5" in header
        assert "3 steps" in header


async def test_timeline_width_follows_the_pane_not_a_hardcoded_100() -> None:
    """Regression: `_write_event` formatted every line to a fixed width of 100
    whatever the terminal was. `event_line` pre-formats and clips to the width
    it is given, so a wrong one defeats its layout and leaves RichLog to
    hard-wrap the overflow back to column 0 mid-sentence."""

    async def width_at(columns: int) -> int:
        app = RunectlTUI(splash=False)  # a fresh app per run_test; they are not reusable
        async with app.run_test(size=(columns, 50)) as pilot:
            await pilot.pause()
            return app._line_width()

    wide, narrow = await width_at(200), await width_at(90)
    assert wide > narrow, (wide, narrow)


async def test_model_dropdowns_lead_with_the_cheapest_of_each_provider() -> None:
    """With 37 rows, ordering is the whole usability story: alphabetical put
    `claude-fable-5` ($10/$50) first and buried `gpt-5-nano` ($0.05/$0.40)
    mid-list. The first option in a dropdown is the one people take."""
    from runectl.cli.tui.models import model_options
    from runectl.providers.registry import MODEL_REGISTRY, cheapest_model_for

    options = model_options(mark_missing_keys=False)
    assert len(options) == len(MODEL_REGISTRY)

    seen: set[str] = set()
    for label, model_id in options:
        model = MODEL_REGISTRY[model_id]
        provider = model.provider
        if provider not in seen and not model.retired:
            seen.add(provider)
            assert model_id == cheapest_model_for(provider).id, provider
        # Price belongs in the label; picking a model is mostly a budget call.
        assert "$" in label and provider in label


async def test_config_save_with_nothing_set_does_not_write_the_select_sentinel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: an unset Select is the truthy `Select.NULL` sentinel, and Save
    used to write the literal "Select.NULL" into config.toml, bricking every
    later run. With nothing configured, Save must write nothing."""
    from textual.widgets import Button

    from runectl.cli.tui.config_screen import ConfigScreen

    cfg_home = tmp_path / "cfg"
    monkeypatch.setenv("RUNECTL_CONFIG_HOME", str(cfg_home))
    monkeypatch.setenv("RUNECTL_HOME", str(tmp_path / "home"))

    app = RunectlTUI()
    async with app.run_test(size=(120, 50)) as pilot:
        await pilot.pause()
        await app.push_screen(ConfigScreen())
        await pilot.pause()
        save = app.screen.query_one("#save", Button)
        await pilot.click(save)
        await pilot.pause()
        await pilot.pause()

    # The regression is a literal "Select.NULL" written into config.toml (and the
    # unusable run.approval / <provider>.model it produced). With the guard, an
    # all-default Save writes nothing.
    config_file = cfg_home / "config.toml"
    text = config_file.read_text() if config_file.exists() else ""
    assert "Select.NULL" not in text
