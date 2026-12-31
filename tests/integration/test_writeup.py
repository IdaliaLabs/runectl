"""`runectl writeup` describes only what the trace recorded."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from runectl.categories.loader import load as load_category
from runectl.cli.app import app
from runectl.cli.run_cmd import finish
from runectl.loop.runner import Runner
from runectl.loop.state import Challenge
from runectl.providers.base import Completion, ToolCallRequest, Usage
from runectl.providers.registry import resolve as resolve_model
from runectl.providers.scripted import ScriptedProvider
from runectl.sandbox.stub import StubSandbox, ok
from runectl.trace.store import Store


def _solve(replies: list[Completion], sandbox: StubSandbox) -> str:
    store = Store()
    challenge = Challenge(name="warmup", category="misc", description="Decode it.")
    model = resolve_model("claude-sonnet-5")
    run_id, writer = store.new_run(
        challenge_name="warmup", category="misc", model=model.id, provider=model.provider,
        config_snapshot={"challenge": challenge.model_dump(mode="json")},
    )
    sandbox.start()
    outcome = Runner(
        challenge=challenge, category=load_category("misc"), model=model,
        provider=ScriptedProvider(replies), sandbox=sandbox, writer=writer,
    ).run()
    finish(store, writer, run_id, outcome)
    return run_id


def _call(name: str, **arguments: str) -> Completion:
    return Completion(
        text="", tool_calls=(ToolCallRequest(id=name, name=name, arguments=arguments),),
        usage=Usage(input_tokens=10, output_tokens=5), stop_reason="tool_use",
    )


@pytest.fixture
def run_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("RUNECTL_HOME", str(tmp_path / "home"))
    return _solve(
        [
            _call("write_file", filename="solve.py", content="print('draft')"),
            _call("write_file", filename="solve.py", content="print('final')"),
            _call("write_file", filename="unused.py", content="print('never ran')"),
            _call("run_command", command="python3 solve.py", reasoning="Run the decoder."),
            _call("write_file", filename="solve.py", content="print('later idea')"),
            *[
                _call("submit_flag", flag="flag{```tick}", how_found="The decoder printed it.",
                      provenance=str(seq))
                for seq in range(1, 40)
            ],
        ],
        StubSandbox(script={"python3 solve.py": ok("flag{```tick}")}, default=ok("")),
    )


def test_a_writeup_has_the_working_script_and_not_the_dead_ends(run_id: str) -> None:
    text = CliRunner().invoke(app, ["writeup", run_id]).stdout
    assert text.startswith("# warmup")
    assert "Decode it." in text and "Run the decoder." in text
    assert "print('final')" in text
    assert "print('draft')" not in text and "never ran" not in text and "later idea" not in text
    assert "The decoder printed it." in text


def test_a_writeup_never_overwrites_a_file(run_id: str, tmp_path: Path) -> None:
    target = tmp_path / "w.md"
    assert CliRunner().invoke(app, ["writeup", run_id, "-o", str(target)]).exit_code == 0
    before = target.read_text()
    target.write_text(before + "my edits")
    assert CliRunner().invoke(app, ["writeup", run_id, "-o", str(target)]).exit_code == 6
    assert target.read_text().endswith("my edits")


def test_an_unknown_run_is_a_usage_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RUNECTL_HOME", str(tmp_path))
    assert CliRunner().invoke(app, ["writeup", "nope"]).exit_code == 6


def test_a_rejected_flag_is_not_presented_as_the_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RUNECTL_HOME", str(tmp_path / "home"))
    guess = _call("submit_flag", flag="flag{invented_guess}", how_found="I think so.", provenance="3")
    silent = Completion(
        text="", tool_calls=(), usage=Usage(input_tokens=1, output_tokens=1), stop_reason="end_turn"
    )
    run_id = _solve([guess, silent, silent, silent], StubSandbox(default=ok("nothing")))
    text = CliRunner().invoke(app, ["writeup", run_id]).stdout
    assert "invented_guess" not in text
    assert "exhausted" in text
