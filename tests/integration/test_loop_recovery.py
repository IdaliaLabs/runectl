"""What the loop does with replies and commands that go wrong: a reply cut off at the
output limit, a provider refusal, a model that stops acting, a command that times out."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from runectl.categories.loader import load as load_category
from runectl.cli.run_cmd import challenge_from_file, needs_network
from runectl.errors import UsageError
from runectl.flags.judge import FlagJudge, ToolObservation
from runectl.loop.runner import Runner, RunOutcome
from runectl.loop.state import Challenge
from runectl.progress.tracker import ProgressTracker
from runectl.providers.base import Completion, Message, ToolCallRequest, Usage
from runectl.providers.registry import ThinkingLevel
from runectl.providers.registry import resolve as resolve_model
from runectl.providers.scripted import ScriptedProvider
from runectl.sandbox.base import ExecResult, Sandbox
from runectl.sandbox.stub import StubSandbox, ok
from runectl.tools.dispatch import ToolDispatcher
from runectl.tools.schema import ToolSchema
from runectl.trace.events import ErrorEvent, ProgressScored, ToolCall
from runectl.trace.reader import load_run
from runectl.trace.store import Store


class _Recorder(ScriptedProvider):
    """A scripted provider that keeps the messages of its last request."""

    messages: tuple[Message, ...] = ()

    def complete(
        self, *, system: str, messages: Sequence[Message], tools: Sequence[ToolSchema],
        max_tokens: int, thinking: ThinkingLevel = "off",
    ) -> Completion:
        self.messages = tuple(messages)
        return super().complete(
            system=system, messages=messages, tools=tools, max_tokens=max_tokens, thinking=thinking
        )


def _reply(stop_reason: str, *, command: str | None = None, text: str = "") -> Completion:
    calls = (
        (ToolCallRequest(id="c1", name="run_command", arguments={"command": command}),)
        if command
        else ()
    )
    return Completion(
        text=text, tool_calls=calls, usage=Usage(input_tokens=10, output_tokens=5),
        stop_reason=stop_reason,
    )


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RUNECTL_HOME", str(tmp_path / "home"))


def _run(
    replies: list[Completion], *, sandbox: Sandbox | None = None, flag_format: str | None = None
) -> tuple[RunOutcome, _Recorder, list[object]]:
    store = Store()
    challenge = Challenge(name="c", category="misc", description="d", flag_format=flag_format)
    model = resolve_model("claude-sonnet-5")
    run_id, writer = store.new_run(
        challenge_name="c", category="misc", model=model.id, provider=model.provider,
        config_snapshot={},
    )
    box = sandbox or StubSandbox(default=ok("hi"))
    box.start()
    provider = _Recorder(replies)
    outcome = Runner(
        challenge=challenge, category=load_category("misc"), model=model, provider=provider,
        sandbox=box, writer=writer,
    ).run()
    writer.close()
    return outcome, provider, [event.payload() for event in load_run(run_id, store=store)[1]]


def test_the_model_is_told_the_flag_format() -> None:
    _, provider, _ = _run([_reply("end_turn")] * 3, flag_format=r"csictf\{\w+\}")
    assert r"csictf\{\w+\}" in provider.messages[0].content


def test_a_cut_off_tool_call_is_not_executed_and_the_model_is_told_why() -> None:
    outcome, provider, events = _run([_reply("max_tokens", command="rm -rf /ctf/par")] * 3)
    assert not [e for e in events if isinstance(e, ToolCall)]
    assert "output limit" in provider.messages[-1].content
    assert outcome.outcome == "exhausted"


def test_a_refusal_ends_the_run_with_a_provider_exit_code() -> None:
    outcome, _, events = _run([_reply("refusal")])
    assert (outcome.outcome, outcome.exit_code, outcome.steps_used) == ("error", 5, 1)
    assert [e.kind for e in events if isinstance(e, ErrorEvent)] == ["refusal"]


def test_a_model_that_stops_acting_ends_the_run() -> None:
    acting = _reply("tool_use", command="ls")
    silent = _reply("end_turn", text="I could not find it.")
    outcome, _, _ = _run([silent, silent, acting, silent, silent, silent])
    assert (outcome.outcome, outcome.steps_used) == ("exhausted", 6)


class _TimedOut(StubSandbox):
    timeouts: list[int]

    def exec(self, argv_or_script: str, *, timeout_s: int) -> ExecResult:
        self.timeouts = [*getattr(self, "timeouts", []), timeout_s]
        return ExecResult(
            ok=False, stdout="", stderr="", exit_code=124, duration_s=float(timeout_s)
        )


def test_a_timeout_says_so_and_names_the_way_out() -> None:
    dispatcher = ToolDispatcher(_TimedOut())
    short = dispatcher.dispatch("run_command", {"command": "x"})
    long = dispatcher.dispatch("run_command", {"command": "x", "long_running": True})
    assert "stopped after 30s" in short.stderr and "long_running" in short.stderr
    assert "stopped after 600s" in long.stderr and "long_running" not in long.stderr


def test_a_slow_solver_is_rederived_with_the_time_it_needed() -> None:
    sandbox = _TimedOut()
    source = ToolObservation(
        seq=5, stdout="flag{slow_but_right}", stderr="", command="python3 s.py",
        shell_command="python3 s.py", duration_s=200.0,
    )
    FlagJudge(sandbox=sandbox).judge(
        flag="flag{slow_but_right}", history=[source], fallback_seq=6, provenance="5"
    )
    assert sandbox.timeouts == [400]


def test_citing_a_retyped_copy_falls_back_to_the_first_clean_sighting() -> None:
    """A correct flag was rejected because the model had since typed its value into
    a check and cited that output instead of the solver's."""
    flag = "flag{decoded_value}"
    solver = ToolObservation(
        seq=10, stdout=flag, stderr="", command="python3 solve.py", shell_command="python3 solve.py"
    )
    retyped = ToolObservation(
        seq=20, stdout=flag, stderr="", command=f"echo {flag}", shell_command=f"echo {flag}"
    )
    sandbox = StubSandbox(script={"python3 solve.py": ok(flag)}, default=ok("not re-run"))
    sandbox.start()
    judge = FlagJudge(sandbox=sandbox)

    verdict = judge.judge(flag=flag, history=[solver, retyped], fallback_seq=21, provenance="20")
    assert (verdict.decision, verdict.provenance_seq) == ("finalized", 10)

    alone = judge.judge(flag=flag, history=[retyped], fallback_seq=21, provenance="20")
    assert alone.decision == "rejected"


