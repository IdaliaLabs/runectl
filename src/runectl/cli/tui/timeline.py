"""Rich rendering of one trace event for the TUI's Timeline tab.

A pure function of one event, like `cli/render.py` (D4), which stays untouched:
that module is the CLI's one-line-per-event stderr contract. This one may use
several lines per event, since the pane scrolls and a command or its output is
the content the user is reading.
"""

from __future__ import annotations

from rich.text import Text
from textual.theme import Theme

from runectl.cli.render import _tool_arg_summary
from runectl.trace.events import (
    BudgetExhausted,
    ChallengeLoaded,
    CostUpdated,
    ErrorEvent,
    EventPayload,
    FlagCandidate,
    FlagDecision,
    FlagRederived,
    FlagReviewed,
    LlmResponse,
    LlmThinking,
    RunFinished,
    RunStarted,
    StrategyShift,
    ToolCall,
    ToolResultEvent,
    TriageResult,
)

MAX_COMMAND_LINES = 8
MAX_OUTPUT_LINES = 8
_DIM = "dim"


def _flat(text: str, limit: int) -> str:
    single = " ".join(text.split())
    if len(single) <= limit:
        return single
    return single[: max(limit - 1, 1)] + "…"


def _clip(line: str, limit: int) -> str:
    if len(line) <= limit:
        return line
    return line[: max(limit - 1, 1)] + "…"


def _more(count: int, indent: str = "  ") -> Text:
    return Text(f"{indent}… +{count} more line{'s' if count != 1 else ''}", style=_DIM)


def _style(color: str | None, *, bold: bool = False, italic: bool = False) -> str:
    parts = []
    if bold:
        parts.append("bold")
    if italic:
        parts.append("italic")
    if color:
        parts.append(color)
    return " ".join(parts)


def _run_started(p: RunStarted, theme: Theme) -> list[Text]:
    thinking = ""
    if p.thinking_level != "off":
        thinking = f" · thinking={p.thinking_level}"
        if p.thinking_clamped_from:
            thinking += f" (clamped from {p.thinking_clamped_from})"
    return [
        Text(f"▶ {p.challenge_name} [{p.category}] · {p.model}", style=_style(theme.primary, bold=True)),
        Text(
            f"  max {p.max_steps} steps · network={p.network} · approval={p.approval_policy}{thinking}",
            style=_DIM,
        ),
    ]


def _cost_rule(p: CostUpdated, width: int) -> Text:
    step = f"step {p.step} ── " if p.step is not None else ""
    head = f"── {step}${p.cost_usd:.4f} · total ${p.cumulative_cost_usd:.4f} "
    fill = max(width - 1 - len(head), 2)
    return Text(head + "─" * fill, style=_DIM)


def _tool_call(p: ToolCall, theme: Theme, width: int) -> list[Text]:
    style = _style(theme.secondary or theme.primary, bold=True)
    command = p.arguments.get("command")
    if p.tool == "run_command" and isinstance(command, str) and command.strip():
        lines = command.strip("\n").splitlines()
        out = [
            Text(("$ " if i == 0 else "  ") + _clip(line, width * 2), style=style)
            for i, line in enumerate(lines[:MAX_COMMAND_LINES])
        ]
        if len(lines) > MAX_COMMAND_LINES:
            out.append(_more(len(lines) - MAX_COMMAND_LINES))
        return out
    summary = _tool_arg_summary(p.arguments, max(width - len(p.tool) - 2, 10))
    return [Text(f"{p.tool} {summary}", style=_style(theme.secondary or theme.primary))]


def _tool_result(p: ToolResultEvent, theme: Theme, width: int) -> list[Text]:
    out: list[Text] = []
    body = [line.rstrip() for line in (p.stdout or p.stderr).splitlines() if line.strip()]
    for line in body[:MAX_OUTPUT_LINES]:
        out.append(Text("  " + _clip(line, width - 2), style=_DIM))
    if len(body) > MAX_OUTPUT_LINES:
        out.append(_more(len(body) - MAX_OUTPUT_LINES))
    truncated = " · truncated" if p.truncated else ""
    if p.ok:
        out.append(Text(f"  ✓ {p.duration_s:.1f}s{truncated}", style=_style(theme.success)))
    elif p.kind == "blocked":
        out.append(Text("  blocked", style=_style(theme.warning)))
    else:
        info = f"exit {p.exit_code}" if p.exit_code is not None else p.kind
        out.append(Text(f"  ✗ {info} · {p.duration_s:.1f}s{truncated}", style=_style(theme.error)))
    return out


