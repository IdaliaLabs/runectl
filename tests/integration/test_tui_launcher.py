"""The new-run launcher modal, hosted in a minimal app.

Nothing here needs Docker, a network or a real key: key presence is
monkeypatched and state lives under tmp_path.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from textual.app import App
from textual.widgets import Button, Collapsible, Input, Select, Static, Switch, TextArea

from runectl.cli.tui.launcher import LauncherScreen
from runectl.cli.tui.models import launcher_default_model, launcher_model_options
from runectl.providers.registry import MODEL_REGISTRY, cheapest_model_for
from runectl.trace.store import Store

pytestmark = pytest.mark.asyncio

ANTHROPIC = cheapest_model_for("anthropic").id
OPENAI = cheapest_model_for("openai").id
GOOGLE = cheapest_model_for("google").id


class Host(App[None]):
    def __init__(self) -> None:
        super().__init__()
        self.result: list[str] | None | str = "pending"

    def on_mount(self) -> None:
        self.push_screen(LauncherScreen(), self._done)

    def _done(self, value: list[str] | None) -> None:
        self.result = value


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RUNECTL_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("RUNECTL_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.chdir(tmp_path)
    _keys(monkeypatch, openai=True)


def _keys(monkeypatch: pytest.MonkeyPatch, **present: bool) -> None:
    table = {"anthropic": False, "openai": False, "google": False} | present
    monkeypatch.setattr("runectl.cli.tui.models.list_keys", lambda: table)
    monkeypatch.setattr("runectl.cli.tui.launcher.list_keys", lambda: table)


def _preview(app: App[None]) -> str:
    return str(app.screen.query_one("#launcher-preview", Static).content)


def _error(app: App[None]) -> str:
    return str(app.screen.query_one("#launcher-error", Static).content)


def _fill(app: App[None], name: str = "n1", category: str = "crypto") -> None:
    app.screen.query_one("#name", Input).value = name
    app.screen.query_one("#category", Select).value = category


async def test_default_preview_uses_a_keyed_model() -> None:
    app = Host()
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        assert _preview(app).startswith("runectl run")
        assert f"--model {OPENAI}" in _preview(app)
        assert "--record" in _preview(app)
        assert app.focused is app.screen.query_one("#name", Input)


async def test_name_category_and_multiline_description_build_argv() -> None:
    app = Host()
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        _fill(app)
        app.screen.query_one("#description", TextArea).text = "line one\nline two"
        app.screen.query_one("#flag_format", Input).value = r"flag\{.+\}"
        await pilot.pause()
        await pilot.press("ctrl+r")
        await pilot.pause()
        argv = app.result
        assert isinstance(argv, list)
        assert argv[0] == "run"
        assert argv[argv.index("--name") + 1] == "n1"
        assert argv[argv.index("--category") + 1] == "crypto"
        assert argv[argv.index("--description") + 1] == "line one\nline two"
        assert argv[argv.index("--flag-format") + 1] == r"flag\{.+\}"
        assert argv[argv.index("--output") + 1] == "jsonl"
        assert "--max-steps" not in argv


async def test_files_field_file_directory_and_missing(tmp_path: Path) -> None:
    (tmp_path / "one.bin").write_text("1")
    d = tmp_path / "pack"
    d.mkdir()
    (d / "b.txt").write_text("b")
    (d / "a.txt").write_text("a")
    (d / ".hidden").write_text("h")
    (d / "sub").mkdir()
    app = Host()
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        _fill(app)
        files = app.screen.query_one("#files", Input)
        files.value = "one.bin pack"
        await pilot.pause()
        assert _error(app) == ""
        assert "3 files" in str(app.screen.query_one("#files-count", Static).content)

        files.value = "one.bin nope.txt"
        await pilot.pause()
        await pilot.press("ctrl+r")
        await pilot.pause()
        assert "nope.txt" in _error(app)
        assert app.result == "pending"

        files.value = "one.bin pack"
        await pilot.pause()
        await pilot.press("ctrl+r")
        await pilot.pause()
        argv = app.result
        assert isinstance(argv, list)
        picked = [argv[i + 1] for i, a in enumerate(argv) if a == "--file"]
        assert picked == [
            str(tmp_path / "one.bin"),
            str(d / "a.txt"),
            str(d / "b.txt"),
        ]


async def test_challenge_toml_replaces_other_fields(tmp_path: Path) -> None:
    d = tmp_path / "chal"
    d.mkdir()
    (d / "chal.toml").write_text('name = "x"\ncategory = "crypto"\n')
    app = Host()
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        app.screen.query_one(Collapsible).collapsed = False
        _fill(app)
        app.screen.query_one("#flag_format", Input).value = "x"
        app.screen.query_one("#challenge", Input).value = "chal"
        await pilot.pause()
        await pilot.press("ctrl+r")
        await pilot.pause()
        argv = app.result
        assert isinstance(argv, list)
        assert argv[argv.index("--challenge") + 1] == str(d / "chal.toml")
        for flag in ("--name", "--category", "--description", "--file", "--flag-format"):
            assert flag not in argv


async def test_missing_challenge_toml_is_an_error() -> None:
    app = Host()
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        app.screen.query_one("#challenge", Input).value = "nowhere/chal.toml"
        await pilot.press("ctrl+r")
        await pilot.pause()
        assert "no such challenge file" in _error(app)
        assert app.result == "pending"


async def test_model_without_key_refuses_to_launch() -> None:
    app = Host()
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        _fill(app)
        app.screen.query_one("#model", Select).value = ANTHROPIC
        await pilot.pause()
        await pilot.press("ctrl+r")
        await pilot.pause()
        assert "no API key for anthropic. Close this form and press k" in _error(app)
        assert app.result == "pending"


async def test_required_fields_and_numeric_validation() -> None:
    app = Host()
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("ctrl+r")
        await pilot.pause()
        assert "name and category are required" in _error(app)
        _fill(app)
        app.screen.query_one("#max_cost", Input).value = "-1"
        app.screen.query_one("#max_steps", Input).value = "0"
        await pilot.pause()
        assert "max cost" in _error(app)
        assert "max steps" in _error(app)
        app.screen.query_one("#max_cost", Input).value = "0"
        app.screen.query_one("#max_steps", Input).value = "12"
        await pilot.pause()
        await pilot.press("ctrl+r")
        await pilot.pause()
        argv = app.result
        assert isinstance(argv, list)
        assert argv[argv.index("--max-cost") + 1] == "0"
        assert argv[argv.index("--max-steps") + 1] == "12"


async def test_enter_in_input_launches_and_escape_cancels() -> None:
    app = Host()
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        _fill(app)
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.result, list)

    app = Host()
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
        assert app.result is None

    app = Host()
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.click(app.screen.query_one("#cancel", Button))
        await pilot.pause()
        assert app.result is None


async def test_preselection_prefers_keyed_provider_and_last_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _keys(monkeypatch, google=True, openai=True)
    options = launcher_model_options()
    assert all(not MODEL_REGISTRY[v].retired for _, v in options)
    providers = [MODEL_REGISTRY[v].provider for _, v in options]
    assert providers[0] in ("google", "openai")
    first_unkeyed = next(i for i, p in enumerate(providers) if p == "anthropic")
    assert all(p != "anthropic" for p in providers[:first_unkeyed])
    assert all("no key" in label for label, v in options if MODEL_REGISTRY[v].provider == "anthropic")
    assert launcher_default_model(options) == options[0][1]

    store = Store()
    _, writer = store.new_run(
        challenge_name="c", category="misc", model=OPENAI, provider="openai", config_snapshot={}
    )
    writer.close()
    assert launcher_default_model(options) == OPENAI


async def test_preselection_ignores_last_run_without_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _, writer = Store().new_run(
        challenge_name="c",
        category="misc",
        model=ANTHROPIC,
        provider="anthropic",
        config_snapshot={},
    )
    writer.close()
    options = launcher_model_options()
    assert launcher_default_model(options) != ANTHROPIC
    assert MODEL_REGISTRY[launcher_default_model(options) or ""].provider == "openai"


async def test_preselection_with_no_store_and_no_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    _keys(monkeypatch)
    options = launcher_model_options()
    assert launcher_default_model(options) == options[0][1]


async def test_configured_default_model_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    from runectl import user_config

    other = [m.id for m in MODEL_REGISTRY.values() if m.provider == "openai" and not m.retired]
    target = other[-1]
    user_config.set_value("openai", "model", target)
    assert launcher_default_model(launcher_model_options()) == target


async def test_thinking_follows_provider_until_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    from runectl import user_config

    _keys(monkeypatch, openai=True, anthropic=True)
    user_config.set_value("openai", "thinking", "low")
    user_config.set_value("anthropic", "thinking", "high")
    app = Host()
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        thinking = app.screen.query_one("#thinking", Select)
        model = app.screen.query_one("#model", Select)
        assert MODEL_REGISTRY[str(model.value)].provider == "anthropic"
        assert thinking.value == "high"
        model.value = OPENAI
        await pilot.pause()
        assert thinking.value == "low"
        model.value = ANTHROPIC
        await pilot.pause()
        assert thinking.value == "high"
        thinking.value = "medium"
        await pilot.pause()
        model.value = OPENAI
        await pilot.pause()
        assert thinking.value == "medium"


async def test_record_default_and_switch_off() -> None:
    app = Host()
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        _fill(app)
        assert "--record" in _preview(app)
        app.screen.query_one("#record", Switch).value = False
        await pilot.pause()
        assert "--record" not in _preview(app)
        await pilot.press("ctrl+r")
        await pilot.pause()
        assert isinstance(app.result, list)
        assert "--record" not in app.result


async def test_preview_is_shell_quoted_and_description_shortened() -> None:
    app = Host()
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        _fill(app, name="my run")
        app.screen.query_one("#description", TextArea).text = "x" * 200 + "\nmore"
        await pilot.pause()
        preview = _preview(app)
        assert "--name 'my run'" in preview
        assert "x" * 41 not in preview
        assert "…" in preview
        await pilot.press("ctrl+r")
        await pilot.pause()
        assert isinstance(app.result, list)
        assert app.result[app.result.index("--description") + 1].startswith("x" * 200)


async def test_approval_and_cost_defaults_come_from_config() -> None:
    from runectl import user_config

    user_config.set_value("run", "approval", "strict")
    user_config.set_value("run", "max_cost", "2.5")
    app = Host()
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        assert app.screen.query_one("#approval", Select).value == "strict"
        assert app.screen.query_one("#max_cost", Input).value == "2.5"
