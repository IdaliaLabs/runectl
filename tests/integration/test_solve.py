"""Several attempts at one challenge: who wins, who is stopped, what is reported."""

from __future__ import annotations

import io
import threading
import time
from dataclasses import replace

import pytest
from typer.testing import CliRunner

from runectl import engine
from runectl.cli.app import app
from runectl.cli.arena_cmd import ask
from runectl.engine import RunRequest, RunResult, solve
from runectl.errors import ProviderError, SandboxError, UsageError
from runectl.loop.runner import RunOutcome, StopSignal
from runectl.loop.state import Challenge

CHALLENGE = Challenge(name="c", category="misc", description="d")
A, B = "claude-sonnet-5", "gpt-5-mini"


def _outcome(kind: str, flag: str | None = None) -> RunOutcome:
    codes = {"solved": 0, "candidate": 2, "exhausted": 3, "stopped": 130}
    return RunOutcome(kind, flag, codes[kind], steps_used=1, cost_usd=0.01)  # type: ignore[arg-type]


def _script(monkeypatch: pytest.MonkeyPatch, *steps: object) -> list[str]:
    """Each attempt takes the next step: an outcome, an exception, or "wait for stop"."""
    started: list[str] = []
    lock = threading.Lock()
    queue = list(steps)

    def fake(_challenge: Challenge, request: RunRequest, **kwargs: object) -> RunResult:
        with lock:
            step = queue.pop(0)
            started.append(request.model)
            number = len(started)
        if step == "wait":
            stop = kwargs["stop"]
            assert isinstance(stop, StopSignal)
            for _ in range(500):
                if stop.is_set():
                    return RunResult(f"run-{number}", _outcome("stopped"))
                time.sleep(0.01)
            raise AssertionError("never stopped")
        if isinstance(step, Exception):
            raise step
        assert isinstance(step, RunOutcome)
        return RunResult(f"run-{number}", step)

    monkeypatch.setattr(engine, "execute_run", fake)
    return started


def test_the_first_solve_stops_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    started = _script(monkeypatch, "wait", _outcome("solved", "flag{x}"))
    result = solve(CHALLENGE, RunRequest(model=A), models=(A, B), attempts=3, parallel=2)
    assert (result.outcome, result.flag, result.exit_code) == ("solved", "flag{x}", 0)
    assert len(started) == 2  # the other four never began
    assert result.cost_usd == pytest.approx(0.02)


def test_attempts_run_one_after_another_until_one_solves(monkeypatch: pytest.MonkeyPatch) -> None:
    started = _script(monkeypatch, _outcome("exhausted"), _outcome("solved", "flag{x}"))
    result = solve(CHALLENGE, RunRequest(model=A), models=(A, B), attempts=2)
    assert (started, result.winner) == ([A, B], "run-2")


def test_agreement_needs_the_same_flag_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    flags = ["flag{a}", "flag{b}", "flag{a}"]
    _script(monkeypatch, *[_outcome("solved", f) for f in flags])
    result = solve(CHALLENGE, RunRequest(model=A), attempts=5, agree=2)
    assert (result.outcome, result.flag, len(result.runs)) == ("solved", "flag{a}", 3)

    _script(monkeypatch, _outcome("solved", "flag{a}"), _outcome("solved", "flag{b}"))
    result = solve(CHALLENGE, RunRequest(model=A), attempts=2, agree=2)
    assert (result.outcome, result.exit_code) == ("candidate", 2)

    with pytest.raises(UsageError, match="at least 2 attempts"):
        solve(CHALLENGE, RunRequest(model=A), agree=2)


def test_one_provider_failing_does_not_end_the_race(monkeypatch: pytest.MonkeyPatch) -> None:
    _script(monkeypatch, ProviderError("down"), _outcome("solved", "flag{x}"))
    assert solve(CHALLENGE, RunRequest(model=A), models=(A, B)).outcome == "solved"


