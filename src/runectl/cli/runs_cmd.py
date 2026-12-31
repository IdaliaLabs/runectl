"""Looking at runs: `runs`, `show`, `attach`, `approve`."""

from __future__ import annotations

import json
import subprocess
import time

import typer

from runectl.cli.render import event_line, width
from runectl.config import CONTAINER_NAME_PREFIX
from runectl.trace.events import Event, FlagCandidate, FlagDecision
from runectl.trace.reader import load_run
from runectl.trace.store import RunManifest, Store
from runectl.trace.writer import TraceWriter


def _load(run_id: str) -> tuple[Store, RunManifest, list[Event]]:
    store = Store()
    try:
        manifest, events = load_run(run_id, store=store)
    except FileNotFoundError as exc:
        typer.echo(f"no such run: {run_id}", err=True)
        raise typer.Exit(code=6) from exc
    return store, manifest, list(events)


def runs_command(
    limit: int = typer.Option(20, "--limit", "-l", help="How many, newest first"),
    category: str | None = typer.Option(None, "--category", "-c"),
    outcome: str | None = typer.Option(
        None, "--outcome", help="solved, candidate, exhausted, error, stopped or running"
    ),
    json_output: bool = typer.Option(False, "--json", help="One JSON object per line"),
) -> None:
    """List runs, newest first."""
    shown = [
        m
        for m in Store().list_runs()
        if (category is None or m.category == category)
        and (outcome is None or (m.outcome or "running") == outcome)
    ][:limit]
    for m in shown:
        if json_output:
            typer.echo(m.model_dump_json(exclude={"config_snapshot"}))
            continue
        typer.echo(
            f"{m.run_id}  {m.outcome or 'running':<9}  {m.category:<9}  {m.challenge_name[:28]:<28}  "
            f"{m.model[:24]:<24}  {m.steps_used:>3} steps  ${m.cost_usd:.4f}  {m.flag or ''}".rstrip()
        )
    if not shown and not json_output:
        typer.echo("no runs yet: try `runectl solve`", err=True)


def show_command(
    run_id: str,
    json_output: bool = typer.Option(False, "--json", help="The raw events, one per line"),
) -> None:
    """Show what a run did, step by step."""
    _, manifest, events = _load(run_id)
    if json_output:
        for event in events:
            typer.echo(event.model_dump_json())
        return
    started = time.strftime("%Y-%m-%d %H:%M", time.localtime(manifest.started_at))
    typer.echo(f"{manifest.run_id}  {started}  {manifest.outcome or 'running'}")
    for event in events:
        line = event_line(event.payload(), width())
        if line is not None:
            typer.echo(line)


def attach_command(run_id: str) -> None:
    """Open a shell in a live run's sandbox."""
    command = ["docker", "exec", "-it", f"{CONTAINER_NAME_PREFIX}{run_id}", "bash"]
    raise typer.Exit(code=subprocess.run(command, check=False).returncode)


def pending_candidates(events: list[Event]) -> dict[str, tuple[FlagCandidate | None, FlagDecision]]:
    """Flags whose last recorded decision is `pending`, with how each was found."""
    candidates: dict[str, FlagCandidate] = {}
    decisions: dict[str, FlagDecision] = {}
    for event in events:
        payload = event.payload()
        if isinstance(payload, FlagCandidate):
            candidates[payload.flag] = payload
        elif isinstance(payload, FlagDecision):
            decisions[payload.flag] = payload
    return {
        flag: (candidates.get(flag), decision)
        for flag, decision in decisions.items()
        if decision.decision == "pending"
    }


def approve_flag(store: Store, run_id: str, events: list[Event], flag: str) -> None:
    """Append the approval to the finished trace and update the manifest."""
    _, held = pending_candidates(events)[flag]
    writer = TraceWriter(
        store.trace_path(run_id), run_id, store.artifacts_dir(run_id), start_seq=events[-1].seq
    )
    try:
        writer.emit(
            FlagDecision(
                step=held.step, flag=flag, decision="finalized", reason="approved by the operator",
                by="the operator",
            )
        )
    finally:
        writer.close()
    store.approve_flag(run_id, flag=flag)


def approve_command(
    run_id: str,
    flag: str | None = typer.Option(None, "--flag", help="Which one, if the run held several"),
    list_only: bool = typer.Option(False, "--list", help="Show held flags as JSON lines and stop"),
) -> None:
    """Accept a flag the judge held."""
    store, manifest, events = _load(run_id)
    held = pending_candidates(events)
    if list_only:
        for name, (candidate, decision) in held.items():
            typer.echo(
                json.dumps(
                    {
                        "flag": name,
                        "how_found": candidate.how_found if candidate else "",
                        "provenance_seq": candidate.provenance_seq if candidate else 0,
                        "held_because": decision.reason,
                    }
                )
            )
        raise typer.Exit(code=0 if held else 3)
    if manifest.finished_at is None:
        typer.echo(f"run {run_id} is still going; approve it once it has finished", err=True)
        raise typer.Exit(code=6)
    if not held and manifest.outcome == "solved":
        typer.echo(manifest.flag)  # accepted already, by the judge or an earlier approval
        return
    if not held:
        typer.echo(f"run {run_id} holds no flag", err=True)
        raise typer.Exit(code=6)
    if flag is None and len(held) > 1:
        typer.echo("this run holds several flags; name one with --flag:", err=True)
        for name in held:
            typer.echo(f"  {name}", err=True)
        raise typer.Exit(code=6)
    chosen = flag or next(iter(held))
    if chosen not in held:
        typer.echo(f"run {run_id} holds no flag {chosen!r}", err=True)
        raise typer.Exit(code=6)
    approve_flag(store, run_id, events, chosen)
    typer.echo(chosen)
