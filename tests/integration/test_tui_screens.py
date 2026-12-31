"""The modal screens in isolation, hosted in a minimal App (no RunectlTUI).

Nothing here spawns a process or touches Docker, the keyring or a provider:
`run_once`, `list_keys` and `arena_build.inspect` are patched where each screen
imports them.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from textual.app import App
from textual.screen import Screen
from textual.widgets import Input, Static

from runectl.cli.tui import arena_screen, bench_screen, config_screen, keys_screen, models_screen
from runectl.errors import SandboxError

pytestmark = pytest.mark.asyncio

SECRET = "sk-test-SECRET-0123456789"


class Host(App[None]):
    def __init__(self, screen: Screen[None]) -> None:
        super().__init__()
        self._screen = screen

    def on_mount(self) -> None:
        self.push_screen(self._screen)


class Calls:
    def __init__(self, replies: dict[tuple[str, ...], tuple[int, str]] | None = None) -> None:
        self.calls: list[tuple[list[str], str | None]] = []
        self.replies = replies or {}

    async def __call__(
        self, argv: list[str], *, input_text: str | None = None, **_: object
    ) -> tuple[int, str]:
        self.calls.append((list(argv), input_text))
        return self.replies.get(tuple(argv), (0, ""))


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Calls:
    monkeypatch.setenv("RUNECTL_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("RUNECTL_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(
        keys_screen, "list_keys", lambda: {"anthropic": True, "openai": False, "google": False}
    )
    monkeypatch.setattr(models_screen, "list_keys", lambda: {"anthropic": True})
    monkeypatch.setattr("runectl.cli.tui.models.list_keys", lambda: {"anthropic": True})
    calls = Calls()
    monkeypatch.setattr(keys_screen, "run_once", calls)
    monkeypatch.setattr(config_screen, "run_once", calls)
    monkeypatch.setattr(
        arena_screen.arena_build,
        "inspect",
        lambda **_: arena_build_status(),
    )
    return calls


def arena_build_status() -> object:
    from runectl.sandbox.arena_build import ArenaStatus

    return ArenaStatus(
        tag="runectl/arena:kali", image_id="sha256:0123456789abcdef", built_fingerprint="a",
        expected_fingerprint="a", architecture="amd64",
    )


SCREENS = [
    keys_screen.KeysScreen,
    config_screen.ConfigScreen,
    arena_screen.ArenaScreen,
    bench_screen.BenchScreen,
    models_screen.ModelsScreen,
]


@pytest.mark.parametrize("screen_cls", SCREENS)
async def test_screen_mounts_and_escape_closes(screen_cls: type[Screen[None]]) -> None:
    app = Host(screen_cls())
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, screen_cls)
        await pilot.press("escape")
        await pilot.pause()
        assert not isinstance(app.screen, screen_cls)


async def test_keys_screen_focuses_first_unset_provider() -> None:
    app = Host(keys_screen.KeysScreen())
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert app.screen.focused is not None
        assert app.screen.focused.id == "input-openai"


async def test_keys_enter_sets_on_stdin_then_checks(isolated: Calls) -> None:
    isolated.replies[("keys", "check", "openai")] = (0, "openai: valid")
    app = Host(keys_screen.KeysScreen())
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.click("#input-openai")
        await pilot.press(*SECRET)
        await pilot.press("enter")
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert isolated.calls == [
            (["keys", "set", "openai"], SECRET),
            (["keys", "check", "openai"], None),
        ]
        assert all(SECRET not in arg for argv, _ in isolated.calls for arg in argv)
        assert app.screen.query_one("#input-openai", Input).value == ""


async def test_keys_screen_renders_valid_and_rejected(
    isolated: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        keys_screen, "list_keys", lambda: {"anthropic": True, "openai": True, "google": True}
    )
    isolated.replies[("keys", "check")] = (
        6,
        "anthropic: valid\nopenai: not set\ngoogle: rejected (API key not valid)",
    )
    app = Host(keys_screen.KeysScreen())
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.click("#check-all")
        await app.workers.wait_for_complete()
        await pilot.pause()
        anthropic = str(app.screen.query_one("#status-anthropic", Static).render())
        google = str(app.screen.query_one("#status-google", Static).render())
        assert "valid" in anthropic
        assert "rejected: API key not valid" in google


async def test_config_with_nothing_changed_writes_nothing(isolated: Calls) -> None:
    app = Host(config_screen.ConfigScreen())
    async with app.run_test(size=(120, 50)) as pilot:
        await pilot.pause()
        await pilot.click("#save")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert isolated.calls == []
        assert "Nothing changed" in str(app.screen.query_one("#config-message", Static).render())


async def test_config_writes_only_the_changed_max_cost(isolated: Calls) -> None:
    app = Host(config_screen.ConfigScreen())
    async with app.run_test(size=(120, 50)) as pilot:
        await pilot.pause()
        app.screen.query_one("#run-max-cost", Input).value = "7"
        await pilot.click("#save")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert [argv for argv, _ in isolated.calls] == [["config", "set", "run.max_cost", "7"]]


async def test_config_surfaces_a_failing_set(isolated: Calls) -> None:
    isolated.replies[("config", "set", "run.max_cost", "abc")] = (6, "max_cost must be a number")
    app = Host(config_screen.ConfigScreen())
    async with app.run_test(size=(120, 50)) as pilot:
        await pilot.pause()
        app.screen.query_one("#run-max-cost", Input).value = "abc"
        await pilot.click("#save")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert "max_cost must be a number" in str(
            app.screen.query_one("#config-message", Static).render()
        )


async def test_arena_renders_docker_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(**_: object) -> object:
        raise SandboxError("cannot reach the Docker daemon")

    monkeypatch.setattr(arena_screen.arena_build, "inspect", boom)
    app = Host(arena_screen.ArenaScreen())
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        text = str(app.screen.query_one("#arena-status", Static).render())
        assert "cannot reach the Docker daemon" in text
        assert "Docker Desktop or OrbStack" in text


async def test_arena_shows_tag_and_short_id() -> None:
    app = Host(arena_screen.ArenaScreen())
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        text = str(app.screen.query_one("#arena-status", Static).render())
        assert "runectl/arena:kali" in text
        assert "0123456789ab" in text