# --- budgets: the blocks that recorded runs show were wrong ---------------------


def test_writing_a_script_is_not_a_miss() -> None:
    tracker = ProgressTracker(category=load_category("crypto"))
    for step in range(1, 8):
        command = f"cat > /ctf/factor{step}.py <<'EOF'\nfactor(n)\nEOF"
        assert not tracker.check_budget(command).blocked
        tracker.record(command, "", ok=True, step=step)
    assert tracker.due_shift() is None


def test_a_failing_command_that_redirects_is_still_blocked() -> None:
    tracker = ProgressTracker(category=load_category("crypto"))
    for step in (1, 2):
        tracker.record("python3 solve.py > out.txt", "Traceback", ok=False, step=step)
    assert tracker.check_budget("python3 solve.py > out.txt").blocked


def test_the_loop_does_not_score_a_silent_command_as_progress() -> None:
    write = _reply("tool_use", command="cat > a.py <<'EOF'\nx\nEOF")
    outcome, provider, events = _run(
        [write, *[_reply("end_turn")] * 3], sandbox=StubSandbox(default=ok(""))
    )
    assert "(no output, exit code 0)" in provider.messages[2].content
    assert outcome.progress_steps == 0
    assert [e.family for e in events if isinstance(e, ProgressScored)] == ["write"]


def test_a_rewritten_script_may_run_again() -> None:
    tracker = ProgressTracker(category=load_category("pwn"))
    for step in (1, 2):
        tracker.record("python3 solve.py", f"Traceback {step}", ok=False, step=step)
    assert tracker.check_budget("python3 solve.py").blocked
    tracker.note_file_written("solve.py")
    assert not tracker.check_budget("python3 solve.py").blocked


def test_plain_tools_are_never_blocked_as_a_family() -> None:
    tracker = ProgressTracker(category=load_category("osint"))
    for step in range(1, 7):
        tracker.record(f"ls /nope{step}", f"no such file {step}", ok=False, step=step)
    assert not tracker.check_budget("ls /ctf").blocked


def test_progress_elsewhere_lifts_a_family_block() -> None:
    tracker = ProgressTracker(category=load_category("web"))
    for step, tool in enumerate(("ffuf a", "gobuster b", "wfuzz c", "dirb d"), start=1):
        tracker.record(tool, f"0 results {step}", ok=True, step=step)
    assert tracker.check_budget("ffuf e").blocked
    tracker.record("curl http://x/", "HTTP/1.1 200 OK", ok=True, step=5)
    assert not tracker.check_budget("ffuf e").blocked


# --- challenge files: services and remote targets -------------------------------


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("Connect with nc chal.example.org 1337", True),
        ("The oracle is at 10.0.0.5:9000", True),
        ("Visit http://chal.example.org/", True),
        ("Factor n = 86812553978993 to read the message. e = 3", False),
        ("Use the key in enc.txt.", False),
        ("Built with OpenSSL 1.1 2021 and python 3.12 64 bit.", False),
        ("mt19937.py 624 outputs; see chall.py:42. The server is up to date.", False),
        ("Background reading: https://github.com/x/y", False),
        ("The capture shows traffic to 10.0.0.5:443.", False),
    ],
)
def test_an_offline_category_goes_online_only_for_a_named_target(
    description: str, expected: bool
) -> None:
    challenge = Challenge(name="c", category="crypto", description=description)
    assert needs_network(challenge, "none") is expected
    assert needs_network(challenge, "bridge") is False


def _chal(tmp_path: Path, service: str) -> Path:
    path = tmp_path / "chal.toml"
    path.write_text(f'name = "s"\ncategory = "web"\n[service]\n{service}\n')
    return path


def test_a_service_table_is_parsed(tmp_path: Path) -> None:
    (tmp_path / "service").mkdir()
    challenge = challenge_from_file(_chal(tmp_path, 'command = "python3 app.py"\nport = 8000'))
    assert challenge.service is not None
    assert (challenge.service.port, challenge.service.directory.name) == (8000, "service")
    assert challenge.files == ()


@pytest.mark.parametrize(
    "service",
    [
        'command = "x"\nport = 99999',
        'port = 80',
        'command = "x"\nport = 80\nprivileged = true',
        'command = "x"\nport = 80\ndir = "../.."',
        'command = "x"\nport = 80\ndir = "missing"',
    ],
)
def test_a_bad_service_table_is_a_usage_error(tmp_path: Path, service: str) -> None:
    (tmp_path / "service").mkdir()
    with pytest.raises(UsageError):
        challenge_from_file(_chal(tmp_path, service))
