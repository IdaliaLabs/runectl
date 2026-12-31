"""`keys set` with no key argument: hidden prompt on a TTY, stdin when piped."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from runectl.cli import keys_cmd


@pytest.mark.parametrize("tty", [True, False])
def test_key_is_prompted_or_piped(monkeypatch: pytest.MonkeyPatch, tty: bool) -> None:
    stored: list[tuple[str, str]] = []
    prompted: list[bool] = []

    def prompt(text: str, *, hide_input: bool) -> str:
        prompted.append(hide_input)
        return "typed-key"

    stdin = SimpleNamespace(isatty=lambda: tty, read=lambda: "piped-key\n")
    monkeypatch.setattr(keys_cmd, "sys", SimpleNamespace(stdin=stdin))
    monkeypatch.setattr(keys_cmd.typer, "prompt", prompt)
    monkeypatch.setattr(keys_cmd, "set_key", lambda name, key: stored.append((name, key)))

    assert CliRunner().invoke(keys_cmd.app, ["set", "openrouter"]).exit_code == 0
    assert stored == [("openrouter", "typed-key" if tty else "piped-key")]
    assert prompted == ([True] if tty else [])


def test_local_takes_no_key() -> None:
    assert CliRunner().invoke(keys_cmd.app, ["set", "local", "x"]).exit_code != 0