def _flag_decision(p: FlagDecision, theme: Theme, width: int) -> list[Text]:
    mark, color = {
        "finalized": ("✓", _style(theme.success, bold=True)),
        "pending": ("…", _style(theme.warning)),
        "rejected": ("✗", _style(theme.error)),
    }.get(p.decision, ("?", ""))
    return [
        Text(f"{mark} {p.decision}: {p.flag}", style=color),
        Text("  " + _flat(p.reason, width * 2 - 4), style=_DIM),
    ]


def _run_finished(p: RunFinished, theme: Theme) -> list[Text]:
    hue = {"solved": theme.success, "error": theme.error}.get(p.outcome, theme.warning)
    color = _style(hue, bold=True)
    head = f"■ {p.outcome}" + (f" — {p.flag}" if p.flag else "")
    ratio = (p.progress_steps / p.steps_used * 100) if p.steps_used else 0.0
    stats = (
        f"  {p.steps_used} steps ({p.progress_steps} with progress, {ratio:.0f}%) · "
        f"{p.blocked_steps} blocked · ${p.cost_usd:.4f} · {p.duration_s:.0f}s · exit {p.exit_code}"
    )
    return [Text(""), Text(head, style=color), Text(stats, style=_DIM)]


def render_event(payload: EventPayload, theme: Theme, width: int) -> list[Text]:
    """Lines for one event; an empty list means the event is not shown."""
    if isinstance(payload, RunStarted):
        return _run_started(payload, theme)
    if isinstance(payload, ChallengeLoaded):
        files = f"{payload.file_count} file(s)" if payload.file_count else "no files"
        return [Text(f"  {files} · {payload.description_chars} chars of description", style=_DIM)]
    if isinstance(payload, TriageResult):
        return [Text(f"  triage: {len(payload.commands)} command(s)", style=_DIM)]
    if isinstance(payload, CostUpdated):
        return [_cost_rule(payload, width)]
    if isinstance(payload, LlmThinking):
        mark = "…" if payload.truncated else ""
        text = _flat(payload.text, max(2 * (width - 4), 20)) + mark
        return [Text(f"∴ {text}", style=_style(theme.accent or theme.primary, italic=True))]
    if isinstance(payload, ToolCall):
        return _tool_call(payload, theme, width)
    if isinstance(payload, ToolResultEvent):
        return _tool_result(payload, theme, width)
    if isinstance(payload, LlmResponse):
        if payload.tool_call is None and payload.text_chars:
            return [Text("· model replied with text and no tool call", style=_DIM)]
        return []
    if isinstance(payload, StrategyShift):
        return [
            Text(
                f"⟳ strategy shift: {_flat(payload.evidence_summary, width * 2 - 20)}",
                style=_style(theme.warning),
            )
        ]
    if isinstance(payload, BudgetExhausted):
        return [
            Text(
                f"■ spend ceiling reached: ${payload.spent_usd:.4f} of ${payload.limit_usd:.2f}, stopping",
                style=_style(theme.error, bold=True),
            )
        ]
    if isinstance(payload, FlagCandidate):
        return [
            Text(f"? candidate {payload.flag}", style=_style(theme.warning)),
            Text("  " + _flat(payload.how_found, width * 2 - 4), style=_DIM),
        ]
    if isinstance(payload, FlagReviewed):
        verdict = "ok" if payload.sound else "doubts"
        color = theme.success if payload.sound else theme.warning
        return [
            Text(
                f"⚖ review {verdict}: {_flat(payload.reason, width * 2 - 14)}",
                style=_style(color),
            )
        ]
    if isinstance(payload, FlagRederived):
        if payload.errored:
            mark, color = "failed", theme.error
        elif payload.matched:
            mark, color = "same flag", theme.success
        else:
            mark, color = "no match", theme.warning
        return [
            Text(f"⟲ re-derive seq {payload.source_seq} [{mark}]", style=_style(color)),
            Text("  $ " + _flat(payload.command, width - 6), style=_DIM),
        ]
    if isinstance(payload, FlagDecision):
        return _flag_decision(payload, theme, width)
    if isinstance(payload, ErrorEvent):
        return [
            Text(
                f"! {payload.kind}: {_flat(payload.message, width * 2 - len(payload.kind) - 6)}",
                style=_style(theme.error),
            )
        ]
    if isinstance(payload, RunFinished):
        return _run_finished(payload, theme)
    return []