def test_errors_surface_when_nothing_ran(monkeypatch: pytest.MonkeyPatch) -> None:
    started = _script(monkeypatch, SandboxError("no docker"), _outcome("solved", "flag{x}"))
    with pytest.raises(SandboxError):
        solve(CHALLENGE, RunRequest(model=A), models=(A, B))
    assert len(started) == 1


def test_an_outside_stop_ends_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    _script(monkeypatch, "wait", "wait")
    stop = StopSignal()
    threading.Timer(0.05, stop.trigger).start()
    result = solve(CHALLENGE, RunRequest(model=A), models=(A, B), parallel=2, stop=stop)
    assert (result.outcome, result.exit_code) == ("stopped", 130)


def test_the_command_prints_only_the_flag_on_stdout(monkeypatch: pytest.MonkeyPatch) -> None:
    started = _script(monkeypatch, _outcome("solved", "flag{x}"))
    result = CliRunner().invoke(app, ["solve", "Decode this text", "-m", A])
    assert (result.exit_code, result.stdout) == (0, "flag{x}\n"), result.output
    assert started == [A]


def test_the_command_reports_expected_failures_in_one_line(monkeypatch: pytest.MonkeyPatch) -> None:
    _script(monkeypatch, replace(_outcome("exhausted")))
    assert CliRunner().invoke(app, ["solve", "x y", "-m", A]).exit_code == 3
    bad = CliRunner().invoke(app, ["solve", "x y", "-m", "no-such-model"])
    assert bad.exit_code == 6 and "Traceback" not in bad.output


def test_a_wrong_flag_is_wrong_for_every_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    answers: list[object] = []

    def fake(_challenge: Challenge, _request: RunRequest, **kwargs: object) -> RunResult:
        for flag in ("flag{told}", "flag{asked}"):
            answers.append(kwargs["verify"](flag, "finalized", ""))  # type: ignore[operator]
        return RunResult("r", _outcome("exhausted"))

    monkeypatch.setattr(engine, "execute_run", fake)
    asked: list[str] = []

    def operator(flag: str, _decision: str, _reason: str) -> tuple[bool, str]:
        asked.append(flag)
        return False, "the operator"

    challenge = CHALLENGE.model_copy(update={"ruled_out": ("flag{told}",)})
    solve(challenge, RunRequest(model=A), attempts=2, verify=operator)
    assert asked == ["flag{asked}"]
    assert answers == [(False, "the operator")] * 4


def test_a_question_does_not_reach_stdout(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for typed, expected in (("y\n", True), ("\n", False), ("", False)):
        monkeypatch.setattr("sys.stdin", io.StringIO(typed))
        assert ask("Is this the flag?") is expected
    assert capsys.readouterr().out == ""


def test_a_flag_that_looked_planted_comes_after_an_unconfirmed_solve(monkeypatch: pytest.MonkeyPatch) -> None:
    decoy = replace(_outcome("candidate", "flag{decoy}"), suspect=True)
    _script(monkeypatch, decoy, _outcome("solved", "flag{real}"))
    result = solve(CHALLENGE, RunRequest(model=A), attempts=2, agree=2)
    assert (result.outcome, result.flag) == ("candidate", "flag{real}")


def test_carried_notes_brief_the_next_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    briefs: list[str] = []

    def fake(challenge: Challenge, _request: RunRequest, **_: object) -> RunResult:
        briefs.append(challenge.notes)
        return RunResult(f"run-{len(briefs)}", _outcome("exhausted"))

    monkeypatch.setattr(engine, "execute_run", fake)
    monkeypatch.setattr(engine, "load_run", lambda run_id, **_: (None, iter(())))
    monkeypatch.setattr(engine, "notes_from", lambda _events, **_: "what ran before")
    solve(CHALLENGE, RunRequest(model=A), attempts=2, carry_notes=True)
    assert briefs == ["", "what ran before"]

    with pytest.raises(UsageError, match="one attempt at a time"):
        solve(CHALLENGE, RunRequest(model=A), attempts=2, agree=2, carry_notes=True)
