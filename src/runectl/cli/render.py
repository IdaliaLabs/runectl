"""NDJSON on stdout, human-readable lines on stderr.

Each renderer is a pure function of one event, so it shows only what the trace contains. Full
commands and output are in ``trace.jsonl``.
"""

from __future__ import annotations

import shutil
import sys
from collections.abc import Callable

from runectl.trace.events import (
    BudgetExhausted,
    ChallengeLoaded,
    CostUpdated,
    ErrorEvent,
    Event,
    EventPayload,
    FlagCandidate,
    FlagDecision,
    FlagRederived,
    FlagReviewed,
    ImageReread,
    LlmResponse,
    LlmThinking,
    RunFinished,
    RunStarted,
    StrategyShift,
    ToolCall,
    ToolResultEvent,
    TriageResult,
)


def render_ndjson(event: Event) -> None:
    print(event.model_dump_json(), file=sys.stdout, flush=True)


def width() -> int:
    # Fixed fallback width when stderr is redirected.
    return max(60, min(shutil.get_terminal_size((100, 24)).columns, 140))


def _flat(text: str, limit: int) -> str:
    """Collapse to one line and clip."""
    single = " ".join(text.split())
    if len(single) <= limit:
        return single
    return single[: limit - 1] + "…"


def _tool_arg_summary(arguments: dict[str, object], limit: int) -> str:
    """The argument that says what the step is doing."""
    for key in ("command", "flag_pattern", "filename", "binary_path", "flag"):
        value = arguments.get(key)
        if isinstance(value, str) and value:
            return _flat(value, limit)
    return _flat(str(arguments), limit)


def event_line(payload: EventPayload, width: int) -> str | None:
    """One display line for an event, or None for events not worth showing live."""
    budget = width - 22

    if isinstance(payload, RunStarted):
        thinking = ""
        if payload.thinking_level != "off":
            thinking = f" · thinking={payload.thinking_level}"
            if payload.thinking_clamped_from:
                thinking += f" (clamped from {payload.thinking_clamped_from})"
        return (
            f"  ▶ {payload.challenge_name} [{payload.category}]  {payload.model}\n"
            f"    max {payload.max_steps} steps · network={payload.network} · "
            f"approval={payload.approval_policy}{thinking}"
        )
    if isinstance(payload, ChallengeLoaded):
        files = f"{payload.file_count} file(s)" if payload.file_count else "no files"
        return f"    {files} · {payload.description_chars} chars of description"
    if isinstance(payload, TriageResult):
        return f"    triage: {len(payload.commands)} command(s)"
    if isinstance(payload, ToolCall):
        summary = _tool_arg_summary(payload.arguments, budget)
        return f"{payload.step:>3} → {payload.tool:<12} {summary}"
    if isinstance(payload, ToolResultEvent):
        mark = "ok " if payload.ok else ("blocked" if payload.kind == "blocked" else "err")
        body = payload.stdout or payload.stderr
        return f"{payload.step:>3} ← {mark:<12} {_flat(body, budget - 8)} ({payload.duration_s:.1f}s)"
    if isinstance(payload, LlmThinking):
        # Clipped; the full text is in trace.jsonl.
        mark = "…" if payload.truncated else ""
        return f"{payload.step:>3} ∴ {_flat(payload.text, budget)}{mark}"
    if isinstance(payload, LlmResponse):
        if payload.tool_call is None and payload.text_chars:
            return f"{payload.step:>3} · model replied with text and no tool call"
        return None  # the tool.call line that follows says more
    if isinstance(payload, CostUpdated):
        return f"{payload.step:>3} $ {payload.cost_usd:.4f}  (run total ${payload.cumulative_cost_usd:.4f})"
    if isinstance(payload, StrategyShift):
        return f"{payload.step:>3} ⟳ strategy shift: {_flat(payload.evidence_summary, budget)}"
    if isinstance(payload, BudgetExhausted):
        return (
            f"{payload.step:>3} ■ spend ceiling reached: ${payload.spent_usd:.4f} "
            f"of ${payload.limit_usd:.2f} — stopping"
        )
    if isinstance(payload, FlagCandidate):
        return f"{payload.step:>3} ? candidate {payload.flag}"
    if isinstance(payload, FlagReviewed):
        # The reviewer's own words.
        mark = "ok" if payload.sound else "doubts"
        return f"{payload.step:>3} ⚖ review {mark}: {_flat(payload.reason, width - 20)}"
    if isinstance(payload, FlagRederived):
        # Re-derivation gates the flag, so it gets its own line.
        if payload.errored:
            mark = "failed"
        elif payload.matched:
            mark = "same flag"
        else:
            mark = "no match"
        command = _flat(payload.command, width - 26)
        return f"{payload.step:>3} ⟲ re-derive seq {payload.source_seq} [{mark}]  {command}"
    if isinstance(payload, ImageReread):
        return f"{payload.step:>3} ⟲ second reading of the picture at seq {payload.source_seq}: " + _flat(
            payload.text, width - 50
        )
    if isinstance(payload, FlagDecision):
        mark = {"finalized": "✓", "pending": "…", "rejected": "✗"}.get(payload.decision, "?")
        reason = _flat(payload.reason, width - 8)
        return f"{payload.step:>3} {mark} {payload.decision}: {payload.flag}\n      {reason}"
    if isinstance(payload, ErrorEvent):
        step = f"{payload.step:>3}" if payload.step is not None else "  ·"
        return f"{step} ! {payload.kind}: {_flat(payload.message, budget)}"
    if isinstance(payload, RunFinished):
        ratio = (payload.progress_steps / payload.steps_used * 100) if payload.steps_used else 0.0
        head = f"  ■ {payload.outcome}"
        if payload.flag:
            head += f" — {payload.flag}"
        return (
            f"{head}\n"
            f"    {payload.steps_used} steps ({payload.progress_steps} with progress, "
            f"{ratio:.0f}%) · {payload.blocked_steps} blocked\n"
            f"    ${payload.cost_usd:.4f} · {payload.duration_s:.0f}s · exit {payload.exit_code}"
        )
    return None


def human_renderer(*, labelled: bool = False) -> Callable[[Event], None]:
    """Prints one line per event to stderr; `labelled` prefixes each with its attempt number."""
    labels: dict[str, str] = {}

    def render(event: Event) -> None:
        label = f"{labels.setdefault(event.run_id, str(len(labels) + 1)):>2} | " if labelled else ""
        line = event_line(event.payload(), width() - len(label))
        if line is not None:
            print("\n".join(label + part for part in line.split("\n")), file=sys.stderr, flush=True)

    return render
