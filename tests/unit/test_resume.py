"""Notes for a resumed run."""

from __future__ import annotations

from runectl.resume import notes_from
from runectl.trace.events import Event, EventPayload, FlagDecision, ToolCall, ToolResultEvent


def _events(*payloads: EventPayload) -> list[Event]:
    return [
        Event(run_id="r", seq=n, ts=0.0, type=p.event_type, data=p.model_dump(mode="json"))
        for n, p in enumerate(payloads, 1)
    ]


def _step(n: int, command: str, output: str) -> tuple[ToolCall, ToolResultEvent]:
    return (
        ToolCall(step=n, tool="run_command", arguments={"command": command, "reasoning": "why"}),
        ToolResultEvent(
            step=n, tool="run_command", ok=True, kind="output", stdout=output, stderr="",
            duration_s=0.1, truncated=False,
        ),
    )


def test_notes_carry_commands_output_hint_and_wrong_flags() -> None:
    events = _events(
        *_step(1, "file a.bin", "data"),
        FlagDecision(step=2, flag="flag{b}", decision="rejected", reason="not observed"),
    )
    notes = notes_from(events, hint="try the footer", wrong=["flag{a}"])
    assert notes.startswith("try the footer")
    assert "flag{a}: the operator says it is wrong" in notes and "flag{b}: not observed" in notes
    assert "$ file a.bin\ndata" in notes and "why" not in notes


def test_the_newest_steps_survive_when_there_is_too_much() -> None:
    steps = [p for n in range(200) for p in _step(n, f"cmd-{n}", "x" * 700)]
    notes = notes_from(_events(*steps))
    assert "cmd-199\n" in notes and "cmd-0\n" not in notes
    assert "earlier steps left out" in notes and len(notes) < 42_000


def test_a_second_resume_keeps_what_the_first_was_told() -> None:
    first = notes_from(_events(*_step(1, "file a", "data")), hint="try the footer")
    second = notes_from(_events(*_step(1, "xxd a", "00")), wrong=["flag{a}"], earlier=first)
    assert "$ xxd a" in second and "try the footer" in second and "$ file a" in second
