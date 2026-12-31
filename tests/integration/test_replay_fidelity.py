"""A replay must reproduce the run's outcome, not only its tool-call sequence.

The judge's re-derivation calls ``Sandbox.exec`` directly, so it must be traced and replayed.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from runectl.categories.loader import load as load_category
from runectl.loop.runner import Runner
from runectl.loop.state import Challenge
from runectl.providers.base import Completion, Message, ToolCallRequest, Usage
from runectl.providers.registry import resolve as resolve_model
from runectl.providers.replay import RecordingProvider
from runectl.providers.scripted import ScriptedProvider, Step
from runectl.sandbox.replay import exec_results_from_trace
from runectl.sandbox.stub import StubSandbox, ok
from runectl.trace.events import FlagRederived, ToolResultEvent
from runectl.trace.reader import TraceReader
from runectl.trace.store import Store

FLAG = "flag{re_derived_not_guessed}"
_BLOB = "ZmxhZ3tyZV9kZXJpdmVkX25vdF9ndWVzc2VkfQ=="
_DECODE = f"echo {_BLOB} | base64 -d"
_OBSERVATION_SEQ = re.compile(r"\[observation seq=(\d+)\]")

# The judge re-runs the cited command, so a second exec happens after the last tool call.
_SANDBOX_COMMANDS = {
    "ls -la /ctf/": ok("total 8\n-rw-r--r-- 1 ctf ctf 40 Jan  1 00:00 chal.txt"),
    "file /ctf/* 2>/dev/null": ok("/ctf/chal.txt: ASCII text"),
    "strings -a -n 8 /ctf/* 2>/dev/null | head -60": ok(_BLOB),
    "cat /ctf/chal.txt": ok(_BLOB),
    _DECODE: ok(FLAG),
}


@pytest.fixture
def runectl_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "runectl-home"
    monkeypatch.setenv("RUNECTL_HOME", str(home))
    return home


def _stub_sandbox() -> StubSandbox:
    return StubSandbox(script=dict(_SANDBOX_COMMANDS))


def _completions() -> list[Step]:
    """Two independent routes to the same string, then a cited submission."""

    def _call(step: int, name: str, arguments: dict[str, object]) -> Completion:
        return Completion(
            text="",
            tool_calls=(ToolCallRequest(id=f"call_{step}", name=name, arguments=arguments),),
            usage=Usage(input_tokens=100, output_tokens=20),
            stop_reason="tool_use",
        )

    return [
        _call(1, "run_command", {"command": "cat /ctf/chal.txt"}),
        _call(2, "run_command", {"command": _DECODE}),
        _submit_citing_the_decode,
    ]


def _submit_citing_the_decode(messages: Sequence[Message]) -> Completion:
    """Cites whatever seq the decode landed at."""
    seq = ""
    for message in reversed(messages):
        match = _OBSERVATION_SEQ.search(message.content)
        if match:
            seq = match.group(1)
            break
    return Completion(
        text="",
        tool_calls=(
            ToolCallRequest(
                id="call_3",
                name="submit_flag",
                arguments={
                    "flag": FLAG,
                    "how_found": "decoded the base64 blob in chal.txt",
                    "provenance": seq,
                },
            ),
        ),
        usage=Usage(input_tokens=140, output_tokens=18),
        stop_reason="tool_use",
    )


def _solve(store: Store, *, record: bool) -> tuple[str, object]:
    challenge = Challenge(
        name="rederive-01", category="misc", description="Decode this to find the flag."
    )
    model = resolve_model("claude-sonnet-5")
    run_id, writer = store.new_run(
        challenge_name=challenge.name,
        category=challenge.category,
        model=model.id,
        provider=model.provider,
        config_snapshot={
            "challenge": challenge.model_dump(mode="json"),
            "approval_policy": "gated",
        },
    )
    scripted: object = ScriptedProvider(_completions())
    if record:
        scripted = RecordingProvider(scripted, store.cassette_path(run_id))
    sandbox = _stub_sandbox()
    sandbox.start()
    runner = Runner(
        challenge=challenge,
        category=load_category("misc"),
        model=model,
        provider=scripted,  # type: ignore[arg-type]
        sandbox=sandbox,
        writer=writer,
    )
    outcome = runner.run()
    sandbox.stop()
    writer.close()
    store.finish_run(
        run_id,
        outcome=outcome.outcome,
        exit_code=outcome.exit_code,
        flag=outcome.flag,
        cost_usd=outcome.cost_usd,
        steps_used=outcome.steps_used,
        progress_steps=outcome.progress_steps,
        blocked_steps=outcome.blocked_steps,
    )
    return run_id, outcome


def test_the_judges_rederivation_is_recorded_in_the_trace(runectl_home: Path) -> None:
    store = Store()
    run_id, outcome = _solve(store, record=False)
    assert outcome.outcome == "solved"

    events = list(TraceReader(store.trace_path(run_id), store.artifacts_dir(run_id)))
    rederivations = [e.payload() for e in events if e.type == "flag.rederived"]
    assert len(rederivations) == 1, "the judge re-derived but the trace does not say so"
    payload = rederivations[0]
    assert isinstance(payload, FlagRederived)
    assert payload.matched is True
    assert payload.errored is False
    assert FLAG in payload.stdout
    assert payload.command == _DECODE


def test_rederivation_takes_its_place_in_the_replay_queue(runectl_home: Path) -> None:
    """The re-derivation must sit after the tool call it re-runs."""
    store = Store()
    run_id, _ = _solve(store, record=False)
    trace, artifacts = store.trace_path(run_id), store.artifacts_dir(run_id)

    kinds = [
        "rederived" if isinstance(e.payload(), FlagRederived) else "tool"
        for e in TraceReader(trace, artifacts)
        if isinstance(e.payload(), FlagRederived)
        or (
            isinstance(e.payload(), ToolResultEvent)
            and getattr(e.payload(), "tool", "") in {"run_command", "run_gdb", "search_flag"}
        )
    ]
    assert kinds[-1] == "rederived", "the re-derivation must be last, after the cited call"
    assert kinds.count("rederived") == 1

    queue = exec_results_from_trace(trace, artifacts)
    assert len(queue) == len(kinds)
    # The final queue entry is the re-derivation and carries the flag.
    assert FLAG in queue[-1].stdout


def test_replay_reproduces_the_outcome_not_just_the_sequence(runectl_home: Path) -> None:
    store = Store()
    run_id, outcome = _solve(store, record=True)
    assert outcome.outcome == "solved"

    env = {**os.environ, "RUNECTL_HOME": str(runectl_home)}
    replay = subprocess.run(
        [sys.executable, "-m", "runectl", "replay", run_id, "--check"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert replay.returncode == 0, replay.stderr
    assert "OK:" in replay.stdout

    replay_run_id = replay.stdout.splitlines()[0].strip()
    original = Store().read_manifest(run_id)
    replayed = Store().read_manifest(replay_run_id)
    assert replayed.outcome == original.outcome == "solved"
    assert replayed.flag == original.flag == FLAG
    assert replayed.steps_used == original.steps_used


@pytest.mark.parametrize("errored", [False, True])
def test_rederivation_event_survives_a_write_read_round_trip(
    runectl_home: Path, errored: bool
) -> None:
    """An unregistered payload would be silently dropped by the reader."""
    store = Store()
    run_id, writer = store.new_run(
        challenge_name="c", category="misc", model="claude-sonnet-5",
        provider="anthropic", config_snapshot={},
    )
    writer.emit(
        FlagRederived(
            step=1, source_seq=7, command="echo hi", matched=not errored,
            stdout="" if errored else FLAG, stderr="boom" if errored else "",
            exit_code=-1 if errored else 0, duration_s=0.1, errored=errored,
        )
    )
    writer.close()

    events = list(TraceReader(store.trace_path(run_id), store.artifacts_dir(run_id)))
    assert [e.type for e in events] == ["flag.rederived"]
    payload = events[0].payload()
    assert isinstance(payload, FlagRederived)
    assert payload.errored is errored
    assert payload.source_seq == 7

    # An errored re-derivation still occupies a queue slot.
    queue = exec_results_from_trace(store.trace_path(run_id), store.artifacts_dir(run_id))
    assert len(queue) == 1
    assert queue[0].ok is not errored
