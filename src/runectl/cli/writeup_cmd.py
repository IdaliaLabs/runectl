"""`runectl writeup`: a finished run as a Markdown document.

Built from the trace alone. No model is called, so it costs nothing, works on any
recorded run, and cannot describe a step that did not happen.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

import typer

from runectl.trace.events import (
    Event,
    FlagCandidate,
    FlagDecision,
    FlagRederived,
    ProgressScored,
    ToolCall,
    ToolResultEvent,
)
from runectl.trace.reader import load_run
from runectl.trace.store import RunManifest, Store

_OUTPUT_CHARS = 1_500


def writeup_command(
    run_id: str,
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Write to this file instead of stdout. Never overwrites."
    ),
) -> None:
    """Turn a run into a Markdown writeup: the steps that made progress, the final scripts, the flag."""
    try:
        manifest, events = load_run(run_id, store=Store())
    except FileNotFoundError as exc:
        typer.echo(f"no such run: {run_id}", err=True)
        raise typer.Exit(code=6) from exc

    text = render(manifest, events)
    if output is None:
        typer.echo(text)
        return
    try:
        with output.open("x", encoding="utf-8") as handle:
            handle.write(text + "\n")
    except OSError as exc:
        typer.echo(f"could not write {output}: {exc.strerror}", err=True)
        raise typer.Exit(code=6) from exc
    typer.echo(str(output))


def render(manifest: RunManifest, events: Iterable[Event]) -> str:
    calls: dict[int, ToolCall] = {}
    results: dict[int, ToolResultEvent] = {}
    kept: set[int] = set()
    scripts: dict[str, str] = {}
    scripts_at: dict[int, dict[str, str]] = {}  # what each command could have run
    step_of_seq: dict[int, int] = {}
    submitted = candidate = None
    rerun = rederived = None
    decision = ""
    for event in events:
        payload = event.payload()
        if isinstance(payload, ToolCall):
            calls[payload.step] = payload
            if payload.tool == "write_file":
                name = str(payload.arguments.get("filename", ""))
                scripts[name] = str(payload.arguments.get("content", ""))
            else:
                scripts_at[payload.step] = dict(scripts)
        elif isinstance(payload, ToolResultEvent):
            results[payload.step] = payload
            step_of_seq[event.seq] = payload.step
        elif isinstance(payload, ProgressScored) and payload.delta > 0:
            kept.add(payload.step)
        elif isinstance(payload, FlagCandidate):
            submitted, rerun = payload, None
        elif isinstance(payload, FlagRederived):
            rerun = payload
        elif isinstance(payload, FlagDecision) and payload.decision != "rejected":
            candidate, rederived, decision = submitted, rerun, payload.decision
    if candidate and candidate.provenance_seq in step_of_seq:
        kept.add(step_of_seq[candidate.provenance_seq])

    outcome: str = manifest.outcome or "unfinished"
    if manifest.approved_at is not None:
        outcome += ", approved by hand"
    parts = [
        f"# {manifest.challenge_name}",
        f"| | |\n|---|---|\n| Category | {manifest.category} |\n| Outcome | {outcome} |\n"
        f"| Flag | {f'`{manifest.flag}`' if manifest.flag else 'none'} |\n"
        f"| Model | `{manifest.model}` |\n| Steps | {manifest.steps_used} |\n"
        f"| Cost | ${manifest.cost_usd:.4f} |\n| Run | `{manifest.run_id}` |",
    ]
    challenge = manifest.config_snapshot.get("challenge")
    if isinstance(challenge, dict) and challenge.get("description"):
        parts += ["## Challenge", str(challenge["description"]).strip()]

    steps = [
        _step(calls[n], results.get(n))
        for n in sorted(kept)
        if n in calls and calls[n].tool in ("run_command", "run_gdb", "search_flag")
    ]
    parts.append("## Steps that made progress")
    parts += steps or ["No step was scored as progress."]

    final: dict[str, str] = {}
    for n in sorted(kept & scripts_at.keys()):
        command = str(calls[n].arguments.get("command", ""))
        final.update(
            {name: body for name, body in scripts_at[n].items() if Path(name).name in command}
        )
    if final:
        parts.append("## Scripts")
        for name, body in final.items():
            parts += [f"`{name}`", _fence(body, "python" if name.endswith(".py") else "")]

    if candidate:
        held = " (held for approval)" if decision == "pending" else ""
        parts += [f"## Flag{held}", f"`{candidate.flag}`", candidate.how_found.strip()]
        if rederived:
            verb = "printed the flag again" if rederived.matched else "did not print the flag"
            parts.append(f"The command that produced it was run a second time and {verb}.")
    return "\n\n".join(part for part in parts if part)


def _step(call: ToolCall, result: ToolResultEvent | None) -> str:
    args = call.arguments
    if call.tool == "run_gdb":
        lines = args.get("gdb_commands")
        body = "\n".join(map(str, lines)) if isinstance(lines, list) else str(lines)
        command = f"gdb {args.get('binary_path', '')}\n{body}"
    else:
        command = str(args.get("command") or f"search for {args.get('flag_pattern', '')}")
    parts = [f"### Step {call.step}", str(args.get("reasoning") or "").strip(), _fence(command, "sh")]
    shown = (result.stdout.strip() or result.stderr.strip()) if result else ""
    if shown:
        if len(shown) > _OUTPUT_CHARS:
            cut = len(shown) - _OUTPUT_CHARS
            shown = f"{shown[:_OUTPUT_CHARS]}\n... {cut} more characters in the trace"
        parts += ["Output:", _fence(shown)]
    return "\n\n".join(part for part in parts if part)


def _fence(body: str, language: str = "") -> str:
    """A code block whose fence is longer than any run of backticks inside it."""
    longest = max((len(run) for run in re.findall(r"`{3,}", body)), default=2)
    fence = "`" * (longest + 1)
    return f"{fence}{language}\n{body.rstrip()}\n{fence}"
