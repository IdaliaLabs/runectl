"""What an earlier run established, as notes for the next one."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from runectl.trace.events import Event, FlagDecision, ToolCall, ToolResultEvent

_NOTES_CHARS = 40_000
_EARLIER_CHARS = 4_000
_COMMAND_CHARS = 1_500
_OUTPUT_CHARS = 800


def notes_from(
    events: Iterable[Event], *, hint: str = "", wrong: Sequence[str] = (), earlier: str = ""
) -> str:
    """Commands and clipped output of the earlier run, newest kept when space runs out.

    Built from the trace without a model. `earlier` is what that run had itself been told. A value
    seen here is not evidence in the new run: the judge only accepts flags its own commands print.
    """
    rejected = dict.fromkeys(wrong, "the operator says it is wrong")
    steps: list[str] = []
    call: ToolCall | None = None
    for event in events:
        payload = event.payload()
        if isinstance(payload, ToolCall):
            call = payload
        elif isinstance(payload, ToolResultEvent) and call is not None and payload.kind != "blocked":
            steps.append(_step(call, payload))
            call = None
        elif isinstance(payload, FlagDecision) and payload.decision == "rejected":
            rejected.setdefault(payload.flag, payload.reason)

    room = _NOTES_CHARS
    kept: list[str] = []
    for step in reversed(steps):
        if len(step) > room:
            break
        kept.append(step)
        room -= len(step)
    dropped = len(steps) - len(kept)

    parts = [hint.strip()] if hint.strip() else []
    if rejected:
        lines = "\n".join(f"- {flag}: {reason}" for flag, reason in rejected.items())
        parts.append(f"Flags already ruled out:\n{lines}")
    if kept:
        note = f" ({dropped} earlier steps left out)" if dropped else ""
        parts.append(
            f"An earlier attempt did not finish. Its commands and output follow{note}. The sandbox "
            "is new, so files it wrote are gone; run again whatever is still needed.\n\n"
            + "\n\n".join(reversed(kept))
        )
    if earlier:
        parts.append(f"What that attempt had been told:\n{_clip(earlier, max(room, _EARLIER_CHARS))}")
    return "\n\n".join(parts)


def _step(call: ToolCall, result: ToolResultEvent) -> str:
    args = {k: v for k, v in call.arguments.items() if k != "reasoning"}
    command = str(args.get("command") or args)
    output = "\n".join(filter(None, (result.stdout.strip(), result.stderr.strip())))
    return f"$ {_clip(command, _COMMAND_CHARS)}\n{_clip(output, _OUTPUT_CHARS)}"


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[:limit]}\n... {len(text) - limit} more characters"
