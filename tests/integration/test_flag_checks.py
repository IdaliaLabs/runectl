"""Checks on a submitted flag that need more than text in one command's output."""

from __future__ import annotations

from pathlib import Path

import pytest

from runectl.categories.loader import load as load_category
from runectl.loop.runner import Runner, RunOutcome, StopSignal, Verify
from runectl.loop.state import Challenge
from runectl.providers.base import Completion, ToolCallRequest, Usage
from runectl.providers.registry import resolve as resolve_model
from runectl.providers.scripted import ScriptedProvider
from runectl.sandbox.base import ExecResult
from runectl.sandbox.stub import StubSandbox, ok
from runectl.tools.dispatch import image_exec_output
from runectl.tools.results import ImagePart
from runectl.trace.events import FlagDecision, ImageReread
from runectl.trace.reader import load_run
from runectl.trace.store import Store

PICTURE = ImagePart(media_type="image/png", data="AAAA")


class _Box(StubSandbox):
    """Prints `output`, or a picture when asked for one."""

    output = "flag{plain_text}"

    def exec(self, argv_or_script: str, *, timeout_s: int) -> ExecResult:
        if "base64" in argv_or_script:
            return ok(image_exec_output("loaded PNG image 4x4", PICTURE))
        return ok(self.output)


def _call(name: str, **arguments: object) -> Completion:
    return Completion(
        text="", tool_calls=(ToolCallRequest(id="c", name=name, arguments=arguments),),
        usage=Usage(input_tokens=1, output_tokens=1), stop_reason="tool_use",
    )


def _say(text: str) -> Completion:
    return Completion(
        text=text, tool_calls=(), usage=Usage(input_tokens=1, output_tokens=1), stop_reason="end_turn"
    )


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RUNECTL_HOME", str(tmp_path / "home"))


def _run(
    replies: list[Completion], *, output: str | None = None, verify: Verify | None = None,
    stop: StopSignal | None = None, notes: str = "",
) -> tuple[RunOutcome, list[object], Runner]:
    store = Store()
    model = resolve_model("claude-sonnet-5")
    run_id, writer = store.new_run(
        challenge_name="c", category="misc", model=model.id, provider=model.provider, config_snapshot={}
    )
    box = _Box()
    if output is not None:
        box.output = output
    box.start()
    runner = Runner(
        challenge=Challenge(
            name="c", category="misc", description="The flag looks like flag{...}", notes=notes
        ),
        category=load_category("misc"), model=model, provider=ScriptedProvider(replies), sandbox=box,
        writer=writer, verify=verify, stop=stop,
    )
    outcome = runner.run()
    writer.close()
    return outcome, [e.payload() for e in load_run(run_id, store=store)[1]], runner


def _seq(runner: Runner) -> int:
    return runner.state.tool_observations[-1].seq


def _submit(flag: str, seq: int) -> Completion:
    return _call("submit_flag", flag=flag, how_found="seen", provenance=str(seq))


VIEW = _call("view_image", path="a.png", reasoning="look")
FIRST_SEQ = _seq(_run([VIEW, *[_say("")] * 3])[2])


def test_a_flag_in_a_picture_counts_when_a_second_reading_agrees() -> None:
    outcome, events, _ = _run([VIEW, _submit("flag{on_the_sign}", FIRST_SEQ), _say("flag{on_the _sign}")])
    assert (outcome.outcome, outcome.flag) == ("solved", "flag{on_the_sign}")
    assert [e.text for e in events if isinstance(e, ImageReread)] == ["flag{on_the _sign}"]


def test_a_flag_in_a_picture_is_refused_when_the_second_reading_differs() -> None:
    outcome, _, _ = _run(
        [VIEW, _submit("flag{on_the_sign}", FIRST_SEQ), _say("no entry"), *[_say("")] * 3]
    )
    assert outcome.outcome == "exhausted"


def test_hex_for_readable_text_is_questioned_once() -> None:
    flag = "flag{" + b"not_done_yet".hex() + "}"
    ask = _call("run_command", command="python3 s.py")
    again = [_submit(flag, FIRST_SEQ)] * 2
    outcome, events, _ = _run([ask, *again], output=flag)
    decisions = [e for e in events if isinstance(e, FlagDecision)]
    assert [d.decision for d in decisions] == ["rejected", "finalized"]
    assert "last decoding step" in decisions[0].reason
    assert outcome.outcome == "solved"


def test_a_wrong_answer_from_outside_sends_the_model_back() -> None:
    asked: list[str] = []

    def verify(flag: str, _decision: str, _reason: str) -> tuple[bool, str]:
        asked.append(flag)
        return False, "the scoreboard"

    submit = _submit("flag{plain_text}", FIRST_SEQ)
    ask = _call("run_command", command="python3 s.py")
    outcome, events, runner = _run([ask, submit, submit, *[_say("")] * 3], verify=verify)
    assert (outcome.outcome, outcome.flag, asked) == ("exhausted", None, ["flag{plain_text}"])
    assert [e.by for e in events if isinstance(e, FlagDecision)] == ["judge", "the scoreboard"]
    replies = [m.content for m in runner.state.history if m.tool_name == "submit_flag"]
    assert len(replies) == 2 and all("the scoreboard says it is wrong" in r for r in replies)


def test_a_right_answer_from_outside_settles_a_held_flag() -> None:
    ask = _call("run_command", command="printf 'plain_''text'")
    outcome, _, _ = _run(
        [ask, _submit("flag{plain_text}", FIRST_SEQ)], verify=lambda *_: (True, "the operator")
    )
    assert outcome.outcome == "solved"


def test_stop_ends_the_run_between_steps_and_notes_reach_the_model() -> None:
    stop = StopSignal()
    stop.trigger()
    outcome, _, runner = _run([], stop=stop, notes="look at the header")
    assert (outcome.outcome, outcome.exit_code) == ("stopped", 130)
    assert "look at the header" in runner.state.history[0].content


def test_a_flag_that_only_looked_planted_is_held_when_nothing_better_turns_up() -> None:
    look = _call("run_command", command="pdftotext a.pdf -", reasoning="read it")
    quiet = [_say("")] * 3
    outcome, events, _ = _run(
        [look, _submit("flag{under_the_bar}", FIRST_SEQ), *quiet],
        output="This is not the flag, keep looking\nflag{under_the_bar}",
    )
    assert (outcome.outcome, outcome.flag, outcome.exit_code) == ("candidate", "flag{under_the_bar}", 2)
    decisions = [e.decision for e in events if isinstance(e, FlagDecision)]
    assert decisions == ["rejected", "pending"]


@pytest.mark.parametrize("times", [1, 2])
def test_a_suspect_flag_already_ruled_wrong_is_not_held(times: int) -> None:
    look = _call("run_command", command="cat a.txt", reasoning="read it")
    submits = [_submit("flag{under_the_bar}", FIRST_SEQ)] * times
    outcome, _, _ = _run(
        [look, *submits, *[_say("")] * 3], output="nice try\nflag{under_the_bar}",
        verify=lambda flag, decision, reason: (False, "operator"),
    )
    assert (outcome.outcome, outcome.flag) == ("exhausted", None)
